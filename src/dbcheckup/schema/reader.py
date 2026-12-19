"""Leitura do esquema por banco. Só leitura, com o tempo limite da sessão.

- PostgreSQL: catálogos (`pg_class`, `pg_attribute`, `pg_constraint`, `pg_index`); o DDL é montado
  a partir deles com `pg_get_constraintdef` e `pg_get_indexdef`.
- MySQL: `information_schema`; o DDL vem de `SHOW CREATE TABLE`, fiel ao que o servidor guarda.

Cardinalidade da relação (pé de galinha), vista a partir da chave estrangeira:
- lado pai (tabela referenciada): sempre um; `parent_optional` quando alguma coluna da chave
  aceita nulo (a linha filha pode não apontar para ninguém);
- lado filho: muitos (`child_many`), ou um quando as colunas da chave têm índice único ou são a
  chave primária inteira da tabela filha.
"""

from __future__ import annotations

from typing import Any, TypedDict

from dbcheckup.dbaccess import Session
from dbcheckup.inventory.reader import mysql_index_definitions

MAX_SCHEMA_TABLES = 2000
# quantas linhas a lista de tabelas traz para contar as que ficam de fora do limite
_TABLE_LIST_CAP = 20000


class Column(TypedDict):
    name: str
    type: str
    nullable: bool
    default: str | None
    is_primary: bool
    is_foreign: bool


class SchemaIndex(TypedDict):
    name: str
    columns: str
    is_primary: bool
    is_unique: bool
    definition: str


class SchemaTable(TypedDict):
    schema: str
    name: str
    columns: list[Column]
    primary_key: list[str]
    indexes: list[SchemaIndex]
    ddl: str


class Relation(TypedDict):
    name: str
    child_schema: str
    child_table: str
    child_columns: list[str]
    parent_schema: str
    parent_table: str
    parent_columns: list[str]
    child_many: bool
    parent_optional: bool
    on_delete: str
    on_update: str


class SchemaView(TypedDict):
    engine: str
    tables: list[SchemaTable]
    relations: list[Relation]
    truncated: bool
    # Quantas tabelas o banco tem (dentro do filtro) e quantas ficaram fora do limite
    total_tables: int
    omitted: int


class NotReadOnlyError(Exception):
    """A leitura do esquema só roda em sessão somente leitura."""


_PG_SKIP = (
    "n.nspname NOT IN ('pg_catalog', 'information_schema', 'pg_toast')"
    " AND n.nspname NOT LIKE 'pg\\_%'"
)
_MY_SYSTEM = "('mysql', 'information_schema', 'performance_schema', 'sys')"

_PG_TABLES = f"""
SELECT n.nspname, c.relname, c.oid
FROM pg_catalog.pg_class c JOIN pg_catalog.pg_namespace n ON n.oid = c.relnamespace
WHERE c.relkind IN ('r', 'p') AND {_PG_SKIP}
ORDER BY n.nspname, c.relname
LIMIT {_TABLE_LIST_CAP + 1}
"""

_PG_COLUMNS = f"""
SELECT n.nspname, c.relname, a.attname, format_type(a.atttypid, a.atttypmod), NOT a.attnotnull,
       pg_get_expr(d.adbin, d.adrelid), a.attidentity, a.attgenerated
FROM pg_catalog.pg_attribute a
JOIN pg_catalog.pg_class c ON c.oid = a.attrelid
JOIN pg_catalog.pg_namespace n ON n.oid = c.relnamespace
LEFT JOIN pg_catalog.pg_attrdef d ON d.adrelid = a.attrelid AND d.adnum = a.attnum
WHERE c.relkind IN ('r', 'p') AND a.attnum > 0 AND NOT a.attisdropped AND {_PG_SKIP}
ORDER BY n.nspname, c.relname, a.attnum
"""

