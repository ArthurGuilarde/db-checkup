"""Grupos: o que existe em volta de um grupo antes de excluí-lo e se o servidor tem grupos.

Grupo = papel sem login (PostgreSQL) ou *role* (MySQL 8.0+; no 5.7 e no MariaDB o app não oferece
as intervenções de grupo). Só leitura, em sessão somente leitura (ADR-008).

- `members`: quantos usuários estão no grupo (PostgreSQL `pg_auth_members`; MySQL `role_edges`).
- PostgreSQL: `owned_objects` (objetos que o papel possui, `pg_shdepend` tipo `o`) e `privileges`
  (permissões concedidas a ele, tipo `a`) só no banco da conexão e nos objetos compartilhados.
  `DROP OWNED` e `REASSIGN OWNED` não são feitos sozinhos: com um dos dois, `blocked = True`.
- MySQL: `privileges` = permissões concedidas à role (db, tabelas, colunas e rotinas); não bloqueia.
"""

from __future__ import annotations

from typing import Any, Literal, TypedDict

from dbcheckup.dbaccess import DbAccessError, ErrorKind, Session
from dbcheckup.server.reader import NotReadOnlyError

Reason = Literal["unsupported_version", "has_objects"]

_MYSQL_ROLE_HOST = "%"


class GroupCheck(TypedDict):
    engine: str
    #: o servidor tem grupos (PostgreSQL sempre; MySQL 8.0+)
    supported: bool
    #: versão detectada, para a mensagem ("MySQL 5.7.44")
    server: str
    #: o grupo consultado (None quando a intervenção não olha um grupo só)
    group: str | None
    exists: bool | None
    #: None = não deu para ler (sem permissão)
    members: int | None
    #: PostgreSQL: objetos que o papel possui (banco da conexão e compartilhados); MySQL: None
    owned_objects: int | None
    #: permissões concedidas ao grupo
    privileges: int | None
    #: a intervenção não pode rodar; `reason` diz por quê
    blocked: bool
    reason: Reason | None
    message: dict[str, str] | None


def _count(session: Session, sql: str, params: tuple[Any, ...]) -> int:
    rows = session.fetch_all(sql, params)
    return int(rows[0][0]) if rows and rows[0][0] is not None else 0


def _unsupported(session: Session) -> GroupCheck:
    server = session.server_version
    return {
        "engine": server.engine,
        "supported": False,
        "server": server.display,
        "group": None,
        "exists": None,
        "members": None,
        "owned_objects": None,
        "privileges": None,
        "blocked": True,
        "reason": "unsupported_version",
        "message": {
            "pt": f"{server.display} não tem grupos (roles): isso existe a partir do MySQL 8.0. "
            "No MySQL 5.7 e no MariaDB, dê as permissões direto a cada usuário.",
            "en": f"{server.display} has no groups (roles): they exist from MySQL 8.0. "
            "On MySQL 5.7 and MariaDB, grant permissions directly to each user.",
        },
    }


def supports_groups(session: Session) -> bool:
    server = session.server_version
    if server.engine == "postgresql":
        return True
    return server.product == "mysql" and server.major >= 8  # noqa: PLR2004


def read_group_check(session: Session, group: str | None = None) -> GroupCheck:
    """Se o servidor tem grupos e, com `group`, o que depende dele."""
    if not session.read_only:
        raise NotReadOnlyError("A leitura de grupos só roda em sessão somente leitura.")
    if not supports_groups(session):
        return _unsupported(session)
    server = session.server_version
    base: GroupCheck = {
        "engine": server.engine,
        "supported": True,
        "server": server.display,
        "group": group,
        "exists": None,
        "members": None,
        "owned_objects": None,
        "privileges": None,
        "blocked": False,
        "reason": None,
        "message": None,
    }
    if group is None:
        return base
    if server.engine == "postgresql":
        return _read_postgres(session, base, group)
    return _read_mysql(session, base, group)


def _read_postgres(session: Session, base: GroupCheck, group: str) -> GroupCheck:
    rows = session.fetch_all("SELECT oid FROM pg_catalog.pg_roles WHERE rolname = %s", (group,))
    if not rows:
        return {**base, "exists": False}
    oid = rows[0][0]
    members = _count(
        session, "SELECT count(*) FROM pg_catalog.pg_auth_members WHERE roleid = %s", (oid,)
    )
    shdepend = (
        "SELECT count(*) FROM pg_catalog.pg_shdepend "
        "WHERE refclassid = 'pg_catalog.pg_authid'::regclass AND refobjid = %s "
        "AND deptype = %s AND (dbid = 0 OR dbid = (SELECT oid FROM "
        "pg_catalog.pg_database WHERE datname = current_database()))"
    )
    owned = _count(session, shdepend, (oid, "o"))
    privileges = _count(session, shdepend, (oid, "a"))
    blocked = owned > 0 or privileges > 0
    result: GroupCheck = {
        **base,
        "exists": True,
        "members": members,
        "owned_objects": owned,
        "privileges": privileges,
        "blocked": blocked,
        "reason": "has_objects" if blocked else None,
    }
    if blocked:
        result["message"] = {
            "pt": f'O papel "{group}" possui {owned} objeto(s) e tem {privileges} permissão(ões) '
            "concedida(s) neste banco. O app não faz DROP OWNED nem REASSIGN OWNED sozinho: "
            "passe os objetos para outro dono e revogue as permissões antes de excluir.",
            "en": f'The role "{group}" owns {owned} object(s) and has {privileges} privilege(s) '
            "granted in this database. The app does not run DROP OWNED or REASSIGN OWNED by "
            "itself: move the objects to another owner and revoke the privileges before dropping.",
        }
    return result


def _read_mysql(session: Session, base: GroupCheck, group: str) -> GroupCheck:
    host = _MYSQL_ROLE_HOST
    try:
        exists = _count(
            session,
            "SELECT count(*) FROM mysql.user WHERE `User` = %s AND `Host` = %s",
            (group, host),
        )
        members = _count(
            session,
            "SELECT count(*) FROM mysql.role_edges WHERE `FROM_USER` = %s AND `FROM_HOST` = %s",
            (group, host),
        )
        privileges = sum(
            _count(
                session,
                f"SELECT count(*) FROM mysql.{table} WHERE `User` = %s AND `Host` = %s",
                (group, host),
            )
            for table in ("db", "tables_priv", "columns_priv", "procs_priv")
        )
    except DbAccessError as exc:
        if exc.kind != ErrorKind.PERMISSION_DENIED:
            raise
        return base
    return {**base, "exists": bool(exists), "members": members, "privileges": privileges}
