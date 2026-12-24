"""O plano: um só `ALTER TABLE`, um `CREATE INDEX` por índice, cada um com o risco.

Não acessa o banco.

No MySQL o comando leva `ALGORITHM` e `LOCK` iguais ao risco mostrado: se o servidor não puder
cumprir, recusa e nada muda. O risco da tabela toda é o pior entre as mudanças.
"""

from __future__ import annotations

from dataclasses import dataclass, field

from dbcheckup.altertable.model import (
    Changes,
    ColumnChange,
    ColumnInfo,
    DesignPlan,
    Lock,
    Msg,
    NewIndex,
    Rewrite,
    Statement,
    TableInfo,
    msg,
)
from dbcheckup.altertable.mysql_column import ColumnDefinition
from dbcheckup.altertable.reader import column_type, is_long_type, type_lock
from dbcheckup.altertable.types import (
    SqlType,
    UnsafeTextError,
    conversion_risk,
    family_of,
    fsp,
    is_current_timestamp,
    is_literal,
    is_parenthesized,
    literal_fits,
    parse_default,
    parse_type,
    type_sql,
)
from dbcheckup.editor.edit import quote_ident

MYSQL_NAME_CHARS = 64
PG_NAME_BYTES = 63
#: MySQL: até este tamanho em bytes o varchar guarda o comprimento em 1 byte
ONE_BYTE_LENGTH = 255

# MySQL, do mais leve ao mais pesado
INSTANT, INPLACE, REBUILD, COPY = range(4)


@dataclass
class ColumnPlan:
    """Uma coluna que muda de verdade, já validada."""

    column: ColumnInfo
    new_type_sql: str | None = None
    old_type: SqlType | None = None
    new_type: SqlType | None = None
    nullable: bool | None = None
    default_changed: bool = False
    default: str | None = None
    risks: set[str] = field(default_factory=set)

    @property
    def final_type(self) -> SqlType | None:
        return self.new_type or self.old_type

    @property
    def final_nullable(self) -> bool:
        return self.column.nullable if self.nullable is None else self.nullable


def resolve_columns(info: TableInfo, changes: Changes) -> tuple[list[ColumnPlan], list[Msg]]:
    """Valida cada mudança de coluna e descarta o que não muda nada."""
    plans: list[ColumnPlan] = []
    problems: list[Msg] = []
    for change in changes.columns:
        column = info.column(change.name)
        if column is None:
            problems.append(msg("unknown_column", column=change.name))
            continue
        plan, problem = _resolve(info, column, change)
        if problem is not None:
            problems.append(problem)
        elif plan is not None:
            plans.append(plan)
    return plans, problems


def _resolve(  # noqa: PLR0912 - uma verificação por parte da mudança
    info: TableInfo, column: ColumnInfo, change: ColumnChange
) -> tuple[ColumnPlan | None, Msg | None]:
    plan = ColumnPlan(column, old_type=column_type(info, column))
    if change.type is not None:
        try:
            new_type = parse_type(info.engine, change.type)
        except UnsafeTextError:
            return None, msg("invalid_type", column=column.name)
        if new_type != plan.old_type:
            target = info.targets.get(column.name)
            if info.engine == "postgresql" and (target is None or not target.valid):
                return None, msg("invalid_type", column=column.name)
            plan.new_type, plan.new_type_sql = new_type, type_sql(change.type)
    if change.nullable is not None and change.nullable != column.nullable:
        plan.nullable = change.nullable
    if change.has_default:
        default = None
        if change.default is not None:
            try:
                default = parse_default(info.engine, change.default)
            except UnsafeTextError:
                return None, msg("invalid_default", column=column.name)
        if default != column.default:
            plan.default_changed, plan.default = True, default
    if not (plan.new_type or plan.nullable is not None or plan.default_changed):
        return None, None
    problem = _refusal(info, plan)
    if problem is not None:
        return None, problem
    if plan.new_type is not None and plan.old_type is not None:
        plan.risks = conversion_risk(info.engine, plan.old_type, plan.new_type, column.char_bytes)
    elif plan.new_type is not None:
        plan.risks = {"may_not_fit"}
    return plan, None


