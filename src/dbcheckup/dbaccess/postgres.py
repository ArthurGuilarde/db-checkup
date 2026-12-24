"""PostgreSQL com psycopg 3 (pacote binário, sem libpq instalada)."""

from __future__ import annotations

from typing import Any

import psycopg
from psycopg import errors as pg_errors

from dbcheckup.dbaccess.base import (
    APPLICATION_NAME,
    ConnectionParams,
    DbAccessError,
    ErrorKind,
    QueryResult,
    ServerVersion,
    forget_own_session,
    parse_postgres_version,
    remember_own_session,
)

DEFAULT_DATABASE = "postgres"

_UNREACHABLE_HINTS = (
    "connection refused",
    "could not translate host name",
    # psycopg 3.3 resolve o nome antes da libpq; no Windows: "[Errno 11001] getaddrinfo failed"
    "failed to resolve host",
    "getaddrinfo failed",
    "name or service not known",
    "no route to host",
    "network is unreachable",
    "nodename nor servname",
    "could not connect to server",
    "no such host",
)


# falhas antes de falar com o servidor não têm sqlstate: vamos pela mensagem da libpq
_MESSAGE_HINTS: tuple[tuple[str, tuple[str, ...]], ...] = (
    (ErrorKind.AUTH_FAILED, ("password authentication failed", "no password supplied")),
    (ErrorKind.TIMEOUT, ("timeout", "timed out")),
    (ErrorKind.HOST_UNREACHABLE, _UNREACHABLE_HINTS),
)


def _classify(exc: psycopg.Error) -> DbAccessError:
    detail = str(exc).strip()
    lower = detail.lower()
    if isinstance(exc, pg_errors.InvalidPassword | pg_errors.InvalidAuthorizationSpecification):
        return DbAccessError(ErrorKind.AUTH_FAILED, detail)
    if isinstance(exc, pg_errors.InvalidCatalogName) or (
        "database" in lower and "does not exist" in lower
    ):
        return DbAccessError(ErrorKind.DATABASE_NOT_FOUND, detail)
    for kind, hints in _MESSAGE_HINTS:
        if any(hint in lower for hint in hints):
            return DbAccessError(kind, detail)
    return DbAccessError(ErrorKind.CONNECTION_FAILED, detail)


# o servidor encerrou a sessão (57P01 pg_terminate_backend, 57P02/57P03 desligando ou reiniciando)
_LOST = (pg_errors.AdminShutdown, pg_errors.CrashShutdown, pg_errors.CannotConnectNow)


def _classify_query(exc: psycopg.Error, broken: bool = False) -> DbAccessError:
    error = _query_error(exc, broken)
    error.code = exc.sqlstate or ""
    return error


def _query_error(exc: psycopg.Error, broken: bool) -> DbAccessError:  # noqa: PLR0911
    detail = str(exc).strip()
    if broken or isinstance(exc, _LOST):
        return DbAccessError(ErrorKind.CONNECTION_LOST, detail)
    if isinstance(exc, pg_errors.QueryCanceled):
        # pg_cancel_backend do botão Parar ou statement_timeout
        cancelled = "user request" in detail.lower()
        return DbAccessError(ErrorKind.CANCELLED if cancelled else ErrorKind.TIMEOUT, detail)
    if isinstance(exc, pg_errors.ReadOnlySqlTransaction):
        return DbAccessError(ErrorKind.READ_ONLY, detail)
    if isinstance(exc, pg_errors.InsufficientPrivilege):
        return DbAccessError(ErrorKind.PERMISSION_DENIED, detail)
    # 55000 (ex.: pg_stat_statements fora do shared_preload_libraries): falha da consulta
    if isinstance(exc, pg_errors.ObjectNotInPrerequisiteState):
        return DbAccessError(ErrorKind.QUERY_FAILED, detail)
    if isinstance(exc, psycopg.OperationalError):
        return _classify(exc)
    return DbAccessError(ErrorKind.QUERY_FAILED, detail)


