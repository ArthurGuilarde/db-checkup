"""Leitura dos privilégios do usuário conectado. Só leitura, nada é gravado.

- PostgreSQL: `rolsuper` e `rolcreaterole` do usuário, `pg_has_role(..., 'USAGE')` nos papéis que
  o app usa e se a extensão `pg_stat_statements` está instalada. Superusuário implica todos os
  papéis verdadeiros (sem consultar).
- MySQL/MariaDB: `SHOW GRANTS` (com os papéis ativos) e leituras de teste com `LIMIT 0` em
  performance_schema, sys, mysql.user e mysql.general_log. O resultado da leitura de teste manda
  nas verificações de tabela; o texto dos GRANTs vale para o que não dá para testar sem escrever.

Cada verificação é isolada: se falha por erro do banco vira `None` (desconhecida) e as outras
seguem. A sessão é de leitura do app (autocommit), então um erro não deixa transação abortada.
Só a perda da conexão (`connection_lost`) sobe, para a ponte desligar a conexão.

Verificação desconhecida (`None`) nunca bloqueia nem degrada um recurso: ele fica `ok` e o id
da verificação aparece em `unknown`, para a tela avisar "não deu para confirmar".
"""

from __future__ import annotations

import re
from collections.abc import Callable
from typing import Literal, TypedDict

from dbcheckup.dbaccess import DbAccessError, ErrorKind, ServerVersion, Session
from dbcheckup.privileges.catalog import (
    CATEGORIES,
    FEATURES,
    Groups,
    engine_rule,
)

PG_ROLES = (
    "pg_monitor",
    "pg_read_all_stats",
    "pg_read_all_settings",
    "pg_signal_backend",
    "pg_read_server_files",
    "pg_maintain",
)
PG_CHECKS = ("superuser", "createrole", *PG_ROLES, "pg_stat_statements")
MYSQL_CHECKS = (
    "process",
    "super",
    "connection_admin",
    "system_variables_admin",
    "create_user",
    "grant_option",
    "role_admin",
    "insert",
    "index",
    "performance_schema_select",
    "performance_schema_update",
    "sys_select",
    "mysql_user_select",
    "general_log_select",
)


class NotReadOnlyError(Exception):
    """A verificação de privilégios só roda em sessão somente leitura."""


class FeatureStatus(TypedDict):
    status: Literal["ok", "partial", "blocked"]
    # o que falta: um item por grupo; alternativas ("A ou B") vêm unidas por "|"
    missing: list[str]
    # grupos que não deu para verificar (não bloqueiam); mesmo formato de `missing`
    unknown: list[str]


class CategoryStatus(TypedDict):
    # True: todas as verificações dela e das anteriores valem; False: alguma falta;
    # None: nenhuma falta, mas alguma não deu para verificar
    met: bool | None
    missing: list[str]


class PrivilegeReport(TypedDict):
    engine: str
    checks: dict[str, bool | None]
    features: dict[str, FeatureStatus]
    # maior categoria atendida em sequência (leitura, monitoramento, ...); None se nada foi lido
    level: str | None
    categories: dict[str, CategoryStatus]
    # códigos de avisos (ex.: `pg_maintain_unavailable` no PostgreSQL anterior ao 17)
    notes: list[str]


def _isolated(
    checks: dict[str, bool | None], ids: tuple[str, ...], read: Callable[[], dict[str, bool | None]]
) -> None:
    """Roda uma leitura que alimenta `ids`; se falha, todos ficam desconhecidos."""
    try:
        checks.update(read())
    except DbAccessError as exc:
        if exc.kind == ErrorKind.CONNECTION_LOST:
            raise
        for item in ids:
            checks.setdefault(item, None)


# --- PostgreSQL ---------------------------------------------------------------------------------


def _pg_checks(
    session: Session, version: ServerVersion
) -> tuple[dict[str, bool | None], list[str]]:
    checks: dict[str, bool | None] = dict.fromkeys(PG_CHECKS)
    notes: list[str] = []

    def own_role() -> dict[str, bool | None]:
        rows = session.fetch_all(
            "SELECT rolsuper, rolcreaterole FROM pg_catalog.pg_roles WHERE rolname = current_user"
        )
        if not rows:
            return {}
        return {"superuser": bool(rows[0][0]), "createrole": bool(rows[0][1])}

    _isolated(checks, ("superuser", "createrole"), own_role)
    superuser = checks["superuser"] is True
    for role in PG_ROLES:
        if superuser:
            checks[role] = True
            continue

        def has_role(role: str = role) -> dict[str, bool | None]:
            rows = session.fetch_all(
                "SELECT CASE WHEN EXISTS (SELECT 1 FROM pg_catalog.pg_roles WHERE rolname = %s) "
                "THEN pg_catalog.pg_has_role(current_user, %s, 'USAGE') ELSE false END",
                (role, role),
            )
            return {role: bool(rows[0][0])} if rows else {}

        _isolated(checks, (role,), has_role)
    if checks["pg_maintain"] is False and version.major < 17:  # noqa: PLR2004
        notes.append("pg_maintain_unavailable")

    def extension() -> dict[str, bool | None]:
        rows = session.fetch_all(
            "SELECT EXISTS (SELECT 1 FROM pg_catalog.pg_extension "
            "WHERE extname = 'pg_stat_statements')"
        )
        return {"pg_stat_statements": bool(rows[0][0])} if rows else {}

    _isolated(checks, ("pg_stat_statements",), extension)
    return checks, notes