def _refusal(info: TableInfo, plan: ColumnPlan) -> Msg | None:  # noqa: PLR0911 - um por motivo
    column, name = plan.column, plan.column.name
    if column.generated:
        return msg("generated_column")
    if plan.new_type is not None and (locked := type_lock(info, column)):
        return locked
    if plan.nullable and column.is_primary:
        return msg("primary_nullable", column=name)
    if plan.default_changed and plan.default is not None:
        if column.identity or (column.auto_increment and info.engine == "mysql"):
            return msg("invalid_default", column=name)
        if plan.default.lower() == "null" and not plan.final_nullable:
            return msg("default_required_not_null", column=name)
    final = plan.final_type
    value = plan.default if plan.default_changed else column.default
    if (
        (plan.default_changed or plan.new_type is not None)
        and value is not None
        and final is not None
        and not literal_fits(final, value)
    ):
        return msg("invalid_default", column=name)
    # TEXT, BLOB e JSON do MySQL só aceitam padrão entre parênteses
    literal = value is not None and is_literal(value) and value.lower() != "null"
    if literal and is_long_type(info, final):
        return msg("invalid_default", column=name)
    definition: ColumnDefinition | None = column.definition
    if (
        definition is not None
        and definition.on_update
        and plan.new_type is not None
        and plan.new_type.base not in ("datetime", "timestamp")
    ):
        return msg("invalid_type", column=name)
    return None


# --- índices --------------------------------------------------------------------------------------


def _name_is_valid(info: TableInfo, name: str) -> bool:
    if not name.strip() or "\x00" in name or name != name.rstrip():
        return False
    if info.engine == "mysql":
        return len(name) <= MYSQL_NAME_CHARS and name.upper() != "PRIMARY"
    return len(name.encode()) <= PG_NAME_BYTES


def resolve_indexes(
    info: TableInfo, changes: Changes, columns: list[ColumnPlan]
) -> tuple[list[NewIndex], list[Msg], list[Msg]]:
    """Índices válidos, problemas e avisos (índice parecido ou que o novo substitui)."""
    fold = str.lower if info.engine == "mysql" else str
    taken = {fold(i.name) for i in info.indexes} | {fold(n) for n in info.taken_names}
    new_types = {p.column.name: p.final_type for p in columns}
    good: list[NewIndex] = []
    problems: list[Msg] = []
    warnings: list[Msg] = []
    for index in changes.indexes:
        found = len(problems)
        if not _name_is_valid(info, index.name):
            problems.append(msg("index_name_invalid", index=index.name))
        elif fold(index.name) in taken:
            problems.append(msg("index_exists", index=index.name))
        taken.add(fold(index.name))
        if not index.columns:
            problems.append(msg("index_no_columns", index=index.name))
        for name, _ in index.columns:
            column = info.column(name)
            if column is None:
                problems.append(msg("index_unknown_column", index=index.name, column=name))
            elif is_long_type(info, new_types.get(name) or column_type(info, column)):
                problems.append(msg("index_text_needs_length", index=index.name, column=name))
        if len(problems) == found:
            good.append(index)
            warnings += _overlap(info, index)
    return good, problems, warnings


def _overlap(info: TableInfo, index: NewIndex) -> list[Msg]:
    wanted = [name for name, _ in index.columns]
    out = []
    for existing in info.indexes:
        if not existing.plain:
            continue
        if existing.columns[: len(wanted)] == wanted:
            out.append(msg("similar_index", index=index.name, existing=existing.name))
        elif (
            not existing.is_unique
            and not existing.is_primary
            and wanted[: len(existing.columns)] == existing.columns
        ):
            out.append(msg("replaces_index", index=index.name, existing=existing.name))
    return out


# --- MySQL ----------------------------------------------------------------------------------------


def _mysql_level(info: TableInfo, plan: ColumnPlan) -> int:
    level = INSTANT
    if plan.new_type is not None:
        level = INPLACE if _grows_in_place(plan) else COPY
    if plan.nullable is not None:
        # sem STRICT o servidor não troca os NULLs sem copiar a tabela
        level = max(level, REBUILD if info.strict or plan.nullable else COPY)
    return level


def _grows_in_place(plan: ColumnPlan) -> bool:
    old, new = plan.old_type, plan.new_type
    if (
        old is None
        or new is None
        or old.base != new.base
        or old.base not in ("varchar", "varbinary")
    ):
        return False
    if old.length is None or new.length is None or new.length < old.length:
        return False
    width = plan.column.char_bytes
    return (old.length * width <= ONE_BYTE_LENGTH) == (new.length * width <= ONE_BYTE_LENGTH)


def _default_clause(value: str) -> str:
    """Literal e `(expr)` vão como são; o resto é expressão e precisa de parênteses."""
    if is_literal(value) or is_parenthesized(value) or is_current_timestamp(value):
        return value
    return f"({value})"


