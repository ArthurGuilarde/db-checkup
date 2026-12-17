"""Limites por usuário: o valor próprio da conta e o do servidor, lado a lado.

PostgreSQL: `pg_db_role_setting` (parâmetros do papel, em todos os bancos) e
`pg_roles.rolconnlimit`. MySQL: `mysql.user` (`max_user_connections`, `max_connections`
por hora e `max_questions`, que o MySQL guarda com esses nomes). Só leitura.
"""

from __future__ import annotations

from typing import Any, TypedDict

from dbcheckup.dbaccess import DbAccessError, ErrorKind, Session
from dbcheckup.server.reader import NotReadOnlyError, unit_of

PG_PARAMS = ("idle_session_timeout", "idle_in_transaction_session_timeout", "statement_timeout")
MYSQL_COLUMNS = {
    "max_user_connections": "max_user_connections",
    "max_connections_per_hour": "max_connections",
    "max_queries_per_hour": "max_questions",
}


class UserLimit(TypedDict):
    name: str
    unit: str
    #: o valor próprio do usuário; None = usa o do servidor
    user_value: str | None
    #: o valor que vale para quem não tem o seu (None = não se aplica)
    server_value: str | None


class UserLimitsInfo(TypedDict):
    engine: str
    user: str
    host: str
    #: o usuário da conexão pôde ler os valores por usuário (MySQL: mysql.user)
    readable: bool
    #: a conta existe no servidor
    found: bool
    limits: list[UserLimit]


def _text(value: Any) -> str:
    return "" if value is None else str(value)


def _unit(name: str) -> str:
    return "count" if name in ("connection_limit", *MYSQL_COLUMNS) else unit_of(name)


def _read_postgres(session: Session, user: str) -> UserLimitsInfo:
    role = session.fetch_all(
        "SELECT rolconnlimit FROM pg_catalog.pg_roles WHERE rolname = %s", (user,)
    )
    own: dict[str, str] = {}
    for (config,) in session.fetch_all(
        "SELECT cfg FROM pg_catalog.pg_db_role_setting s "
        "JOIN pg_catalog.pg_roles r ON r.oid = s.setrole "
        "CROSS JOIN LATERAL unnest(s.setconfig) AS cfg "
        "WHERE r.rolname = %s AND s.setdatabase = 0",
        (user,),
    ):
        name, _, value = _text(config).partition("=")
        own[name] = value
    server = {
        _text(r[0]): _text(r[1])
        for r in session.fetch_all(
            "SELECT name, setting FROM pg_catalog.pg_settings WHERE name = ANY(%s)",
            ([*PG_PARAMS, "max_connections"],),
        )
    }
    limits: list[UserLimit] = []
    for name in PG_PARAMS:
        if name not in server:  # parâmetro que esta versão não tem
            continue
        limits.append(
            {
                "name": name,
                "unit": _unit(name),
                "user_value": own.get(name),
                "server_value": server[name],
            }
        )
    conn_limit = role[0][0] if role else -1
    limits.append(
        {
            "name": "connection_limit",
            "unit": "count",
            "user_value": None if conn_limit in (None, -1) else str(conn_limit),
            "server_value": server.get("max_connections"),
        }
    )
    return {
        "engine": "postgresql",
        "user": user,
        "host": "",
        "readable": True,
        "found": bool(role),
        "limits": limits,
    }


def _read_mysql(session: Session, user: str, host: str) -> UserLimitsInfo:
    base: UserLimitsInfo = {
        "engine": "mysql",
        "user": user,
        "host": host,
        "readable": True,
        "found": False,
        "limits": [],
    }
    try:
        rows = session.fetch_all(
            "SELECT max_user_connections, max_connections, max_questions FROM mysql.user "
            "WHERE `User` = %s AND `Host` = %s",
            (user, host),
        )
        server = session.fetch_all("SELECT @@GLOBAL.max_user_connections")
    except DbAccessError as exc:
        if exc.kind != ErrorKind.PERMISSION_DENIED:
            raise
        return {**base, "readable": False}
    if not rows:
        return base
    values = dict(zip(MYSQL_COLUMNS, rows[0], strict=True))
    base["found"] = True
    for name in MYSQL_COLUMNS:
        own = int(values[name] or 0)
        base["limits"].append(
            {
                "name": name,
                "unit": "count",
                "user_value": str(own) if own else None,
                "server_value": _text(server[0][0]) if name == "max_user_connections" else None,
            }
        )
    return base


def read_user_limits(session: Session, user: str, host: str = "") -> UserLimitsInfo:
    """Os limites próprios do usuário (e, no MySQL, da conta `user@host`) e os do servidor."""
    if not session.read_only:
        raise NotReadOnlyError(
            "A leitura dos limites do usuário só roda em sessão somente leitura."
        )
    if session.server_version.engine == "mysql":
        return _read_mysql(session, user, host)
    return _read_postgres(session, user)