# uma linha por constraint; as listas de colunas vêm na ordem da chave
_PG_CONSTRAINTS = f"""
SELECT k.conname, k.contype, n.nspname, c.relname,
       (SELECT array_agg(a.attname ORDER BY u.ord)
          FROM unnest(k.conkey) WITH ORDINALITY AS u(attnum, ord)
          JOIN pg_catalog.pg_attribute a ON a.attrelid = k.conrelid AND a.attnum = u.attnum),
       fn.nspname, fc.relname,
       (SELECT array_agg(a.attname ORDER BY u.ord)
          FROM unnest(k.confkey) WITH ORDINALITY AS u(attnum, ord)
          JOIN pg_catalog.pg_attribute a ON a.attrelid = k.confrelid AND a.attnum = u.attnum),
       pg_get_constraintdef(k.oid), k.confdeltype, k.confupdtype
FROM pg_catalog.pg_constraint k
JOIN pg_catalog.pg_class c ON c.oid = k.conrelid
JOIN pg_catalog.pg_namespace n ON n.oid = c.relnamespace
LEFT JOIN pg_catalog.pg_class fc ON fc.oid = k.confrelid
LEFT JOIN pg_catalog.pg_namespace fn ON fn.oid = fc.relnamespace
WHERE k.contype IN ('p', 'u', 'c', 'f', 'x') AND c.relkind IN ('r', 'p') AND {_PG_SKIP}
ORDER BY n.nspname, c.relname, k.contype = 'p' DESC, k.conname
"""

_PG_INDEXES = f"""
SELECT n.nspname, c.relname, ic.relname,
       (SELECT string_agg(pg_get_indexdef(i.indexrelid, k, true), ', ' ORDER BY k)
          FROM generate_series(1, i.indnkeyatts) AS k),
       i.indisprimary, i.indisunique, pg_get_indexdef(i.indexrelid) || ';',
       EXISTS (SELECT 1 FROM pg_catalog.pg_constraint k
               WHERE k.conindid = i.indexrelid AND k.conrelid = i.indrelid)
FROM pg_catalog.pg_index i
JOIN pg_catalog.pg_class c ON c.oid = i.indrelid
JOIN pg_catalog.pg_class ic ON ic.oid = i.indexrelid
JOIN pg_catalog.pg_namespace n ON n.oid = c.relnamespace
WHERE c.relkind IN ('r', 'p') AND {_PG_SKIP}
ORDER BY n.nspname, c.relname, ic.relname
"""

_MY_TABLES = f"""
SELECT t.table_schema, t.table_name
FROM information_schema.tables t
WHERE t.table_type = 'BASE TABLE' AND t.table_schema NOT IN {_MY_SYSTEM}
ORDER BY t.table_schema, t.table_name
LIMIT {_TABLE_LIST_CAP + 1}
"""

_MY_COLUMNS = f"""
SELECT c.table_schema, c.table_name, c.column_name, c.column_type, c.is_nullable = 'YES',
       c.column_default
FROM information_schema.columns c
JOIN information_schema.tables t ON t.table_schema = c.table_schema AND t.table_name = c.table_name
WHERE t.table_type = 'BASE TABLE' AND c.table_schema NOT IN {_MY_SYSTEM}
ORDER BY c.table_schema, c.table_name, c.ordinal_position
"""

_MY_FKS = f"""
SELECT k.constraint_name, k.table_schema, k.table_name, k.column_name,
       k.referenced_table_schema, k.referenced_table_name, k.referenced_column_name,
       r.delete_rule, r.update_rule
FROM information_schema.key_column_usage k
JOIN information_schema.referential_constraints r
  ON r.constraint_schema = k.constraint_schema AND r.constraint_name = k.constraint_name
 AND r.table_name = k.table_name
WHERE k.referenced_table_name IS NOT NULL AND k.table_schema NOT IN {_MY_SYSTEM}
ORDER BY k.table_schema, k.table_name, k.constraint_name, k.ordinal_position
"""

_MY_INDEXES = f"""
SELECT s.table_schema, s.table_name, s.index_name,
       GROUP_CONCAT(s.column_name ORDER BY s.seq_in_index SEPARATOR ', '),
       s.index_name = 'PRIMARY', MIN(s.non_unique) = 0
FROM information_schema.statistics s
WHERE s.table_schema NOT IN {_MY_SYSTEM}
GROUP BY s.table_schema, s.table_name, s.index_name
ORDER BY s.table_schema, s.table_name, s.index_name
"""