def _modify(plan: ColumnPlan) -> str:
    """`MODIFY COLUMN` com o tipo novo e tudo o que a coluna já tinha."""
    definition: ColumnDefinition = plan.column.definition
    new = plan.new_type
    final = plan.final_type
    parts = [f"MODIFY COLUMN {quote_ident('mysql', plan.column.name)}"]
    parts.append(plan.new_type_sql or definition.type)
    stringy = new is None or family_of(new) == "string"
    spatial = [e for e in definition.extra if " SRID " in e]
    if new is None:
        parts += spatial
    if stringy and definition.charset:
        parts.append(f"CHARACTER SET {definition.charset}")
    if stringy and definition.collation:
        parts.append(f"COLLATE {definition.collation}")
    parts.append("NULL" if plan.final_nullable else "NOT NULL")
    default = definition.default
    if plan.default_changed:
        default = None if plan.default is None else _default_clause(plan.default)
        if default is None and plan.final_nullable:
            default = "NULL"
    if default is not None and default.upper() == "NULL" and not plan.final_nullable:
        default = None
    on_update = definition.on_update
    if new is not None and final is not None and final.base in ("datetime", "timestamp"):
        # CURRENT_TIMESTAMP precisa das mesmas casas de fração que a coluna
        now = "CURRENT_TIMESTAMP" + (f"({fsp('mysql', final)})" if fsp("mysql", final) else "")
        default = now if default and is_current_timestamp(default) else default
        on_update = now if on_update else None
    if default is not None:
        parts.append(f"DEFAULT {default}")
    parts += [e for e in definition.extra if " SRID " not in e]
    if definition.auto_increment:
        parts.append("AUTO_INCREMENT")
    if on_update:
        parts.append(f"ON UPDATE {on_update}")
    if definition.comment:
        parts.append(definition.comment)
    return " ".join(parts)


def _mysql_action(plan: ColumnPlan) -> str:
    """Só o padrão muda: `ALTER COLUMN`; `CURRENT_TIMESTAMP` só existe no `MODIFY`."""
    if plan.new_type is not None or plan.nullable is not None:
        return _modify(plan)
    name = f"ALTER COLUMN {quote_ident('mysql', plan.column.name)}"
    if plan.default is None:
        return f"{name} SET DEFAULT NULL" if plan.column.nullable else f"{name} DROP DEFAULT"
    if is_current_timestamp(plan.default):
        return _modify(plan)
    return f"{name} SET DEFAULT {_default_clause(plan.default)}"


def _mysql_alter(info: TableInfo, plans: list[ColumnPlan]) -> Statement:
    level = max(_mysql_level(info, p) for p in plans)
    if level == REBUILD and info.fulltext:
        level = COPY
    size = info.bytes or 0
    lock: Lock = "none"
    rewrite: Rewrite = "none"
    notes: list[Msg] = []
    if level == COPY:
        tail = "ALGORITHM=COPY, LOCK=SHARED"
        lock, rewrite = "writes", "copy"
        notes.append(msg("copies_table", bytes=size))
        if info.indexes:
            notes.append(msg("rebuilds_indexes"))
    elif level == INSTANT:
        tail = "ALGORITHM=INSTANT"
        notes.append(msg("metadata_only"))
    else:
        # com índice espacial o servidor não altera sem travar as gravações
        tail = f"ALGORITHM=INPLACE, LOCK={'SHARED' if info.spatial else 'NONE'}"
        lock = "writes" if info.spatial else "none"
        if level == REBUILD:
            rewrite = "rebuild"
            notes.append(msg("rebuilds_table", bytes=size))
        else:
            notes.append(msg("metadata_only"))
    actions = [_mysql_action(p) for p in plans]
    return {
        "sql": f"ALTER TABLE {_full_name(info)}\n  " + ",\n  ".join([*actions, tail]),
        "kind": "alter",
        "lock": lock,
        "rewrite": rewrite,
        "subject": ", ".join(p.column.name for p in plans),
        "notes": notes,
    }


# --- PostgreSQL -----------------------------------------------------------------------------------


