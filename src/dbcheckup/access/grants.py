"""Leitura de permissões: o que um usuário ou grupo pode fazer e de onde vem cada permissão.

Devolve a matriz de permissões por objeto, sempre em sessão somente leitura (ADR-008):

- PostgreSQL: `aclexplode` de `pg_database`, `pg_namespace` e `pg_class` (tabelas, views e
  sequências) e de `pg_default_acl` (permissões padrão, `ALTER DEFAULT PRIVILEGES`); a
  efetiva vem de `has_*_privilege` (já conta herança, superusuário e
  `PUBLIC`). Grupos aninhados vêm de `pg_auth_members` (PostgreSQL 16+: `inherit_option` por
  associação; antes, `rolinherit` do papel).
  Tabelas e schemas são os do banco da conexão; `pg_database` é global.
- MySQL: `mysql.user` (globais), `mysql.global_grants` (dinâmicas), `db`, `tables_priv`,
  `columns_priv`, `role_edges` e `default_roles` (8.0+), e `SHOW GRANTS ... USING` para o que vale
  com as roles ativas. A matriz lista os objetos com permissão **explícita**; a efetiva de um objeto
  já soma o que vem do banco e do global.

Cada permissão traz as origens (`sources`): `direct` (do próprio papel), `inherited` (de um grupo,
com a cadeia em `via`) ou `public` (PostgreSQL). Não lê colunas no PostgreSQL.
"""

from __future__ import annotations

import re
from typing import Any, Literal, TypedDict

from dbcheckup.dbaccess import DbAccessError, ErrorKind, Session
from dbcheckup.server.reader import NotReadOnlyError

PG_INHERIT_OPTION_MAJOR = 16
PG_MAINTAIN_MAJOR = 17
MYSQL_ROLES_MAJOR = 8
#: `USING` só aceita roles concedidas direto à conta (as aninhadas vêm junto)
DIRECT_PATH = 2
DEFAULT_LIMIT = 500
MAX_LIMIT = 2000

Origin = Literal["direct", "inherited", "public", "other", "superuser"]


class AccessGrantsError(Exception):
    """Pedido que não dá para atender (conta inexistente ou ambígua)."""

    def __init__(self, code: str, message: str, details: dict[str, Any] | None = None) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.details = details or {}


class GrantsWarning:
    TRUNCATED = "truncated"  # há mais objetos que o limite
    OTHER_DATABASE = "other_database"  # PostgreSQL: tabelas de outro banco só com conexão nele
    MYSQL_UNREADABLE = "mysql_unreadable"  # sem permissão para ler o schema mysql
    SHOW_GRANTS_FAILED = "show_grants_failed"
    NO_ROLES = "no_roles"  # MySQL 5.7: não há grupos (roles)
    SUPERUSER = "superuser"  # PostgreSQL: superusuário pode tudo, com ou sem permissão guardada


class GrantSource(TypedDict):
    origin: Origin
    #: grupos da cadeia, do mais próximo do papel até o que guarda a permissão (vazio se direta)
    via: list[str]
    grantable: bool
    #: PostgreSQL: quem concedeu; MySQL: vazio
    grantor: str
    #: a herança está valendo (PostgreSQL: INHERIT na cadeia; MySQL: role ativa)
    active: bool
    #: MySQL: em que nível a permissão está guardada (global, database, table, column)
    level: str


class PrivilegeEntry(TypedDict):
    privilege: str
    effective: bool
    sources: list[GrantSource]


class ColumnGrant(TypedDict):
    column: str
    privilege: str
    origin: Origin
    via: list[str]
    active: bool


class GrantObject(TypedDict):
    #: database | schema | table | sequence (PostgreSQL); global | database | table (MySQL)
    kind: str
    database: str
    schema: str
    name: str
    owner: str
    #: PostgreSQL: tabela, partitioned, view, matview, foreign
    relkind: str
    privileges: list[PrivilegeEntry]
    columns: list[ColumnGrant]


class Membership(TypedDict):
    group: str
    #: do papel até o grupo: [papel, grupo intermediário, ..., grupo]
    path: list[str]
    #: toda a cadeia herda (PostgreSQL: INHERIT; MySQL: a role está ativa)
    inherits: bool
    #: MySQL: a role é padrão (ativa no login) ou todas ativam no login
    default_role: bool


class Subject(TypedDict):
    name: str
    host: str
    #: user | group
    kind: str
    #: o papel herda (PostgreSQL: rolinherit; MySQL: roles ativam sozinhas no login)
    inherit: bool
    superuser: bool
    login: bool | None
    locked: bool | None


class DefaultGrant(TypedDict):
    grantee: str
    privilege: str
    grantable: bool
    origin: Origin
    via: list[str]


