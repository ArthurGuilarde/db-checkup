"""Usuários e grupos: login, inativo, validade da senha e quem está em cada grupo.

PostgreSQL: usuário = papel com LOGIN; grupo = papel sem LOGIN. Inativar (NOLOGIN) deixaria o
usuário igual a um grupo, então a intervenção de inativar marca o papel com `INACTIVE_MARK` no
comentário (`COMMENT ON ROLE`). Papel NOLOGIN **com a marca e sem membros** é usuário inativo;
NOLOGIN com membros ou sem a marca é grupo.

MySQL: usuário = conta com `account_locked = 'N'`; inativo = `ACCOUNT LOCK`; grupo = role (conta
bloqueada que aparece em `mysql.role_edges` ou que o CREATE ROLE acabou de criar: senha vencida e
sem credencial, caso do grupo ainda sem membros). No 5.7 e anteriores não há grupos:
o resultado traz o aviso `groups_unavailable` e nenhum erro.

Só lê, em sessão somente leitura. Sem permissão no catálogo, devolve aviso em vez de erro.
"""

from __future__ import annotations

import datetime as dt
from typing import Any, Literal, TypedDict

from dbcheckup.dbaccess import DbAccessError, ErrorKind, Session
from dbcheckup.server.reader import NotReadOnlyError

#: marca que a intervenção de inativar põe no comentário do papel (PostgreSQL)
INACTIVE_MARK = "[dbcheckup:usuario-inativo]"

PasswordState = Literal["no_expiry", "valid", "expired"]
Kind = Literal["user", "group"]


_MYSQL_SYSTEM_ACCOUNTS = frozenset(
    {"mysql.infoschema", "mysql.session", "mysql.sys", "debian-sys-maint"}
)


class PasswordInfo(TypedDict):
    #: `no_expiry` (sem validade), `valid` (tem data e ainda não chegou) ou `expired`
    state: PasswordState
    #: data de expiração (ISO 8601 UTC); None quando não há validade
    expires_at: str | None


class AccessRole(TypedDict):
    name: str
    #: MySQL: o host da conta; PostgreSQL: vazio
    host: str
    kind: Kind
    #: pode entrar (usuário ativo)
    can_login: bool
    #: usuário inativo (PostgreSQL NOLOGIN marcado; MySQL ACCOUNT LOCK)
    inactive: bool
    #: superusuário (PostgreSQL) ou com SUPER (MySQL)
    superuser: bool
    #: papel de sistema (PostgreSQL `pg_*`), que não se administra
    system: bool
    #: a conta com que o app está conectado: não pode ser removida por aqui
    own: bool
    password: PasswordInfo
    #: grupos de que participa (MySQL: `nome@host`, ou só `nome` quando o host é `%`)
    groups: list[str]
    #: para um grupo, os membros (usuários e outros grupos); vazio para usuário
    members: list[str]


class AccessWarning:
    PERMISSION_DENIED = "permission_denied"  # sem permissão para ler o catálogo de contas
    GROUPS_UNAVAILABLE = "groups_unavailable"  # MySQL 5.7 e anteriores (ou MariaDB): sem roles
    GROUPS_UNREADABLE = "groups_unreadable"  # sem permissão para ler `mysql.role_edges`


WARNING_MESSAGES = {
    AccessWarning.PERMISSION_DENIED: (
        "O usuário da conexão não tem permissão para ler a lista de usuários e grupos."
    ),
    AccessWarning.GROUPS_UNAVAILABLE: (
        "Esta versão do servidor não tem grupos (roles): só os usuários são listados."
    ),
    AccessWarning.GROUPS_UNREADABLE: (
        "Sem permissão para ler os grupos (mysql.role_edges): só os usuários são listados."
    ),
}


class AccessNotice(TypedDict):
    code: str
    message: str


class AccessRolesResult(TypedDict):
    engine: str
    #: conseguiu ler o catálogo de contas
    readable: bool
    #: o servidor tem grupos e o app pôde lê-los
    groups_available: bool
    users: list[AccessRole]
    groups: list[AccessRole]
    warnings: list[AccessNotice]


def _text(value: Any) -> str:
    if isinstance(value, bytes):
        return value.decode("utf-8", "replace")
    return "" if value is None else str(value)


def is_system_account(engine: str, name: str) -> bool:
    """Conta que o próprio servidor usa e que não se administra por aqui."""
    return name in _MYSQL_SYSTEM_ACCOUNTS if engine == "mysql" else name.startswith("pg_")


_OWN_ACCOUNT = {
    "postgresql": "SELECT session_user::text, current_user::text",
    "mysql": "SELECT CURRENT_USER()",
}