_MY_INDEX_COLUMNS = f"""
SELECT s.table_schema, s.table_name, s.index_name, s.column_name, s.expression, s.sub_part,
       s.collation, s.non_unique, s.index_type, s.is_visible
FROM information_schema.statistics s
WHERE s.table_schema NOT IN {_MY_SYSTEM}
ORDER BY s.table_schema, s.table_name, s.index_name, s.seq_in_index
"""

_PG_ACTIONS = {
    "a": "NO ACTION",
    "r": "RESTRICT",
    "c": "CASCADE",
    "n": "SET NULL",
    "d": "SET DEFAULT",
}

TableKey = tuple[str, str]


def _text(value: Any) -> str:
    if isinstance(value, bytes):
        return value.decode("utf-8", "replace")
    return "" if value is None else str(value)


def _names(value: Any) -> list[str]:
    """Lista de nomes vinda do driver (lista, ou texto `{a,b}` se o driver não decodificar)."""
    if value is None:
        return []
    if isinstance(value, (list, tuple)):
        return [_text(v) for v in value]
    text = _text(value).strip("{}")
    return [p.strip('"') for p in text.split(",") if p]


def _pg_ident(name: str) -> str:
    return '"' + name.replace('"', '""') + '"'


def _my_ident(name: str) -> str:
    return "`" + name.replace("`", "``") + "`"


def _relation(  # noqa: PLR0913 - todos os campos da relação, sempre nomeados
    *,
    name: str,
    child: TableKey,
    child_columns: list[str],
    parent: TableKey,
    parent_columns: list[str],
    on_delete: str,
    on_update: str,
    nullable: dict[tuple[str, str, str], bool],
    unique_sets: dict[TableKey, list[frozenset[str]]],
) -> Relation:
    cols = frozenset(child_columns)
    return {
        "name": name,
        "child_schema": child[0],
        "child_table": child[1],
        "child_columns": child_columns,
        "parent_schema": parent[0],
        "parent_table": parent[1],
        "parent_columns": parent_columns,
        # coluna única por inteiro na tabela filha: no máximo uma linha filha por pai
        "child_many": not any(u <= cols for u in unique_sets.get(child, [])),
        "parent_optional": any(nullable.get((child[0], child[1], c), True) for c in child_columns),
        "on_delete": on_delete,
        "on_update": on_update,
    }


def _pick_rows(rows: list[tuple[Any, ...]], only: set[str] | None) -> list[tuple[Any, ...]]:
    """Só as tabelas marcadas (`schema.tabela`); sem marcação lê todas."""
    if not only:
        return rows
    return [r for r in rows if f"{_text(r[0])}.{_text(r[1])}" in only]


def _empty_tables(rows: list[tuple[Any, ...]]) -> dict[TableKey, SchemaTable]:
    return {
        (_text(r[0]), _text(r[1])): {
            "schema": _text(r[0]),
            "name": _text(r[1]),
            "columns": [],
            "primary_key": [],
            "indexes": [],
            "ddl": "",
        }
        for r in rows[:MAX_SCHEMA_TABLES]
    }


def _pg_default_clause(default: str | None, identity: str, generated: str) -> str:
    if generated == "s" and default is not None:
        return f" GENERATED ALWAYS AS ({default}) STORED"
    if identity in ("a", "d"):
        kind = "ALWAYS" if identity == "a" else "BY DEFAULT"
        return f" GENERATED {kind} AS IDENTITY"
    return f" DEFAULT {default}" if default is not None else ""