# --- MySQL / MariaDB ----------------------------------------------------------------------------

_GRANT = re.compile(
    r"^GRANT\s+(?P<privs>.+?)\s+ON\s+(?P<obj>.+?)\s+TO\s", re.IGNORECASE | re.DOTALL
)
_PART = r"(\*|`(?:[^`]|``)*`|[\w$]+)"
_OBJECT = re.compile(rf"^{_PART}\.{_PART}$")
_ADMIN_OPTION = re.compile(r"WITH\s+ADMIN\s+OPTION\s*$", re.IGNORECASE)
_PRIV_SPLIT = re.compile(r",\s*(?![^()]*\))")
_ROLE_NAME = re.compile(r"`(?:[^`]|``)*`@`(?:[^`]|``)*`")
_SYSTEM_SCHEMAS = ("performance_schema", "sys", "mysql", "information_schema")


class _Scope:
    """Privilégios de um escopo (global ou de um schema), já normalizados (`create_user`)."""

    def __init__(self) -> None:
        self.names: set[str] = set()
        self.all = False
        self.grant_option = False

    def has(self, name: str) -> bool:
        return self.all or name in self.names


def _unquote(part: str) -> str:
    if part.startswith("`"):
        part = part[1:-1].replace("``", "`")
    return part.replace("\\_", "_").replace("\\%", "%")


def parse_grants(lines: list[str]) -> tuple[_Scope, dict[str, _Scope]]:
    """Separa o texto de `SHOW GRANTS` em privilégios globais e por schema (`db.*`, `db.tab`)."""
    glob = _Scope()
    schemas: dict[str, _Scope] = {}
    for line in lines:
        match = _GRANT.match(line.strip())
        if match is None:  # concessão de papel (`GRANT role TO user`) ou formato desconhecido
            continue
        obj = _OBJECT.match(match["obj"].strip())
        if obj is None:
            continue
        schema, table = _unquote(obj[1]), obj[2]
        scope = (
            glob if schema == "*" and table == "*" else schemas.setdefault(schema.lower(), _Scope())
        )
        if schema == "*" and table != "*":
            continue
        for raw in _PRIV_SPLIT.split(match["privs"]):
            name = re.sub(r"\(.*\)$", "", raw.strip()).strip().upper()
            if name in ("ALL PRIVILEGES", "ALL"):
                scope.all = True
            elif name and name != "USAGE":
                scope.names.add(name.replace(" ", "_").lower())
        if scope is glob and re.search(r"WITH\s+GRANT\s+OPTION\s*$", line.strip(), re.IGNORECASE):
            scope.grant_option = True
    return glob, schemas


def _read_grants(session: Session, version: ServerVersion) -> list[str]:
    plain = [str(r[0]) for r in session.fetch_all("SHOW GRANTS")]
    if version.product == "mariadb":
        return plain
    try:
        role_rows = session.fetch_all("SELECT CURRENT_ROLE()")
        text = str(role_rows[0][0]) if role_rows and role_rows[0][0] is not None else "NONE"
        roles = _ROLE_NAME.findall(text) if text.upper() != "NONE" else []
        if not roles:
            return plain
        return [
            str(r[0])
            for r in session.fetch_all(f"SHOW GRANTS FOR CURRENT_USER() USING {', '.join(roles)}")
        ]
    except DbAccessError as exc:
        if exc.kind == ErrorKind.CONNECTION_LOST:
            raise
        return plain


def _test_read(session: Session, table: str, granted: bool | None) -> bool | None:
    """Leitura de teste. Sucesso: verdadeiro. Negada: falsa. Outro erro (tabela inexistente...):
    desconhecida, salvo quando o GRANT diz que não tem (falsa)."""
    try:
        session.fetch_all(f"SELECT 1 FROM {table} LIMIT 0")
    except DbAccessError as exc:
        if exc.kind == ErrorKind.CONNECTION_LOST:
            raise
        if exc.kind == ErrorKind.PERMISSION_DENIED or granted is False:
            return False
        return None
    return True