def own_accounts(session: Session, engine: str) -> set[tuple[str, str]]:
    """A conta desta sessão, como (usuário, host); no PostgreSQL, a do login e a em uso."""
    row = session.fetch_all(_OWN_ACCOUNT[engine])[0]
    if engine == "postgresql":
        return {(_text(name), "") for name in row}
    user, _, host = _text(row[0]).rpartition("@")
    return {(user, host)}


def _iso(moment: dt.datetime) -> str:
    if moment.tzinfo is None:
        moment = moment.replace(tzinfo=dt.UTC)
    return moment.astimezone(dt.UTC).isoformat(timespec="seconds")


def _notice(code: str) -> AccessNotice:
    return {"code": code, "message": WARNING_MESSAGES[code]}


def _split(roles: list[AccessRole]) -> tuple[list[AccessRole], list[AccessRole]]:
    key = lambda r: (r["name"].lower(), r["host"])  # noqa: E731
    users = sorted((r for r in roles if r["kind"] == "user"), key=key)
    groups = sorted((r for r in roles if r["kind"] == "group"), key=key)
    return users, groups


# --- PostgreSQL ----------------------------------------------------------------------------------

_PG_ROLES = """
SELECT r.rolname, r.rolcanlogin, r.rolsuper,
       CASE WHEN r.rolvaliduntil IS NULL OR r.rolvaliduntil = 'infinity' THEN NULL
            ELSE to_char(r.rolvaliduntil AT TIME ZONE 'UTC', 'YYYY-MM-DD"T"HH24:MI:SS"+00:00"')
       END,
       COALESCE(r.rolvaliduntil < now(), false),
       COALESCE(pg_catalog.shobj_description(r.oid, 'pg_authid'), ''),
       r.rolname IN (session_user, current_user)
FROM pg_catalog.pg_roles r
"""
_PG_MEMBERS = """
SELECT g.rolname, m.rolname
FROM pg_catalog.pg_auth_members am
JOIN pg_catalog.pg_roles g ON g.oid = am.roleid
JOIN pg_catalog.pg_roles m ON m.oid = am.member
"""


def _password(expires_at: str | None, expired: bool) -> PasswordInfo:
    if expires_at is None:
        return {"state": "no_expiry", "expires_at": None}
    return {"state": "expired" if expired else "valid", "expires_at": expires_at}


def _read_postgres(session: Session) -> AccessRolesResult:
    result: AccessRolesResult = {
        "engine": "postgresql",
        "readable": True,
        "groups_available": True,
        "users": [],
        "groups": [],
        "warnings": [],
    }
    try:
        rows = session.fetch_all(_PG_ROLES)
        edges = session.fetch_all(_PG_MEMBERS)
    except DbAccessError as exc:
        if exc.kind != ErrorKind.PERMISSION_DENIED:
            raise
        result["readable"] = False
        result["groups_available"] = False
        result["warnings"].append(_notice(AccessWarning.PERMISSION_DENIED))
        return result
    members: dict[str, list[str]] = {}
    groups_of: dict[str, list[str]] = {}
    for group, member in edges:
        members.setdefault(_text(group), []).append(_text(member))
        groups_of.setdefault(_text(member), []).append(_text(group))
    roles: list[AccessRole] = []
    for name, can_login, superuser, until, expired, comment, *extra in rows:
        role = _text(name)
        marked = INACTIVE_MARK in _text(comment)
        is_user = bool(can_login) or (marked and role not in members)
        roles.append(
            {
                "name": role,
                "host": "",
                "kind": "user" if is_user else "group",
                "can_login": bool(can_login),
                "inactive": is_user and not can_login,
                "superuser": bool(superuser),
                "system": is_system_account("postgresql", role),
                "own": bool(extra and extra[0]),
                "password": _password(None if until is None else _text(until), bool(expired)),
                "groups": sorted(groups_of.get(role, []), key=str.lower),
                "members": sorted(members.get(role, []), key=str.lower),
            }
        )
    result["users"], result["groups"] = _split(roles)
    return result


# --- MySQL ---------------------------------------------------------------------------------------

_MY_ACCOUNTS = """
SELECT `User`, `Host`, account_locked, password_expired, password_lifetime,
       password_last_changed, Super_priv, authentication_string,
       CONCAT(`User`, '@', `Host`) = CURRENT_USER()
FROM mysql.user
"""
_MY_EDGES = "SELECT FROM_USER, FROM_HOST, TO_USER, TO_HOST FROM mysql.role_edges"
_MY_DEFAULT_LIFETIME = "SELECT @@GLOBAL.default_password_lifetime"
_ANY_HOST = "%"


