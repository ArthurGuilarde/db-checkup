"""MySQL com PyMySQL (puro Python)."""

from __future__ import annotations

import contextlib
from typing import Any

import pymysql
import pymysql.err
from pymysql.constants import CLIENT

from dbcheckup.dbaccess.base import (
    APPLICATION_NAME,
    ConnectionParams,
    DbAccessError,
    ErrorKind,
    QueryResult,
    ServerVersion,
    forget_own_session,
    parse_mysql_version,
    remember_own_session,
)

# códigos de erro do servidor e do cliente MySQL
ER_ACCESS_DENIED = 1045
ER_DBACCESS_DENIED = 1044
ER_BAD_DB = 1049
CR_CONN_HOST_ERROR = 2003
CR_UNKNOWN_HOST = 2005
CR_SERVER_GONE = 2006
CR_SERVER_LOST = 2013
ER_CLIENT_INTERACTION_TIMEOUT = 4031
ER_QUERY_TIMEOUT = 3024
ER_QUERY_INTERRUPTED = 1317
ER_CANT_EXECUTE_IN_READ_ONLY_TRANSACTION = 1792
ER_TABLEACCESS_DENIED = 1142
ER_COLUMNACCESS_DENIED = 1143
ER_SPECIFIC_ACCESS_DENIED = 1227


def _classify(exc: pymysql.err.MySQLError) -> DbAccessError:
    code = exc.args[0] if exc.args and isinstance(exc.args[0], int) else None
    detail = " ".join(str(a) for a in exc.args).strip() or type(exc).__name__
    lower = detail.lower()
    if code == ER_ACCESS_DENIED:
        return DbAccessError(ErrorKind.AUTH_FAILED, detail)
    # 1044: o MySQL responde "sem acesso ao banco" também quando o banco não existe
    if code in (ER_BAD_DB, ER_DBACCESS_DENIED):
        return DbAccessError(ErrorKind.DATABASE_NOT_FOUND, detail)
    if code == ER_QUERY_TIMEOUT or "timed out" in lower or "timeout" in lower:
        return DbAccessError(ErrorKind.TIMEOUT, detail)
    if code in (CR_CONN_HOST_ERROR, CR_UNKNOWN_HOST, CR_SERVER_LOST):
        return DbAccessError(ErrorKind.HOST_UNREACHABLE, detail)
    return DbAccessError(ErrorKind.CONNECTION_FAILED, detail)


def _classify_query(exc: pymysql.err.MySQLError, lost: bool = False) -> DbAccessError:
    error = _query_error(exc, lost)
    error.code = str(exc.args[0]) if exc.args and isinstance(exc.args[0], int) else ""
    return error


def _query_error(exc: pymysql.err.MySQLError, lost: bool) -> DbAccessError:
    code = exc.args[0] if exc.args and isinstance(exc.args[0], int) else None
    detail = " ".join(str(a) for a in exc.args).strip() or type(exc).__name__
    # KILL na sessão, servidor reiniciado ou sessão já fechada (InterfaceError 0); um tempo
    # limite do lado do cliente também fecha a sessão, mas continua sendo timeout
    if "timed out" not in detail.lower() and (
        lost or code in (CR_SERVER_GONE, CR_SERVER_LOST, ER_CLIENT_INTERACTION_TIMEOUT)
    ):
        return DbAccessError(ErrorKind.CONNECTION_LOST, detail)
    if code == ER_CANT_EXECUTE_IN_READ_ONLY_TRANSACTION:
        return DbAccessError(ErrorKind.READ_ONLY, detail)
    # KILL QUERY do botão Parar; o tempo limite do servidor é o 3024
    if code == ER_QUERY_INTERRUPTED:
        return DbAccessError(ErrorKind.CANCELLED, detail)
    if code in (
        ER_TABLEACCESS_DENIED,
        ER_COLUMNACCESS_DENIED,
        ER_SPECIFIC_ACCESS_DENIED,
        ER_DBACCESS_DENIED,
    ):
        return DbAccessError(ErrorKind.PERMISSION_DENIED, detail)
    if isinstance(exc, pymysql.err.OperationalError) and code in (
        CR_CONN_HOST_ERROR,
        CR_SERVER_LOST,
        ER_QUERY_TIMEOUT,
    ):
        return _classify(exc)
    return DbAccessError(ErrorKind.QUERY_FAILED, detail)


