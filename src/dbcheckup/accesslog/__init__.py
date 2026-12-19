"""Logs de acesso: o servidor registra quem se conecta? Se sim, quais os acessos recentes.

Como o inventário e os clientes, esta parte só lê e descreve: o achado "log de acesso
desligado" vem das regras da área `logs` (ADR-007). Tudo em sessão somente leitura (ADR-008);
ligar o log é uma intervenção, tratada à parte.

    from dbcheckup.accesslog import read_access_log
    log = read_access_log(session)
    log["enabled"], log["readable"], log["reason"], log["entries"]
"""

from __future__ import annotations

from dbcheckup.accesslog.reader import (
    MAX_ENTRIES,
    AccessEntry,
    AccessLog,
    NotReadOnlyError,
    log_connections_enabled,
    parse_mysql_connect,
    parse_postgres_csvlog,
    parse_postgres_jsonlog,
    parse_postgres_log,
    pg_log_time,
    read_access_log,
)

__all__ = [
    "MAX_ENTRIES",
    "AccessEntry",
    "AccessLog",
    "NotReadOnlyError",
    "log_connections_enabled",
    "parse_mysql_connect",
    "parse_postgres_csvlog",
    "parse_postgres_jsonlog",
    "parse_postgres_log",
    "pg_log_time",
    "read_access_log",
]