def _pg_ddl(
    table: SchemaTable,
    column_extra: dict[str, str],
    constraints: list[tuple[str, str]],
    constraint_indexes: set[str],
) -> str:
    lines = []
    for col in table["columns"]:
        extra = column_extra.get(col["name"], "")
        not_null = "" if col["nullable"] else " NOT NULL"
        lines.append(f"    {_pg_ident(col['name'])} {col['type']}{extra}{not_null}")
    for name, definition in constraints:
        lines.append(f"    CONSTRAINT {_pg_ident(name)} {definition}")
    target = f"{_pg_ident(table['schema'])}.{_pg_ident(table['name'])}"
    body = ",\n".join(lines)
    out = f"CREATE TABLE {target} (\n{body}\n);"
    for index in table["indexes"]:
        if index["definition"] and index["name"] not in constraint_indexes:
            out += "\n" + index["definition"]
    return out


def _pg_columns(
    session: Session,
    tables: dict[TableKey, SchemaTable],
    extras: dict[TableKey, dict[str, str]],
    nullable: dict[tuple[str, str, str], bool],
) -> None:
    for r in session.fetch_all(_PG_COLUMNS):
        key = (_text(r[0]), _text(r[1]))
        table = tables.get(key)
        if table is None:
            continue
        default = None if r[5] is None else _text(r[5])
        identity, generated = _text(r[6]), _text(r[7])
        # a coluna identity não mostra o padrão: o servidor cuida da sequência
        shown_default = None if identity in ("a", "d") else default
        table["columns"].append(
            {
                "name": _text(r[2]),
                "type": _text(r[3]),
                "nullable": bool(r[4]),
                "default": shown_default,
                "is_primary": False,
                "is_foreign": False,
            }
        )
        nullable[(key[0], key[1], _text(r[2]))] = bool(r[4])
        clause = _pg_default_clause(default, identity, generated)
        if clause:
            extras.setdefault(key, {})[_text(r[2])] = clause


def _read_pg(session: Session, only: set[str] | None = None) -> SchemaView:
    table_rows = _pick_rows(session.fetch_all(_PG_TABLES), only)
    total = len(table_rows)
    tables = _empty_tables(table_rows)
    extras: dict[TableKey, dict[str, str]] = {}
    nullable: dict[tuple[str, str, str], bool] = {}
    _pg_columns(session, tables, extras, nullable)

    constraints: dict[TableKey, list[tuple[str, str]]] = {}
    fk_rows: list[tuple[Any, ...]] = []
    for r in session.fetch_all(_PG_CONSTRAINTS):
        key = (_text(r[2]), _text(r[3]))
        if key not in tables:
            continue
        constraints.setdefault(key, []).append((_text(r[0]), _text(r[8])))
        kind = _text(r[1])
        if kind == "p":
            tables[key]["primary_key"] = _names(r[4])
        elif kind == "f":
            fk_rows.append(r)

    unique_sets: dict[TableKey, list[frozenset[str]]] = {}
    constraint_indexes: dict[TableKey, set[str]] = {}
    for r in session.fetch_all(_PG_INDEXES):
        key = (_text(r[0]), _text(r[1]))
        table = tables.get(key)
        if table is None:
            continue
        index: SchemaIndex = {
            "name": _text(r[2]),
            "columns": _text(r[3]),
            "is_primary": bool(r[4]),
            "is_unique": bool(r[5]),
            "definition": _text(r[6]),
        }
        table["indexes"].append(index)
        if r[7]:
            constraint_indexes.setdefault(key, set()).add(index["name"])
        if index["is_unique"] and "(" not in index["columns"]:
            unique_sets.setdefault(key, []).append(
                frozenset(c.strip().strip('"') for c in index["columns"].split(","))
            )

    relations: list[Relation] = []
    for r in fk_rows:
        child = (_text(r[2]), _text(r[3]))
        parent = (_text(r[5]), _text(r[6]))
        if parent not in tables:
            continue
        relations.append(
            _relation(
                name=_text(r[0]),
                child=child,
                child_columns=_names(r[4]),
                parent=parent,
                parent_columns=_names(r[7]),
                on_delete=_PG_ACTIONS.get(_text(r[9]), "NO ACTION"),
                on_update=_PG_ACTIONS.get(_text(r[10]), "NO ACTION"),
                nullable=nullable,
                unique_sets=unique_sets,
            )
        )
    _mark_keys(tables, relations)
    for key, table in tables.items():
        table["ddl"] = _pg_ddl(
            table, extras.get(key, {}), constraints.get(key, []), constraint_indexes.get(key, set())
        )
    return {
        "engine": "postgresql",
        "tables": list(tables.values()),
        "relations": relations,
        "truncated": total > MAX_SCHEMA_TABLES,
        "total_tables": total,
        "omitted": max(0, total - MAX_SCHEMA_TABLES),
    }