def _label(name: str, host: str) -> str:
    return name if host == _ANY_HOST else f"{name}@{host}"


def _mysql_password(
    expired_flag: bool, lifetime: Any, changed: Any, default_days: int, now: dt.datetime
) -> PasswordInfo:
    """Validade da conta: `password_lifetime` próprio (NULL = padrão do servidor) e a troca."""
    days = default_days if lifetime is None else int(lifetime)
    expires: dt.datetime | None = None
    if days > 0 and changed is not None:
        if isinstance(changed, str):
            changed = dt.datetime.fromisoformat(changed)
        if changed.tzinfo is None:
            changed = changed.replace(tzinfo=dt.UTC)
        expires = changed + dt.timedelta(days=days)
    expired = expired_flag or (expires is not None and expires <= now)
    if expires is None:
        return {"state": "expired" if expired else "no_expiry", "expires_at": None}
    return {"state": "expired" if expired else "valid", "expires_at": _iso(expires)}


def _read_mysql(session: Session, now: dt.datetime) -> AccessRolesResult:
    version = session.server_version
    has_roles = version.product == "mysql" and (version.major, version.minor) >= (8, 0)
    result: AccessRolesResult = {
        "engine": "mysql",
        "readable": True,
        "groups_available": has_roles,
        "users": [],
        "groups": [],
        "warnings": [],
    }
    try:
        accounts = session.fetch_all(_MY_ACCOUNTS)
    except DbAccessError as exc:
        if exc.kind not in (ErrorKind.PERMISSION_DENIED, ErrorKind.QUERY_FAILED):
            raise
        result["readable"] = False
        result["groups_available"] = False
        result["warnings"].append(_notice(AccessWarning.PERMISSION_DENIED))
        return result
    try:
        default_days = int(session.fetch_all(_MY_DEFAULT_LIFETIME)[0][0] or 0)
    except (DbAccessError, IndexError, TypeError, ValueError):
        default_days = 0
    edges: list[tuple[Any, ...]] = []
    if has_roles:
        try:
            edges = session.fetch_all(_MY_EDGES)
        except DbAccessError as exc:
            if exc.kind not in (ErrorKind.PERMISSION_DENIED, ErrorKind.QUERY_FAILED):
                raise
            result["groups_available"] = False
            result["warnings"].append(_notice(AccessWarning.GROUPS_UNREADABLE))
    else:
        result["warnings"].append(_notice(AccessWarning.GROUPS_UNAVAILABLE))
    role_keys = {(_text(r[0]), _text(r[1])) for r in edges}
    members: dict[tuple[str, str], list[str]] = {}
    groups_of: dict[tuple[str, str], list[str]] = {}
    for from_user, from_host, to_user, to_host in edges:
        group = (_text(from_user), _text(from_host))
        member = (_text(to_user), _text(to_host))
        members.setdefault(group, []).append(_label(*member))
        groups_of.setdefault(member, []).append(_label(*group))
    roles: list[AccessRole] = []
    for user, host, locked, expired, lifetime, changed, super_priv, *extra in accounts:
        key = (_text(user), _text(host))
        is_locked = _text(locked) == "Y"
        # role recém-criada e ainda sem membros: o CREATE ROLE deixa a conta bloqueada, com a senha
        # vencida e sem credencial; um usuário inativado (ACCOUNT LOCK) mantém a senha dele
        no_credential = not extra or not _text(extra[0])
        is_group = is_locked and (key in role_keys or (_text(expired) == "Y" and no_credential))
        roles.append(
            {
                "name": key[0],
                "host": key[1],
                "kind": "group" if is_group else "user",
                "can_login": not is_locked,
                "inactive": is_locked and not is_group,
                "superuser": _text(super_priv) == "Y",
                "system": is_system_account("mysql", key[0]),
                "own": len(extra) > 1 and bool(extra[1]),
                "password": _mysql_password(
                    _text(expired) == "Y", lifetime, changed, default_days, now
                ),
                "groups": sorted(groups_of.get(key, []), key=str.lower),
                "members": sorted(members.get(key, []), key=str.lower),
            }
        )
    result["users"], result["groups"] = _split(roles)
    return result


def read_access_roles(session: Session, now: dt.datetime | None = None) -> AccessRolesResult:
    """Usuários e grupos do servidor, cada um com login, inativo, validade da senha e grupos."""
    if not session.read_only:
        raise NotReadOnlyError("A leitura de usuários e grupos só roda em sessão somente leitura.")
    if session.server_version.engine == "mysql":
        return _read_mysql(session, now or dt.datetime.now(dt.UTC))
    return _read_postgres(session)
