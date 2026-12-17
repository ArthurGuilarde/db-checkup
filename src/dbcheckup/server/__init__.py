"""Servidor: limites configurados, conexões e pico.

    from dbcheckup.server import read_server
    info = read_server(session, warn_percent=80)
    info["limits"], info["connections"], info["overrides"]

Só lê, em sessão somente leitura (ADR-008). Mudar um limite é intervenção
(`dbcheckup.interventions`).
"""

from __future__ import annotations

from dbcheckup.server.errorlog import (
    ErrorLogEntry,
    ErrorLogResult,
    abort_reason,
    parse_mysql_entry,
    read_error_log,
)
from dbcheckup.server.objects import ObjectsResult, extract_tables, read_objects
from dbcheckup.server.reader import (
    DEFAULT_WARN_PCT,
    EDITABLE_MYSQL,
    EDITABLE_PG,
    ConnectionUsage,
    LocalPeak,
    NotReadOnlyError,
    Override,
    ServerInfo,
    ServerLimit,
    SettingState,
    read_server,
    read_setting,
    unit_of,
)
from dbcheckup.server.userlimits import UserLimitsInfo, read_user_limits
from dbcheckup.server.users import (
    UserActivity,
    UserSnapshots,
    UsersResult,
    read_users,
)

__all__ = [
    "DEFAULT_WARN_PCT",
    "EDITABLE_MYSQL",
    "EDITABLE_PG",
    "ConnectionUsage",
    "ErrorLogEntry",
    "ErrorLogResult",
    "LocalPeak",
    "NotReadOnlyError",
    "ObjectsResult",
    "Override",
    "ServerInfo",
    "ServerLimit",
    "SettingState",
    "UserActivity",
    "UserLimitsInfo",
    "UserSnapshots",
    "UsersResult",
    "abort_reason",
    "extract_tables",
    "parse_mysql_entry",
    "read_error_log",
    "read_objects",
    "read_server",
    "read_setting",
    "read_user_limits",
    "read_users",
    "unit_of",
]