def _mark_keys(tables: dict[TableKey, SchemaTable], relations: list[Relation]) -> None:
    for table in tables.values():
        pk = set(table["primary_key"])
        for col in table["columns"]:
            col["is_primary"] = col["name"] in pk
    for rel in relations:
        child = tables.get((rel["child_schema"], rel["child_table"]))
        if child is None:
            continue
        fk_cols = set(rel["child_columns"])
        for col in child["columns"]:
            if col["name"] in fk_cols:
                col["is_foreign"] = True


def _split_keys(only: set[str] | None) -> tuple[list[str], list[str]] | None:
    """Schemas e nomes de `schema.tabela`, para filtrar no próprio banco; None se não der.

    Uma chave com mais de um ponto é ambígua: aí a consulta não filtra e o Python separa depois.
    """
    if not only or any(key.count(".") != 1 for key in only):
        return None
    pairs = [key.split(".", 1) for key in only]
    return sorted({p[0] for p in pairs}), sorted({p[1] for p in pairs})


def _my_filtered(sql: str, alias: str, only: set[str] | None) -> tuple[str, tuple[Any, ...]]:
    """Com tabelas marcadas, o MySQL lê o information_schema só delas.

    Num banco de milhares de tabelas, ler colunas e índices de todas para usar uma era o que
    deixava a leitura lenta. O filtro é um superconjunto (schemas x nomes); o Python confere o par.
    """
    split = _split_keys(only)
    if split is None:
        return sql, ()
    schemas, names = split
    marks = ", ".join(["%s"] * len(schemas))
    name_marks = ", ".join(["%s"] * len(names))
    clause = f"{alias}.table_schema IN ({marks}) AND {alias}.table_name IN ({name_marks}) AND "
    return sql.replace("WHERE ", f"WHERE {clause}", 1), (*schemas, *names)