class DefaultPrivileges(TypedDict):
    #: papel dono: vale para objetos que ELE criar
    owner: str
    owner_origin: Origin
    #: None = todos os schemas
    schema: str | None
    object_type: str
    grants: list[DefaultGrant]


class GrantsResult(TypedDict):
    engine: str
    subject: Subject
    memberships: list[Membership]
    objects: list[GrantObject]
    default_privileges: list[DefaultPrivileges]
    total_objects: int
    returned: int
    #: quantos objetos ficaram de fora (limite e deslocamento)
    omitted: int
    limit: int
    offset: int
    filters: dict[str, str | None]
    warnings: list[str]
    #: MySQL: `SHOW GRANTS ... USING` (o que o servidor diz valer com as roles ativas)
    grants_sql: list[str]


def _text(value: Any) -> str:
    if isinstance(value, bytes):
        return value.decode("utf-8", "replace")
    return "" if value is None else str(value)


def clamp_limit(limit: int | None) -> int:
    if limit is None:
        return DEFAULT_LIMIT
    return max(1, min(int(limit), MAX_LIMIT))


# --- Cadeia de grupos (comum aos dois bancos) -------------------------------------------------

Edge = tuple[str, str, bool]  # (papel membro, grupo, a associação herda)


def membership_chain(
    edges: list[Edge], subject: str, *, root_inherits: bool = True
) -> list[Membership]:
    """Todos os grupos alcançáveis a partir de `subject`, com o caminho e se a cadeia herda.

    Cada grupo aparece uma vez, com o melhor caminho: o que herda, se existir, e o mais curto.
    Ciclos não travam (o PostgreSQL já proíbe, o MySQL aceita).
    """
    by_member: dict[str, list[tuple[str, bool]]] = {}
    for member, group, inherit in edges:
        by_member.setdefault(member, []).append((group, inherit))
    best: dict[str, tuple[list[str], bool]] = {}
    queue: list[tuple[str, list[str], bool]] = [(subject, [subject], root_inherits)]
    while queue:
        current, path, inherits = queue.pop(0)
        for group, edge_inherits in by_member.get(current, []):
            if group == subject:
                continue
            new_path = [*path, group]
            new_inherits = inherits and edge_inherits
            known = best.get(group)
            if known is not None and (known[1] or not new_inherits):
                continue  # já tem caminho igual ou melhor
            best[group] = (new_path, new_inherits)
            queue.append((group, new_path, new_inherits))
    return [
        {"group": g, "path": p, "inherits": i, "default_role": False}
        for g, (p, i) in sorted(best.items(), key=lambda kv: (len(kv[1][0]), kv[0].lower()))
    ]


def _paginate(items: list[GrantObject], limit: int, offset: int) -> list[GrantObject]:
    return items[offset : offset + limit]


# --- PostgreSQL ------------------------------------------------------------------------------

_PG_ROLE = """
SELECT oid::bigint, rolname, rolinherit, rolsuper, rolcanlogin FROM pg_catalog.pg_roles
WHERE rolname = %s
"""
_PG_EDGES_OLD = """
SELECT mr.rolname, g.rolname, mr.rolinherit
FROM pg_catalog.pg_auth_members m
JOIN pg_catalog.pg_roles g ON g.oid = m.roleid
JOIN pg_catalog.pg_roles mr ON mr.oid = m.member
"""
_PG_EDGES_NEW = """
SELECT mr.rolname, g.rolname, m.inherit_option
FROM pg_catalog.pg_auth_members m
JOIN pg_catalog.pg_roles g ON g.oid = m.roleid
JOIN pg_catalog.pg_roles mr ON mr.oid = m.member
"""
_PG_OIDS = "SELECT rolname, oid::bigint FROM pg_catalog.pg_roles WHERE rolname = ANY(%s)"

_PG_SYSTEM = "n.nspname <> 'information_schema' AND n.nspname !~ '^pg_'"