class PostgresSession:
    def __init__(self, params: ConnectionParams) -> None:
        self._read_only = params.read_only
        options = (
            ""
            # 0 = o app não impõe limite e vale o do servidor (editor SQL)
            if params.inherit_timeouts or params.statement_timeout_ms <= 0
            else f"-c statement_timeout={int(params.statement_timeout_ms)}"
        )
        if params.read_only:
            # toda transação da sessão nasce somente leitura (ADR-008)
            options = f"{options} -c default_transaction_read_only=on".strip()
        try:
            self._conn = psycopg.connect(
                host=params.host,
                port=params.port,
                user=params.username,
                password=params.password,
                dbname=params.database or DEFAULT_DATABASE,
                connect_timeout=params.connect_timeout,
                application_name=APPLICATION_NAME,
                # tempo limite de toda consulta, para não pesar no servidor analisado
                options=options,
                autocommit=True,
            )
        except psycopg.Error as exc:
            raise _classify(exc) from None
        try:
            row = self._conn.execute(
                "SELECT current_setting('server_version_num'), version(), "
                "(SELECT setting FROM pg_settings WHERE name = 'idle_session_timeout')"
            ).fetchone()
        except psycopg.Error as exc:
            self.close()
            raise _classify(exc) from None
        assert row is not None
        self._version = parse_postgres_version(row[0], str(row[1]))
        # idle_session_timeout em ms (PG 14+; 0 = sem limite): o app pinga antes
        idle_ms = int(row[2]) if row[2] else 0
        self.idle_limit_s: int | None = max(1, idle_ms // 1000) if idle_ms > 0 else None
        remember_own_session(self, params.host, params.port, self.backend_pid)

    @property
    def server_version(self) -> ServerVersion:
        return self._version

    @property
    def read_only(self) -> bool:
        return self._read_only

    def fetch_all(self, sql: str, params: tuple[Any, ...] = ()) -> list[tuple[Any, ...]]:
        return self.query(sql, params).rows

    def set_statement_timeout(self, timeout_ms: int) -> None:
        """Tempo limite das próximas consultas desta sessão."""
        try:
            self._conn.execute(f"SET statement_timeout = {int(timeout_ms)}")
        except psycopg.Error as exc:
            raise _classify_query(exc, broken=self._conn.broken or self._conn.closed) from None

    def ping(self) -> None:
        """Um `SELECT 1` que mantém a sessão viva."""
        try:
            self._conn.execute("SELECT 1")
        except psycopg.Error as exc:
            raise _classify_query(exc, broken=True) from None

    def query(self, sql: str, params: tuple[Any, ...] = ()) -> QueryResult:
        try:
            cursor = self._conn.execute(sql, params or None)
            columns = [c.name.lower() for c in cursor.description or []]
            rows = list(cursor.fetchall()) if cursor.description else []
        except psycopg.Error as exc:
            raise _classify_query(exc, broken=self._conn.broken or self._conn.closed) from None
        return QueryResult(columns, rows)

    def encrypt_password(self, password: str, user: str = "") -> str | None:
        """Hash SCRAM-SHA-256 da senha, feito no cliente pelo libpq: o texto puro não
        chega ao servidor nem ao log dele. `None` quando o driver não consegue."""
        try:
            hashed = self._conn.pgconn.encrypt_password(
                password.encode(), user.encode(), b"scram-sha-256"
            )
        except Exception:  # libpq antigo ou sem suporte: cai no texto
            return None
        text = hashed.decode()
        return text if text.startswith("SCRAM-SHA-256$") else None

    def run(self, sql: str, limit: int) -> QueryResult:
        try:
            cursor = self._conn.execute(sql)
            columns = [c.name for c in cursor.description or []]
            rows = list(cursor.fetchmany(limit)) if cursor.description else []
            count = cursor.rowcount if cursor.rowcount >= 0 else None
        except psycopg.Error as exc:
            raise _classify_query(exc, broken=self._conn.broken or self._conn.closed) from None
        return QueryResult(columns, rows, count)

    @property
    def closed(self) -> bool:
        return bool(self._conn.closed or self._conn.broken)

    @property
    def backend_pid(self) -> int:
        """Id da sessão no servidor (`pg_backend_pid()`)."""
        return int(self._conn.info.backend_pid)

    def close(self) -> None:
        forget_own_session(self)
        self._conn.close()