def _pg_keeps_data(plan: ColumnPlan) -> bool:  # noqa: PLR0911 - um por par de tipos
    """Trocas que o PostgreSQL faz só no catálogo, sem reescrever a tabela."""
    old, new = plan.old_type, plan.new_type
    if old is None or new is None or old.array or new.array:
        return False
    varchar = "character varying"
    if old.base == varchar and new.base == "text":
        return True
    if new.base == varchar and old.base in (varchar, "text"):
        return new.length is None or (
            old.base == varchar and old.length is not None and new.length >= old.length
        )
    if old.base == new.base == "numeric":
        if not new.args:
            return True
        return (
            bool(old.args) and new.args[1] == old.args[1] and int(new.args[0]) >= int(old.args[0])
        )
    if old.base == new.base == "bit varying":
        return new.length is None or (old.length is not None and new.length >= old.length)
    same_time = old.base == new.base and family_of(new) in ("datetime", "time")
    return same_time and fsp("postgresql", new) >= fsp("postgresql", old)


def _pg_uses_cast(info: TableInfo, plan: ColumnPlan) -> bool:
    """USING só sem conversão automática; nunca para texto (o cast explícito corta calado)."""
    target = info.targets[plan.column.name]
    return target.category != "S" and not target.assignment


def _pg_uncast(default: str) -> str | None:
    """`'5'::text` → `'5'`; número e booleano seguem; expressão: None (o usuário decide)."""
    if is_literal(default):
        return default
    value, separator, _ = default.partition("'::")
    if separator and is_literal(value + "'"):
        return value + "'"
    return None


def _pg_actions(info: TableInfo, plan: ColumnPlan) -> tuple[list[str], bool, bool]:
    """As ações da coluna no ALTER, se usa USING e se o padrão atual não passa para o tipo novo."""
    name = quote_ident("postgresql", plan.column.name)
    head = f"ALTER COLUMN {name}"
    actions: list[str] = []
    cast, lost_default = False, False
    default_changed, default = plan.default_changed, plan.default
    if plan.new_type_sql is not None:
        cast = _pg_uses_cast(info, plan)
        if cast and plan.column.default is not None and not default_changed:
            default_changed, default = True, _pg_uncast(plan.column.default)
            lost_default = default is None
        if cast and plan.column.default is not None:
            actions.append(f"{head} DROP DEFAULT")
        clause = f"{head} TYPE {plan.new_type_sql}"
        if plan.column.collation and info.targets[plan.column.name].category == "S":
            clause += f" COLLATE {plan.column.collation}"
        if cast:
            clause += f" USING {name}::{plan.new_type_sql}"
        actions.append(clause)
    if default_changed:
        if default is not None:
            actions.append(f"{head} SET DEFAULT {default}")
        elif not (cast and plan.column.default is not None):
            actions.append(f"{head} DROP DEFAULT")
    if plan.nullable is not None:
        actions.append(f"{head} {'DROP' if plan.nullable else 'SET'} NOT NULL")
    return actions, cast, lost_default


def related_tables(plans: list[ColumnPlan]) -> list[str]:
    """PostgreSQL: trocar o tipo refaz a chave estrangeira e trava também a tabela do outro lado."""
    return sorted({t for p in plans if p.new_type is not None for t in p.column.fk_tables})


def _pg_alter(info: TableInfo, plans: list[ColumnPlan]) -> tuple[Statement | None, list[Msg]]:
    actions: list[str] = []
    notes: list[Msg] = []
    problems: list[Msg] = []
    casts: list[str] = []
    done: list[ColumnPlan] = []
    for plan in plans:
        mine, cast, lost_default = _pg_actions(info, plan)
        if lost_default:
            problems.append(msg("invalid_default", column=plan.column.name))
            continue
        actions += mine
        done.append(plan)
        if cast:
            casts.append(plan.column.name)
    if not actions:
        return None, problems
    typed = [p for p in done if p.new_type is not None]
    rewrites = any(not _pg_keeps_data(p) for p in typed)
    scans = any(p.nullable is False for p in done) or any(p.column.in_check for p in typed)
    rewrite: Rewrite = "rebuild" if rewrites else "scan" if scans else "none"
    if rewrites:
        notes.append(msg("rewrites_table", bytes=info.bytes or 0))
        if info.indexes:
            notes.append(msg("rebuilds_indexes"))
    elif scans:
        notes.append(msg("scans_table"))
    else:
        notes.append(msg("metadata_only"))
    notes += [msg("uses_cast", column=c) for c in casts]
    related = related_tables(typed)
    if related:
        notes.append(msg("locks_related", tables=", ".join(related)))
    if typed:
        notes.append(msg("analyze_after"))
    statement: Statement = {
        "sql": f"ALTER TABLE {_full_name(info)}\n  " + ",\n  ".join(actions),
        "kind": "alter",
        # com chave estrangeira o comando prende as duas tabelas mesmo sem reescrever
        "lock": "none" if rewrite == "none" and not related else "all",
        "rewrite": rewrite,
        "subject": ", ".join(p.column.name for p in done),
        "notes": notes,
    }
    return statement, problems