_PG_OBJECTS = """
WITH subj AS (SELECT %s::name AS role, %s::oid[] AS oids),
objs AS (
  SELECT 0 AS ord, 'database' AS kind, d.datname::text AS db, ''::text AS sch,
         d.datname::text AS name, d.oid AS oid, pg_catalog.pg_get_userbyid(d.datdba)::text AS owner,
         COALESCE(d.datacl, pg_catalog.acldefault('d', d.datdba)) AS acl, ''::text AS relkind
  FROM pg_catalog.pg_database d WHERE NOT d.datistemplate AND d.datallowconn
  UNION ALL
  SELECT 1, 'schema', current_database()::text, n.nspname::text, n.nspname::text, n.oid,
         pg_catalog.pg_get_userbyid(n.nspowner)::text,
         COALESCE(n.nspacl, pg_catalog.acldefault('n', n.nspowner)), ''
  FROM pg_catalog.pg_namespace n WHERE {system}
  UNION ALL
  SELECT CASE WHEN c.relkind = 'S' THEN 3 ELSE 2 END,
         CASE WHEN c.relkind = 'S' THEN 'sequence' ELSE 'table' END,
         current_database()::text, n.nspname::text, c.relname::text, c.oid,
         pg_catalog.pg_get_userbyid(c.relowner)::text,
         COALESCE(c.relacl, pg_catalog.acldefault(
           (CASE WHEN c.relkind = 'S' THEN 's' ELSE 'r' END)::"char", c.relowner)),
         c.relkind::text
  FROM pg_catalog.pg_class c JOIN pg_catalog.pg_namespace n ON n.oid = c.relnamespace
  WHERE c.relkind IN ('r', 'p', 'v', 'm', 'f', 'S') AND {system}
),
page AS (
  SELECT objs.*, count(*) OVER () AS total FROM objs
  WHERE {filters}
  ORDER BY ord, sch, name LIMIT %s OFFSET %s
)
SELECT page.kind, page.db, page.sch, page.name, page.owner, page.relkind, page.total,
  CASE page.kind
    WHEN 'database' THEN ARRAY(SELECT p FROM unnest(ARRAY['CREATE', 'CONNECT', 'TEMPORARY']) p
      WHERE pg_catalog.has_database_privilege(subj.role, page.oid, p))
    WHEN 'schema' THEN ARRAY(SELECT p FROM unnest(ARRAY['USAGE', 'CREATE']) p
      WHERE pg_catalog.has_schema_privilege(subj.role, page.oid, p))
    WHEN 'sequence' THEN ARRAY(SELECT p FROM unnest(ARRAY['USAGE', 'SELECT', 'UPDATE']) p
      WHERE pg_catalog.has_sequence_privilege(subj.role, page.oid, p))
    ELSE ARRAY(SELECT p FROM unnest(ARRAY[{table_privs}]) p
      WHERE pg_catalog.has_table_privilege(subj.role, page.oid, p))
  END AS effective,
  a.grantee::bigint, a.privilege_type, a.is_grantable, a.grantor::bigint
FROM page CROSS JOIN subj
LEFT JOIN LATERAL (
  SELECT x.grantee, x.privilege_type, x.is_grantable, x.grantor
  FROM pg_catalog.aclexplode(page.acl) x
  WHERE x.grantee = ANY(subj.oids) OR x.grantee = 0
) a ON true
ORDER BY page.ord, page.sch, page.name, a.privilege_type
"""

_PG_DEFAULTS = """
SELECT d.defaclrole::bigint, pg_catalog.pg_get_userbyid(d.defaclrole)::text,
       COALESCE(n.nspname, '')::text, d.defaclobjtype::text,
       x.grantee::bigint,
       CASE WHEN x.grantee = 0 THEN 'PUBLIC' ELSE pg_catalog.pg_get_userbyid(x.grantee)::text END,
       x.privilege_type, x.is_grantable
FROM pg_catalog.pg_default_acl d
LEFT JOIN pg_catalog.pg_namespace n ON n.oid = d.defaclnamespace
CROSS JOIN LATERAL pg_catalog.aclexplode(d.defaclacl) x
WHERE (x.grantee = ANY(%s::oid[]) OR x.grantee = 0 OR d.defaclrole = ANY(%s::oid[]))
  {schema_filter}
ORDER BY 2, 3, 4, 6, 7
"""

_PG_DEFAULT_TYPES = {
    "r": "table",
    "S": "sequence",
    "f": "function",
    "T": "type",
    "n": "schema",
}
_PG_TABLE_PRIVS = ["SELECT", "INSERT", "UPDATE", "DELETE", "TRUNCATE", "REFERENCES", "TRIGGER"]
_PG_RELKIND = {"r": "table", "p": "partitioned", "v": "view", "m": "matview", "f": "foreign"}


def _pg_filters(
    database: str | None,
    schema: str | None,
    table: str | None,
    current_db: str,
) -> tuple[str, list[Any], list[str]]:
    """Condição SQL, parâmetros e avisos dos filtros por banco, schema e tabela."""
    conds: list[str] = []
    params: list[Any] = []
    warnings: list[str] = []
    other_db = database is not None and database != current_db
    if other_db:
        warnings.append(GrantsWarning.OTHER_DATABASE)
        conds.append("kind = 'database' AND name = %s")
        params.append(database)
    elif schema or table:
        conds.append("kind <> 'database'")
    elif database:
        conds.append("(kind <> 'database' OR name = %s)")
        params.append(database)
    if schema and not other_db:
        conds.append("sch = %s")
        params.append(schema)
    if table and not other_db:
        conds.append("kind IN ('table', 'sequence') AND name = %s")
        params.append(table)
    return (" AND ".join(conds) or "true"), params, warnings


