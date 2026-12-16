"""Camada de acesso aos bancos analisados: o único lugar que importa os drivers.

    from dbcheckup.dbaccess import ConnectionParams, open_session, probe
    version = probe(ConnectionParams("postgresql", "localhost", 5432, "postgres", "senha"))
    version.display  # "PostgreSQL 17.12"

Erros ao conectar viram `DbAccessError` com um código estável (`ErrorKind`) e a mensagem
original do driver em `detail`.
"""

from __future__ import annotations

from dbcheckup.dbaccess.base import (
    CommandSession,
    ConnectionParams,
    DbAccessError,
    Engine,
    ErrorKind,
    QueryResult,
    ServerVersion,
    ServerVersionDict,
    Session,
    own_session_pids,
    parse_mysql_version,
    parse_postgres_version,
)

__all__ = [
    "CommandSession",
    "ConnectionParams",
    "DbAccessError",
    "Engine",
    "ErrorKind",
    "QueryResult",
    "ServerVersion",
    "ServerVersionDict",
    "Session",
    "open_session",
    "own_session_pids",
    "parse_mysql_version",
    "parse_postgres_version",
    "probe",
]


def open_session(params: ConnectionParams) -> Session:
    """Abre uma sessão no servidor (com tempo limite) e já lê a versão dele."""
    # importados aqui: o driver só carrega quando é usado
    if params.engine == "postgresql":
        from dbcheckup.dbaccess.postgres import PostgresSession  # noqa: PLC0415

        return PostgresSession(params)
    if params.engine == "mysql":
        from dbcheckup.dbaccess.mysql import MySqlSession  # noqa: PLC0415

        return MySqlSession(params)
    raise ValueError(f"banco não suportado: {params.engine}")


def probe(params: ConnectionParams) -> ServerVersion:
    """Testa a conexão: conecta, lê a versão e fecha."""
    session = open_session(params)
    try:
        return session.server_version
    finally:
        session.close()