def _mysql_checks(session: Session, version: ServerVersion) -> dict[str, bool | None]:
    checks: dict[str, bool | None] = dict.fromkeys(MYSQL_CHECKS)
    glob: _Scope | None = None
    schemas: dict[str, _Scope] = {}
    try:
        lines = _read_grants(session, version)
        glob, schemas = parse_grants(lines)
        # roles só existem no MySQL 8.0+: fora dele fica desconhecida e não bloqueia nada
        if version.product == "mysql" and version.major >= 8:  # noqa: PLR2004
            # WITH ADMIN OPTION numa role deixa dar aquela role, mesmo sem ROLE_ADMIN
            checks["role_admin"] = (
                glob.has("role_admin")
                or glob.has("super")
                or any(_ADMIN_OPTION.search(line) for line in lines)
            )
    except DbAccessError as exc:
        if exc.kind == ErrorKind.CONNECTION_LOST:
            raise
    if glob is not None:
        g = glob
        checks["process"] = g.has("process")
        checks["super"] = g.has("super")
        checks["connection_admin"] = g.has("connection_admin") or g.has("super")
        checks["system_variables_admin"] = g.has("system_variables_admin") or g.has("super")
        checks["create_user"] = g.has("create_user")
        checks["grant_option"] = g.grant_option
        user_schemas = [s for n, s in schemas.items() if n not in _SYSTEM_SCHEMAS]
        for name in ("insert", "index"):
            checks[name] = g.has(name) or any(s.has(name) for s in user_schemas)
        perf = schemas.get("performance_schema", _Scope())
        checks["performance_schema_update"] = g.has("update") or perf.has("update")

    def granted(schema: str) -> bool | None:
        if glob is None:
            return None
        return glob.has("select") or schemas.get(schema, _Scope()).has("select")

    reads = {
        "performance_schema_select": ("performance_schema.threads", "performance_schema"),
        "sys_select": ("sys.version", "sys"),
        "mysql_user_select": ("mysql.user", "mysql"),
        "general_log_select": ("mysql.general_log", "mysql"),
    }
    for check, (table, schema) in reads.items():
        checks[check] = _test_read(session, table, granted(schema))
    return checks


# --- Avaliação ----------------------------------------------------------------------------------


def _label(group: list[str]) -> str:
    return "|".join(group)


def _group_state(
    group: list[str], checks: dict[str, bool | None]
) -> Literal["ok", "failed", "unknown"]:
    values = [checks.get(item) for item in group]
    if any(v is True for v in values):
        return "ok"
    if values and all(v is False for v in values):
        return "failed"
    return "unknown"


def _split(groups: Groups, checks: dict[str, bool | None]) -> tuple[list[str], list[str]]:
    failed = [_label(g) for g in groups if _group_state(g, checks) == "failed"]
    unknown = [_label(g) for g in groups if _group_state(g, checks) == "unknown"]
    return failed, unknown


def evaluate_features(engine: str, checks: dict[str, bool | None]) -> dict[str, FeatureStatus]:
    result: dict[str, FeatureStatus] = {}
    for feature in FEATURES:
        rule = engine_rule(feature, engine)
        if rule is None:
            continue
        hard_failed, hard_unknown = _split(rule["requires"], checks)
        soft_failed, soft_unknown = _split(rule.get("partial_without", []), checks)
        if hard_failed:
            status: Literal["ok", "partial", "blocked"] = "blocked"
            missing = hard_failed
        elif soft_failed:
            status, missing = "partial", soft_failed
        else:
            status, missing = "ok", []
        result[feature["id"]] = {
            "status": status,
            "missing": missing,
            "unknown": hard_unknown + soft_unknown,
        }
    return result


def evaluate_categories(
    engine: str, checks: dict[str, bool | None]
) -> tuple[dict[str, CategoryStatus], str | None]:
    """Categoria atendida = todas as verificações recomendadas dela e das anteriores verdadeiras.
    O nível é a maior categoria atendida em sequência; uma categoria `None` (só falta confirmar)
    ainda não conta como atendida."""
    key = "postgresql" if engine == "postgresql" else "mysql"
    categories: dict[str, CategoryStatus] = {}
    missing: list[str] = []
    unknown = False
    level: str | None = None
    broken = False
    for cat in CATEGORIES:
        part = cat["postgresql"] if key == "postgresql" else cat["mysql"]
        failed, unsure = _split(part["checks"], checks)
        missing = [*missing, *failed]
        unknown = unknown or bool(unsure)
        met: bool | None = False if missing else (None if unknown else True)
        categories[cat["id"]] = {"met": met, "missing": list(missing)}
        if met is not True:
            broken = True
        if not broken:
            level = cat["id"]
    if all(v is None for v in checks.values()):
        level = None
    return categories, level


def check_privileges(session: Session, engine: str, version: ServerVersion) -> PrivilegeReport:
    """O que o usuário da sessão pode fazer: verificações, estado de cada recurso e nível."""
    if not session.read_only:
        raise NotReadOnlyError
    key = "postgresql" if engine == "postgresql" else "mysql"
    notes: list[str] = []
    checks: dict[str, bool | None]
    if key == "postgresql":
        checks, notes = _pg_checks(session, version)
    else:
        checks = _mysql_checks(session, version)
    categories, level = evaluate_categories(key, checks)
    return {
        "engine": key,
        "checks": checks,
        "features": evaluate_features(key, checks),
        "level": level,
        "categories": categories,
        "notes": notes,
    }