def _pg_chain(session: Session, name: str) -> list[Membership]:
    modern = session.server_version.major >= PG_INHERIT_OPTION_MAJOR
    rows = session.fetch_all(_PG_EDGES_NEW if modern else _PG_EDGES_OLD)
    edges: list[Edge] = [(_text(m), _text(g), bool(i)) for m, g, i in rows]
    return membership_chain(edges, name)


def _pg_source(
    grantee: int,
    subject_oid: int,
    chain_by_oid: dict[int, Membership],
    names: dict[int, str],
) -> tuple[Origin, list[str], bool]:
    if grantee == 0:
        return "public", [], True
    if grantee == subject_oid:
        return "direct", [], True
    member = chain_by_oid.get(grantee)
    if member is not None:
        return "inherited", member["path"][1:], member["inherits"]
    return "other", [names.get(grantee, str(grantee))], False


def _read_pg_defaults(  # noqa: PLR0913, PLR0917
    session: Session,
    oids: list[int],
    subject_oid: int,
    chain_by_oid: dict[int, Membership],
    names: dict[int, str],
    schema: str | None,
) -> list[DefaultPrivileges]:
    params: list[Any] = [oids, oids]
    schema_filter = ""
    if schema:
        schema_filter = "AND (n.nspname IS NULL OR n.nspname = %s)"
        params.append(schema)
    grouped: dict[tuple[str, str, str], DefaultPrivileges] = {}
    for owner_oid, owner, sch, objtype, grantee, grantee_name, priv, grantable in session.fetch_all(
        _PG_DEFAULTS.format(schema_filter=schema_filter), tuple(params)
    ):
        owner_origin, _, _ = _pg_source(int(owner_oid), subject_oid, chain_by_oid, names)
        if owner_origin == "public":  # pragma: no cover  (dono nunca é PUBLIC)
            owner_origin = "other"
        origin, via, _ = _pg_source(int(grantee), subject_oid, chain_by_oid, names)
        key = (_text(owner), _text(sch), _text(objtype))
        entry = grouped.setdefault(
            key,
            {
                "owner": _text(owner),
                "owner_origin": owner_origin,
                "schema": _text(sch) or None,
                "object_type": _PG_DEFAULT_TYPES.get(_text(objtype), _text(objtype)),
                "grants": [],
            },
        )
        entry["grants"].append(
            {
                "grantee": _text(grantee_name),
                "privilege": _text(priv),
                "grantable": bool(grantable),
                "origin": origin,
                "via": via,
            }
        )
    return list(grouped.values())


def _read_postgres(  # noqa: PLR0913
    session: Session,
    name: str,
    *,
    database: str | None,
    schema: str | None,
    table: str | None,
    include_system: bool,
    limit: int,
    offset: int,
) -> GrantsResult:
    role = session.fetch_all(_PG_ROLE, (name,))
    if not role:
        raise AccessGrantsError("role_not_found", f"O papel {name} não existe.", {"name": name})
    subject_oid, _, rolinherit, rolsuper, can_login = role[0]
    subject_oid = int(subject_oid)
    chain = _pg_chain(session, name)
    names_rows = session.fetch_all(_PG_OIDS, ([m["group"] for m in chain],))
    chain_by_oid: dict[int, Membership] = {}
    names: dict[int, str] = {subject_oid: name}
    for group_name, oid in names_rows:
        names[int(oid)] = _text(group_name)
        chain_by_oid[int(oid)] = next(m for m in chain if m["group"] == _text(group_name))
    oids = [subject_oid, *chain_by_oid]
    current_db = _text(session.fetch_all("SELECT current_database()")[0][0])
    where, fparams, warnings = _pg_filters(database, schema, table, current_db)
    system = "true" if include_system else _PG_SYSTEM
    table_privs = (
        [*_PG_TABLE_PRIVS, "MAINTAIN"]
        if session.server_version.major >= PG_MAINTAIN_MAJOR
        else _PG_TABLE_PRIVS
    )
    sql = _PG_OBJECTS.format(
        system=system,
        filters=where,
        table_privs=", ".join(f"'{p}'" for p in table_privs),
    )
    rows = session.fetch_all(sql, (name, oids, *fparams, limit, offset))
    objects: dict[tuple[str, str, str], GrantObject] = {}
    total = 0
    grantor_names: dict[int, str] = dict(names)
    for row in rows:
        kind, db, sch, obj_name, owner, relkind, total_n, effective = row[:8]
        grantee, priv, grantable, grantor = row[8:]
        total = int(total_n)
        key = (_text(kind), _text(sch), _text(obj_name))
        obj = objects.get(key)
        if obj is None:
            obj = {
                "kind": _text(kind),
                "database": _text(db),
                "schema": _text(sch),
                "name": _text(obj_name),
                "owner": _text(owner),
                "relkind": _PG_RELKIND.get(_text(relkind), ""),
                "privileges": [],
                "columns": [],
            }
            objects[key] = obj
            eff = {_text(p) for p in (effective or [])}
            obj["privileges"] = [
                {"privilege": p, "effective": True, "sources": []} for p in sorted(eff)
            ]
        if grantee is None:
            continue
        origin, via, active = _pg_source(int(grantee), subject_oid, chain_by_oid, grantor_names)
        entry = next((e for e in obj["privileges"] if e["privilege"] == _text(priv)), None)
        if entry is None:  # concedida, mas não efetiva (cadeia NOINHERIT)
            entry = {"privilege": _text(priv), "effective": False, "sources": []}
            obj["privileges"].append(entry)
        entry["sources"].append(
            {
                "origin": origin,
                "via": via,
                "grantable": bool(grantable),
                "grantor": grantor_names.get(int(grantor), "") if grantor is not None else "",
                "active": active,
                "level": _text(kind),
            }
        )
    if rolsuper:
        warnings.append(GrantsWarning.SUPERUSER)
        for obj in objects.values():
            for entry in obj["privileges"]:
                if not entry["sources"]:
                    entry["sources"].append(
                        {
                            "origin": "superuser",
                            "via": [],
                            "grantable": True,
                            "grantor": "",
                            "active": True,
                            "level": obj["kind"],
                        }
                    )
    for obj in objects.values():
        obj["privileges"].sort(key=lambda e: e["privilege"])
    defaults = _read_pg_defaults(session, oids, subject_oid, chain_by_oid, names, schema)
    ordered = sorted(objects.values(), key=_pg_order)
    return {
        "engine": "postgresql",
        "subject": {
            "name": name,
            "host": "",
            "kind": "user" if can_login else "group",
            "inherit": bool(rolinherit),
            "superuser": bool(rolsuper),
            "login": bool(can_login),
            "locked": None,
        },
        "memberships": chain,
        "objects": ordered,
        "default_privileges": defaults,
        "total_objects": total,
        "returned": len(ordered),
        "omitted": max(0, total - offset - len(ordered)),
        "limit": limit,
        "offset": offset,
        "filters": {"database": database, "schema": schema, "table": table},
        "warnings": warnings,
        "grants_sql": [],
    }