def _read_mysql(session: Session, only: set[str] | None = None) -> SchemaView:
    table_rows = _pick_rows(session.fetch_all(*_my_filtered(_MY_TABLES, "t", only)), only)
    total = len(table_rows)
    tables = _empty_tables(table_rows)
    nullable: dict[tuple[str, str, str], bool] = {}
    for r in session.fetch_all(*_my_filtered(_MY_COLUMNS, "c", only)):
        key = (_text(r[0]), _text(r[1]))
        table = tables.get(key)
        if table is None:
            continue
        table["columns"].append(
            {
                "name": _text(r[2]),
                "type": _text(r[3]),
                "nullable": bool(r[4]),
                "default": None if r[5] is None else _text(r[5]),
                "is_primary": False,
                "is_foreign": False,
            }
        )
        nullable[(key[0], key[1], _text(r[2]))] = bool(r[4])

    definitions = mysql_index_definitions(
        session.fetch_all(*_my_filtered(_MY_INDEX_COLUMNS, "s", only))
    )
    unique_sets: dict[TableKey, list[frozenset[str]]] = {}
    for r in session.fetch_all(*_my_filtered(_MY_INDEXES, "s", only)):
        key = (_text(r[0]), _text(r[1]))
        table = tables.get(key)
        if table is None:
            continue
        name = _text(r[2])
        columns = _text(r[3])
        is_primary = bool(r[4])
        is_unique = bool(r[5])
        table["indexes"].append(
            {
                "name": name,
                "columns": columns,
                "is_primary": is_primary,
                "is_unique": is_unique,
                "definition": definitions.get((key[0], key[1], name), ""),
            }
        )
        names = [c.strip() for c in columns.split(",") if c.strip()]
        if is_primary:
            table["primary_key"] = names
        if is_unique and columns and all(c in _column_names(table) for c in names):
            unique_sets.setdefault(key, []).append(frozenset(names))

    fk_groups: dict[tuple[str, str, str], dict[str, Any]] = {}
    for r in session.fetch_all(*_my_filtered(_MY_FKS, "k", only)):
        group = fk_groups.setdefault(
            (_text(r[1]), _text(r[2]), _text(r[0])),
            {
                "parent": (_text(r[4]), _text(r[5])),
                "child_columns": [],
                "parent_columns": [],
                "on_delete": _text(r[7]),
                "on_update": _text(r[8]),
            },
        )
        group["child_columns"].append(_text(r[3]))
        group["parent_columns"].append(_text(r[6]))
    relations: list[Relation] = []
    for (schema, table_name, name), group in fk_groups.items():
        if group["parent"] not in tables or (schema, table_name) not in tables:
            continue
        relations.append(
            _relation(
                name=name,
                child=(schema, table_name),
                child_columns=group["child_columns"],
                parent=group["parent"],
                parent_columns=group["parent_columns"],
                on_delete=group["on_delete"],
                on_update=group["on_update"],
                nullable=nullable,
                unique_sets=unique_sets,
            )
        )
    _mark_keys(tables, relations)
    for key, table in tables.items():
        rows = session.fetch_all(f"SHOW CREATE TABLE {_my_ident(key[0])}.{_my_ident(key[1])}")
        table["ddl"] = _text(rows[0][1]).rstrip(";") + ";" if rows and len(rows[0]) > 1 else ""
    return {
        "engine": "mysql",
        "tables": list(tables.values()),
        "relations": relations,
        "truncated": total > MAX_SCHEMA_TABLES,
        "total_tables": total,
        "omitted": max(0, total - MAX_SCHEMA_TABLES),
    }


def _column_names(table: SchemaTable) -> set[str]:
    """Nomes de todas as colunas da tabela (para conferir que o índice não usa expressão)."""
    return {c["name"] for c in table["columns"]}


def read_schema(session: Session, only: set[str] | None = None) -> SchemaView:
    """Lê tabelas, colunas, chaves e DDL do banco da sessão. Levanta `DbAccessError` se falhar.

    `only`: chaves `schema.tabela` a ler; vazio ou None lê todas.
    """
    if not session.read_only:
        raise NotReadOnlyError("A leitura do esquema só roda em sessão somente leitura.")
    if session.server_version.engine == "postgresql":
        return _read_pg(session, only)
    return _read_mysql(session, only)


# --- Vizinhos por chave estrangeira ----------------------------------------------------


class Edge(TypedDict):
    """Uma chave estrangeira declarada, só com as pontas: o bastante para andar um salto."""

    name: str
    child_schema: str
    child_table: str
    parent_schema: str
    parent_table: str


# chaves estrangeiras que saem de ou chegam a alguma das tabelas (filtro por schemas x nomes)
_MY_EDGES = f"""
SELECT r.constraint_name, r.constraint_schema, r.table_name,
       r.unique_constraint_schema, r.referenced_table_name
FROM information_schema.referential_constraints r
WHERE r.constraint_schema NOT IN {_MY_SYSTEM}
  AND ((r.constraint_schema IN ({{s}}) AND r.table_name IN ({{n}}))
    OR (r.unique_constraint_schema IN ({{s}}) AND r.referenced_table_name IN ({{n}})))
"""

_PG_EDGES = """
SELECT k.conname, n.nspname, c.relname, fn.nspname, fc.relname
FROM pg_catalog.pg_constraint k
JOIN pg_catalog.pg_class c ON c.oid = k.conrelid
JOIN pg_catalog.pg_namespace n ON n.oid = c.relnamespace
JOIN pg_catalog.pg_class fc ON fc.oid = k.confrelid
JOIN pg_catalog.pg_namespace fn ON fn.oid = fc.relnamespace
WHERE k.contype = 'f'
  AND ((n.nspname = ANY(%s) AND c.relname = ANY(%s))
    OR (fn.nspname = ANY(%s) AND fc.relname = ANY(%s)))
"""