def _client_timeout(timeout_ms: int) -> int | None:
    """Quanto o cliente espera a resposta: um pouco além do limite do servidor; 0 = sem limite."""
    if timeout_ms <= 0:
        return None
    return max(1, timeout_ms // 1000) + 5


#: primeira versão do MySQL com roles
ROLES_MAJOR = 8


class MySqlSession:
    def __init__(self, params: ConnectionParams) -> None:
        self._read_only = params.read_only
        client_timeout = _client_timeout(params.statement_timeout_ms)
        self._client_timeout = client_timeout
        try:
            self._conn = pymysql.connect(
                host=params.host,
                port=params.port,
                user=params.username,
                password=params.password,
                database=params.database or None,
                connect_timeout=params.connect_timeout,
                read_timeout=client_timeout,
                write_timeout=client_timeout,
                program_name=APPLICATION_NAME,
                autocommit=True,
                charset="utf8mb4",
                # UPDATE devolve as linhas que casaram, não só as que mudaram
                client_flag=CLIENT.FOUND_ROWS,
            )
            raw, wait_timeout = self._fetch_row("SELECT VERSION(), @@SESSION.wait_timeout")
        except pymysql.err.MySQLError as exc:
            raise _classify(exc) from None
        except OSError as exc:
            raise DbAccessError(ErrorKind.HOST_UNREACHABLE, str(exc)) from None
        self._version = parse_mysql_version(str(raw))
        # o servidor encerra a sessão parada depois disso (o app pinga antes)
        self.idle_limit_s: int | None = int(wait_timeout) if wait_timeout else None
        if self._version.product == "mysql" and params.statement_timeout_ms > 0:
            # tempo limite das leituras no servidor (MySQL 5.7.8+; não existe no MariaDB);
            # 0 = o app não impõe limite e vale o do servidor (editor SQL)
            self._execute(f"SET SESSION MAX_EXECUTION_TIME = {int(params.statement_timeout_ms)}")
        self._activate_roles(params.database)
        if params.read_only:
            # toda transação da sessão (inclusive cada comando em autocommit) é só leitura
            self._execute("SET SESSION TRANSACTION READ ONLY")
        remember_own_session(self, params.host, params.port, self.backend_pid)

    def _activate_roles(self, database: str) -> None:
        """Liga as roles que a conta já recebeu.

        No MySQL 8.0+ uma role dada à conta não vale até ser ativada; sem isto, um administrador
        cujo poder vem de uma role (ex.: `rds_superuser_role` do Amazon RDS) aparece sem permissão.
        Não dá nada de novo: só ativa o que já foi concedido. Se o servidor recusar, segue sem.
        """
        if self._version.product != "mysql" or self._version.major < ROLES_MAJOR:
            return
        with contextlib.suppress(pymysql.err.MySQLError):
            self._execute("SET ROLE ALL")
            if database:
                # SET ROLE zera as permissões do banco já escolhido até o próximo USE: sem isto,
                # quem só tem permissão naquele banco levaria 1142 nas tabelas dele
                self._conn.select_db(database)

    def _fetch_row(self, sql: str) -> tuple[Any, ...]:
        with self._conn.cursor() as cursor:
            cursor.execute(sql)
            row = cursor.fetchone()
        return tuple(row) if row else ()

    def ping(self) -> None:
        """Um COM_PING: zera a contagem do `wait_timeout` sem rodar consulta."""
        try:
            self._conn.ping(reconnect=False)
        except pymysql.err.MySQLError as exc:
            raise _classify_query(exc, lost=True) from None
        except OSError as exc:
            raise DbAccessError(ErrorKind.CONNECTION_LOST, str(exc)) from None

    def set_statement_timeout(self, timeout_ms: int) -> None:
        """Tempo limite das próximas consultas desta sessão.

        O limite do servidor (`MAX_EXECUTION_TIME`) só vale para SELECT, que é o que as regras
        rodam; o do lado do cliente sobe junto para a conexão não cair antes do servidor.
        """
        if self._version.product == "mysql":
            self._execute(f"SET SESSION MAX_EXECUTION_TIME = {int(timeout_ms)}")
        self._client_timeout = _client_timeout(int(timeout_ms))
        self._set_socket_timeout(self._client_timeout)

    def wait_for_server(self, unbounded: bool) -> None:
        """Com `unbounded`, o cliente espera a resposta até o fim, sem tempo limite.

        Vale para comandos de escrita: o `MAX_EXECUTION_TIME` só corta SELECT, então fechar o
        socket não para o comando no servidor. Sem `unbounded`, volta o limite da sessão.
        """
        self._set_socket_timeout(None if unbounded else self._client_timeout)

    def _set_socket_timeout(self, seconds: int | None) -> None:
        conn: Any = self._conn
        conn._read_timeout = seconds
        conn._write_timeout = seconds
        sock = getattr(conn, "_sock", None)
        if sock is not None:
            sock.settimeout(seconds)

    def _execute(self, sql: str) -> None:
        with self._conn.cursor() as cursor:
            cursor.execute(sql)

    @property
    def server_version(self) -> ServerVersion:
        return self._version

    @property
    def read_only(self) -> bool:
        return self._read_only

    def fetch_all(self, sql: str, params: tuple[Any, ...] = ()) -> list[tuple[Any, ...]]:
        return self.query(sql, params).rows

    def query(self, sql: str, params: tuple[Any, ...] = ()) -> QueryResult:
        try:
            with self._conn.cursor() as cursor:
                cursor.execute(sql, params or None)
                columns = [str(c[0]).lower() for c in cursor.description or ()]
                rows = list(cursor.fetchall()) if cursor.description else []
        except pymysql.err.MySQLError as exc:
            raise _classify_query(exc, lost=not self._conn.open) from None
        return QueryResult(columns, rows)

    def run(self, sql: str, limit: int) -> QueryResult:
        try:
            with self._conn.cursor() as cursor:
                cursor.execute(sql)
                columns = [str(c[0]) for c in cursor.description or ()]
                rows = list(cursor.fetchmany(limit)) if cursor.description else []
                count = cursor.rowcount if cursor.rowcount >= 0 else None
        except pymysql.err.MySQLError as exc:
            raise _classify_query(exc, lost=not self._conn.open) from None
        return QueryResult(columns, rows, count)

    @property
    def closed(self) -> bool:
        return not self._conn.open

    @property
    def backend_pid(self) -> int:
        """Id da sessão no servidor (`CONNECTION_ID()`)."""
        return int(self._conn.thread_id())  # type: ignore[no-untyped-call]

    def close(self) -> None:
        forget_own_session(self)
        if self._conn.open:
            self._conn.close()