_PG_KIND_ORDER = {"database": 0, "schema": 1, "table": 2, "sequence": 3}


def _pg_order(obj: GrantObject) -> tuple[int, str, str]:
    return (_PG_KIND_ORDER.get(obj["kind"], 9), obj["schema"], obj["name"])


# --- MySQL -----------------------------------------------------------------------------------

_MY_PRIV_NAMES = {
    "create_tmp_table": "CREATE TEMPORARY TABLES",
    "show_db": "SHOW DATABASES",
    "lock_tables": "LOCK TABLES",
    "repl_slave": "REPLICATION SLAVE",
    "repl_client": "REPLICATION CLIENT",
    "create_view": "CREATE VIEW",
    "show_view": "SHOW VIEW",
    "create_routine": "CREATE ROUTINE",
    "alter_routine": "ALTER ROUTINE",
    "create_user": "CREATE USER",
    "create_role": "CREATE ROLE",
    "drop_role": "DROP ROLE",
    "create_tablespace": "CREATE TABLESPACE",
}
#: privilégios que existem em tabela (os de `tables_priv`); só estes sobem de banco para tabela
_MY_TABLE_PRIVS = {
    "SELECT",
    "INSERT",
    "UPDATE",
    "DELETE",
    "CREATE",
    "DROP",
    "REFERENCES",
    "INDEX",
    "ALTER",
    "CREATE VIEW",
    "SHOW VIEW",
    "TRIGGER",
}


def my_priv_name(column: str) -> str:
    """`Create_tmp_table_priv` -> `CREATE TEMPORARY TABLES`."""
    base = column.lower().removesuffix("_priv")
    return _MY_PRIV_NAMES.get(base, base.replace("_", " ").upper())


def quote_literal(value: str) -> str:
    return "'" + value.replace("\\", "\\\\").replace("'", "''") + "'"


def _like_to_regex(pattern: str) -> re.Pattern[str]:
    """Nome de banco de `mysql.db` (`\\_`, `_` e `%`) como expressão regular."""
    out = []
    i = 0
    while i < len(pattern):
        ch = pattern[i]
        if ch == "\\" and i + 1 < len(pattern):
            out.append(re.escape(pattern[i + 1]))
            i += 2
            continue
        out.append(".*" if ch == "%" else "." if ch == "_" else re.escape(ch))
        i += 1
    return re.compile("^" + "".join(out) + "$", re.IGNORECASE | re.DOTALL)


Account = tuple[str, str]  # (usuário, host)

_MY_ACCOUNT_IN = "(`User`, `Host`) IN ({marks})"


def _account_label(account: Account) -> str:
    return f"{account[0]}@{account[1]}"