# --- índices e montagem ---------------------------------------------------------------------------


def _full_name(info: TableInfo) -> str:
    return f"{quote_ident(info.engine, info.schema)}.{quote_ident(info.engine, info.table)}"


def _index_statement(info: TableInfo, index: NewIndex) -> Statement:
    columns = ", ".join(
        quote_ident(info.engine, name) + (" DESC" if desc else "") for name, desc in index.columns
    )
    unique = "UNIQUE " if index.unique else ""
    name = quote_ident(info.engine, index.name)
    lock: Lock = "none"
    if info.engine == "mysql":
        tail = f"ALGORITHM=INPLACE LOCK={'SHARED' if info.spatial else 'NONE'}"
        lock = "writes" if info.spatial else "none"
        sql = f"CREATE {unique}INDEX {name} ON {_full_name(info)} ({columns}) {tail}"
        note = "blocking_index" if info.spatial else "online_index"
    else:
        concurrently = "CONCURRENTLY " if index.concurrently else ""
        sql = f"CREATE {unique}INDEX {concurrently}{name} ON {_full_name(info)} ({columns})"
        note = "concurrent_index" if index.concurrently else "blocking_index"
        lock = "none" if index.concurrently else "writes"
    return {
        "sql": sql,
        "kind": "index",
        "lock": lock,
        "rewrite": "none",
        "subject": index.name,
        "notes": [msg(note)],
    }


def _session_statement(sql: str) -> Statement:
    return {
        "sql": sql,
        "kind": "session",
        "lock": "none",
        "rewrite": "none",
        "subject": "",
        "notes": [],
    }


def _ordered(info: TableInfo, work: list[Statement], wait: int) -> list[Statement]:
    """A espera curta antes de tudo; no PostgreSQL o CONCURRENTLY vai no fim, sem ela."""
    if not work:
        return []
    if info.engine == "mysql":
        return [_session_statement(f"SET SESSION lock_wait_timeout = {wait}"), *work]
    concurrent = [s for s in work if msg("concurrent_index") in s["notes"]]
    blocking = [s for s in work if s not in concurrent]
    out: list[Statement] = []
    if blocking:
        out += [_session_statement(f"SET lock_timeout = '{wait}s'"), *blocking]
    if concurrent:
        out += [_session_statement("SET lock_timeout = 0"), *concurrent]
    return out


def _risk_warnings(info: TableInfo, plans: list[ColumnPlan]) -> tuple[list[Msg], bool]:
    warnings: list[Msg] = []
    lossy = unsafe = False
    for plan in plans:
        for code in sorted(plan.risks):
            warnings.append(
                msg(
                    code,
                    column=plan.column.name,
                    **{"from": plan.column.type},
                    to=plan.new_type_sql or "",
                )
            )
        lossy = lossy or bool(plan.risks & {"lossy_round", "lossy_cut"})
        unsafe = unsafe or bool(plan.risks) or plan.nullable is False
    if info.engine == "mysql" and not info.strict and unsafe:
        warnings.append(msg("not_strict"))
        lossy = True
    return warnings, lossy


def build_plan(info: TableInfo, changes: Changes) -> DesignPlan:
    """Os comandos exatos, em ordem, com o risco de cada um. O que tem problema fica de fora."""
    if info.blocked is not None:
        return {
            "statements": [],
            "problems": [info.blocked],
            "warnings": [],
            "lossy": False,
            "needs_name": False,
        }
    columns, problems = resolve_columns(info, changes)
    indexes, index_problems, index_warnings = resolve_indexes(info, changes, columns)
    work: list[Statement] = []
    if columns and info.engine == "mysql":
        work.append(_mysql_alter(info, columns))
    elif columns:
        alter, more = _pg_alter(info, columns)
        problems += more
        if alter is not None:
            work.append(alter)
    work += [_index_statement(info, i) for i in indexes]
    warnings, lossy = _risk_warnings(info, columns)
    return {
        "statements": _ordered(info, work, changes.lock_wait_s),
        "problems": problems + index_problems,
        "warnings": warnings + index_warnings,
        "lossy": lossy,
        "needs_name": lossy or any(s["lock"] != "none" for s in work),
    }