def read_neighbors(session: Session, tables: set[str]) -> list[Edge]:
    """FKs declaradas entre as tabelas (`schema.tabela`) e outras, nos dois sentidos.

    Consulta leve, sem colunas nem índices: a linhagem anda um salto por vez a partir dela, sem ler
    o esquema inteiro. Relações só por nome de coluna (sem FK declarada) não aparecem.
    """
    if not session.read_only:
        raise NotReadOnlyError("A leitura do esquema só roda em sessão somente leitura.")
    pairs = {tuple(key.split(".", 1)) for key in tables if "." in key}
    if not pairs:
        return []
    schemas = sorted({p[0] for p in pairs})
    names = sorted({p[1] for p in pairs})
    if session.server_version.engine == "postgresql":
        rows = session.fetch_all(_PG_EDGES, (schemas, names, schemas, names))
    else:
        s_marks = ", ".join(["%s"] * len(schemas))
        n_marks = ", ".join(["%s"] * len(names))
        sql = _MY_EDGES.replace("{s}", s_marks).replace("{n}", n_marks)
        rows = session.fetch_all(sql, (*schemas, *names, *schemas, *names))
    edges: list[Edge] = []
    seen: set[tuple[str, ...]] = set()
    for r in rows:
        child = (_text(r[1]), _text(r[2]))
        parent = (_text(r[3]), _text(r[4]))
        if child not in pairs and parent not in pairs:
            continue  # o filtro schemas x nomes é largo: confere o par
        ident = (_text(r[0]), *child, *parent)
        if ident in seen:
            continue
        seen.add(ident)
        edges.append(
            {
                "name": _text(r[0]),
                "child_schema": child[0],
                "child_table": child[1],
                "parent_schema": parent[0],
                "parent_table": parent[1],
            }
        )
    return edges


# --- Árvore leve de nomes -------------------------------------------------------------

MAX_TREE_TABLES = 20000


class SchemaNode(TypedDict):
    name: str
    tables: list[str]


class SchemaNames(TypedDict):
    engine: str
    database: str
    schemas: list[SchemaNode]
    truncated: bool


_PG_NAMES = f"""
SELECT n.nspname, c.relname
FROM pg_catalog.pg_class c JOIN pg_catalog.pg_namespace n ON n.oid = c.relnamespace
WHERE c.relkind IN ('r', 'p') AND {_PG_SKIP}
ORDER BY n.nspname, c.relname
LIMIT {MAX_TREE_TABLES + 1}
"""

_MY_NAMES = f"""
SELECT t.table_schema, t.table_name
FROM information_schema.tables t
WHERE t.table_type = 'BASE TABLE' AND t.table_schema NOT IN {_MY_SYSTEM}
ORDER BY t.table_schema, t.table_name
LIMIT {MAX_TREE_TABLES + 1}
"""


def read_schema_names(session: Session) -> SchemaNames:
    """Só os nomes (schema > tabela): uma consulta leve, sem colunas, índices nem DDL.

    No PostgreSQL a conexão enxerga um banco; no MySQL os "schemas" são os próprios bancos.
    """
    if not session.read_only:
        raise NotReadOnlyError("A leitura do esquema só roda em sessão somente leitura.")
    engine = session.server_version.engine
    rows = session.fetch_all(_PG_NAMES if engine == "postgresql" else _MY_NAMES)
    truncated = len(rows) > MAX_TREE_TABLES
    schemas: dict[str, list[str]] = {}
    for row in rows[:MAX_TREE_TABLES]:
        schemas.setdefault(_text(row[0]), []).append(_text(row[1]))
    database = ""
    if engine == "postgresql":
        found = session.fetch_all("SELECT current_database()")
        database = _text(found[0][0]) if found else ""
    return {
        "engine": engine,
        "database": database,
        "schemas": [{"name": n, "tables": t} for n, t in schemas.items()],
        "truncated": truncated,
    }