def _my_chain(
    edges: list[tuple[Account, Account]],
    defaults: set[tuple[Account, Account]],
    subject: Account,
    *,
    activate_all: bool,
    subject_is_role: bool,
) -> list[tuple[Account, Membership]]:
    by_label = {_account_label(a): a for e in edges for a in e}
    plain = [(_account_label(m), _account_label(g), True) for m, g in edges]
    chain = membership_chain(plain, _account_label(subject))
    result: list[tuple[Account, Membership]] = []
    for item in chain:
        first = item["path"][1]
        first_account = by_label[first]
        is_default = (subject, first_account) in defaults
        active = subject_is_role or activate_all or is_default
        item["inherits"] = active
        item["default_role"] = is_default or activate_all
        result.append((by_label[item["group"]], item))
    return result


def _my_rows(session: Session, sql: str, accounts: list[Account]) -> list[dict[str, Any]]:
    marks = ", ".join(["(%s, %s)"] * len(accounts))
    flat = tuple(part for account in accounts for part in account)
    result = session.query(sql.format(marks=marks), flat)
    return result.dicts()


_MY_USER_ROWS = "SELECT * FROM mysql.user WHERE (`User`, `Host`) IN ({marks})"
_MY_GLOBAL_GRANTS = (
    "SELECT `USER` AS `User`, `HOST` AS `Host`, PRIV, WITH_GRANT_OPTION "
    "FROM mysql.global_grants WHERE (`USER`, `HOST`) IN ({marks})"
)
_MY_DB_ROWS = "SELECT * FROM mysql.db WHERE (`User`, `Host`) IN ({marks})"
_MY_TABLES_ROWS = (
    "SELECT `User`, `Host`, `Db`, Table_name, Table_priv, Column_priv "
    "FROM mysql.tables_priv WHERE (`User`, `Host`) IN ({marks})"
)
_MY_COLUMNS_ROWS = (
    "SELECT `User`, `Host`, `Db`, Table_name, Column_name, Column_priv "
    "FROM mysql.columns_priv WHERE (`User`, `Host`) IN ({marks})"
)


class _MyBuilder:
    """Junta as linhas das tabelas do schema mysql em objetos com origem por permissão."""

    def __init__(self, subject: Account, chain: list[tuple[Account, Membership]]) -> None:
        self.subject = subject
        self.membership = {acc: m for acc, m in chain}
        # (kind, db, table) -> privilégio -> fontes
        self.privs: dict[tuple[str, str, str], dict[str, list[GrantSource]]] = {}
        self.columns: dict[tuple[str, str, str], list[ColumnGrant]] = {}

    def origin(self, account: Account) -> tuple[Origin, list[str], bool]:
        if account == self.subject:
            return "direct", [], True
        member = self.membership[account]
        return "inherited", member["path"][1:], member["inherits"]

    def add(  # noqa: PLR0913, PLR0917
        self, account: Account, kind: str, db: str, table: str, priv: str, grantable: bool
    ) -> None:
        origin, via, active = self.origin(account)
        self.privs.setdefault((kind, db, table), {}).setdefault(priv, []).append(
            {
                "origin": origin,
                "via": via,
                "grantable": grantable,
                "grantor": "",
                "active": active,
                "level": kind,
            }
        )

    def add_column(self, account: Account, db: str, table: str, column: str, priv: str) -> None:
        origin, via, active = self.origin(account)
        self.columns.setdefault(("table", db, table), []).append(
            {"column": column, "privilege": priv, "origin": origin, "via": via, "active": active}
        )
        self.privs.setdefault(("table", db, table), {})


def _my_covering(builder: _MyBuilder, kind: str, db: str) -> dict[str, list[GrantSource]]:
    """Permissões que chegam a um banco (do global) ou a uma tabela (do global e do banco)."""
    found: dict[str, list[GrantSource]] = {}
    for (k, pattern, _), privs in builder.privs.items():
        if k == "global" or (
            k == "database" and kind == "table" and _like_to_regex(pattern).match(db)
        ):
            for priv, sources in privs.items():
                if kind == "table" and priv not in _MY_TABLE_PRIVS:
                    continue
                found.setdefault(priv, []).extend(sources)
    return found


def _my_objects(builder: _MyBuilder) -> list[GrantObject]:
    keys = set(builder.privs) | set(builder.columns)
    objects: list[GrantObject] = []
    for key in sorted(
        keys, key=lambda k: ({"global": 0, "database": 1, "table": 2}[k[0]], k[1], k[2])
    ):
        kind, db, table = key
        merged: dict[str, list[GrantSource]] = {
            p: list(s) for p, s in builder.privs.get(key, {}).items()
        }
        if kind != "global":
            for priv, sources in _my_covering(builder, kind, db).items():
                merged.setdefault(priv, []).extend(sources)
        entries: list[PrivilegeEntry] = [
            {
                "privilege": priv,
                "effective": any(s["active"] for s in sources),
                "sources": sources,
            }
            for priv, sources in sorted(merged.items())
        ]
        objects.append(
            {
                "kind": kind,
                "database": db,
                "schema": db,
                "name": table or db or "*",
                "owner": "",
                "relkind": "",
                "privileges": entries,
                "columns": builder.columns.get(key, []),
            }
        )
    return objects


def _my_matches(obj: GrantObject, database: str | None, table: str | None) -> bool:
    if table and not (obj["kind"] == "table" and obj["name"] == table):
        return False
    if database and obj["kind"] != "global":
        # o filtro por banco acha também os padrões (`app\\_%`) que cobrem o nome
        return obj["database"] == database or bool(_like_to_regex(obj["database"]).match(database))
    return True  # o global vale para qualquer banco


def resolve_account(session: Session, name: str, host: str) -> tuple[Account, bool | None]:
    if host:
        rows = session.fetch_all(
            "SELECT `User`, `Host`, account_locked FROM mysql.user "
            "WHERE `User` = %s AND `Host` = %s",
            (name, host),
        )
    else:
        rows = session.fetch_all(
            "SELECT `User`, `Host`, account_locked FROM mysql.user WHERE `User` = %s", (name,)
        )
    if not rows:
        raise AccessGrantsError(
            "account_not_found", f"A conta {name} não existe.", {"name": name, "host": host}
        )
    if len(rows) > 1:
        raise AccessGrantsError(
            "ambiguous_account",
            f"Há mais de uma conta {name}: informe o host.",
            {"name": name, "hosts": sorted(_text(r[1]) for r in rows)},
        )
    return (_text(rows[0][0]), _text(rows[0][1])), _text(rows[0][2]) == "Y"


def _my_load(  # noqa: PLR0912
    session: Session, accounts: list[Account], builder: _MyBuilder, *, has_roles: bool
) -> None:
    """Lê as tabelas do schema mysql e põe as permissões no `builder`."""
    for row in _my_rows(session, _MY_USER_ROWS, accounts):
        account = (_text(row["user"]), _text(row["host"]))
        grant_option = _text(row.get("grant_priv")) == "Y"
        for column, value in row.items():
            if column.endswith("_priv") and column != "grant_priv" and _text(value) == "Y":
                builder.add(account, "global", "", "", my_priv_name(column), grant_option)
    if has_roles:
        for row in _my_rows(session, _MY_GLOBAL_GRANTS, accounts):
            account = (_text(row["user"]), _text(row["host"]))
            builder.add(
                account,
                "global",
                "",
                "",
                _text(row["priv"]),
                _text(row["with_grant_option"]) == "Y",
            )
    for row in _my_rows(session, _MY_DB_ROWS, accounts):
        account = (_text(row["user"]), _text(row["host"]))
        grant_option = _text(row.get("grant_priv")) == "Y"
        for column, value in row.items():
            if column.endswith("_priv") and column != "grant_priv" and _text(value) == "Y":
                builder.add(
                    account,
                    "database",
                    _text(row["db"]),
                    "",
                    my_priv_name(column),
                    grant_option,
                )
    for row in _my_rows(session, _MY_TABLES_ROWS, accounts):
        account = (_text(row["user"]), _text(row["host"]))
        privs = [p for p in _text(row["table_priv"]).split(",") if p]
        grant_option = "Grant" in privs
        for priv in privs:
            if priv != "Grant":
                builder.add(
                    account,
                    "table",
                    _text(row["db"]),
                    _text(row["table_name"]),
                    priv.upper(),
                    grant_option,
                )
    for row in _my_rows(session, _MY_COLUMNS_ROWS, accounts):
        account = (_text(row["user"]), _text(row["host"]))
        for priv in (p for p in _text(row["column_priv"]).split(",") if p):
            builder.add_column(
                account,
                _text(row["db"]),
                _text(row["table_name"]),
                _text(row["column_name"]),
                priv.upper(),
            )


def _my_show_grants(session: Session, subject: Account, active_roles: list[Account]) -> list[str]:
    """`SHOW GRANTS FOR conta USING roles ativas`: o que o servidor diz valer."""
    using = (
        " USING " + ", ".join(f"{quote_literal(u)}@{quote_literal(h)}" for u, h in active_roles)
        if active_roles
        else ""
    )
    sql = f"SHOW GRANTS FOR {quote_literal(subject[0])}@{quote_literal(subject[1])}{using}"
    return [_text(r[0]) for r in session.fetch_all(sql)]


def _read_mysql(  # noqa: PLR0913
    session: Session,
    name: str,
    host: str,
    *,
    database: str | None,
    schema: str | None,
    table: str | None,
    limit: int,
    offset: int,
) -> GrantsResult:
    database = database or schema
    warnings: list[str] = []
    try:
        subject, locked = resolve_account(session, name, host)
    except DbAccessError as exc:
        if exc.kind != ErrorKind.PERMISSION_DENIED:
            raise
        raise AccessGrantsError(
            "mysql_unreadable", "O usuário do app não lê o schema mysql.", {"detail": exc.detail}
        ) from None
    has_roles = (
        session.server_version.major >= MYSQL_ROLES_MAJOR
        and session.server_version.product == "mysql"
    )
    edges: list[tuple[Account, Account]] = []
    defaults: set[tuple[Account, Account]] = set()
    activate_all = False
    if has_roles:
        for fu, fh, tu, th in session.fetch_all(
            "SELECT FROM_USER, FROM_HOST, TO_USER, TO_HOST FROM mysql.role_edges"
        ):
            edges.append(((_text(tu), _text(th)), (_text(fu), _text(fh))))
        for du, dh, u, h in session.fetch_all(
            "SELECT DEFAULT_ROLE_USER, DEFAULT_ROLE_HOST, `USER`, `HOST` FROM mysql.default_roles"
        ):
            defaults.add(((_text(u), _text(h)), (_text(du), _text(dh))))
        activate_all = bool(
            int(session.fetch_all("SELECT @@GLOBAL.activate_all_roles_on_login")[0][0])
        )
    else:
        warnings.append(GrantsWarning.NO_ROLES)
    is_role = any(g == subject for _, g in edges)
    chain = _my_chain(edges, defaults, subject, activate_all=activate_all, subject_is_role=is_role)
    accounts: list[Account] = [subject, *(acc for acc, _ in chain)]
    builder = _MyBuilder(subject, chain)
    try:
        _my_load(session, accounts, builder, has_roles=has_roles)
    except DbAccessError as exc:
        if exc.kind != ErrorKind.PERMISSION_DENIED:
            raise
        warnings.append(GrantsWarning.MYSQL_UNREADABLE)
    grants_sql: list[str] = []
    try:
        grants_sql = _my_show_grants(
            session,
            subject,
            [acc for acc, m in chain if m["inherits"] and len(m["path"]) == DIRECT_PATH],
        )
    except DbAccessError:
        warnings.append(GrantsWarning.SHOW_GRANTS_FAILED)
    all_objects = [o for o in _my_objects(builder) if _my_matches(o, database, table)]
    page = _paginate(all_objects, limit, offset)
    memberships = [m for _, m in chain]
    return {
        "engine": "mysql",
        "subject": {
            "name": subject[0],
            "host": subject[1],
            "kind": "group" if is_role else "user",
            "inherit": activate_all,
            "superuser": any(
                p["privilege"] == "SUPER"
                for o in all_objects
                if o["kind"] == "global"
                for p in o["privileges"]
            ),
            "login": None,
            "locked": locked,
        },
        "memberships": memberships,
        "objects": page,
        "default_privileges": [],
        "total_objects": len(all_objects),
        "returned": len(page),
        "omitted": max(0, len(all_objects) - offset - len(page)),
        "limit": limit,
        "offset": offset,
        "filters": {"database": database, "schema": None, "table": table},
        "warnings": warnings,
        "grants_sql": grants_sql,
    }


# --- Leitura ---------------------------------------------------------------------------------


def read_grants(  # noqa: PLR0913
    session: Session,
    name: str,
    host: str = "",
    *,
    database: str | None = None,
    schema: str | None = None,
    table: str | None = None,
    include_system: bool = False,
    limit: int | None = None,
    offset: int = 0,
) -> GrantsResult:
    """Matriz de permissões de um usuário ou grupo, com a origem de cada uma.

    `database`, `schema` e `table` filtram (igualdade); `limit` (padrão 500, máximo 2000) e `offset`
    paginam, e `omitted` diz quantos objetos ficaram de fora. No MySQL `schema` é o próprio banco.
    """
    if not session.read_only:
        raise NotReadOnlyError("A leitura das permissões só roda em sessão somente leitura.")
    if not name:
        raise AccessGrantsError("invalid_params", "Informe o usuário ou o grupo.")
    size = clamp_limit(limit)
    start = max(0, int(offset))
    result = (
        _read_mysql(
            session,
            name,
            host,
            database=database or None,
            schema=schema or None,
            table=table or None,
            limit=size,
            offset=start,
        )
        if session.server_version.engine == "mysql"
        else _read_postgres(
            session,
            name,
            database=database or None,
            schema=schema or None,
            table=table or None,
            include_system=include_system,
            limit=size,
            offset=start,
        )
    )
    if result["omitted"] > 0:
        result["warnings"].append(GrantsWarning.TRUNCATED)
    return result


__all__ = [
    "AccessGrantsError",
    "GrantsResult",
    "GrantsWarning",
    "membership_chain",
    "read_grants",
]
