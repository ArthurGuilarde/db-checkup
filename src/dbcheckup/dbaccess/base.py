"""Tipos comuns da camada de acesso: parâmetros, versão do servidor e erros explicados."""

from __future__ import annotations

import re
import threading
from dataclasses import dataclass, field
from typing import Any, Literal, Protocol, TypedDict

Engine = Literal["postgresql", "mysql"]
Product = Literal["postgresql", "mysql", "mariadb"]

CONNECT_TIMEOUT_S = 5
STATEMENT_TIMEOUT_MS = 15_000
APPLICATION_NAME = "DB-Checkup"


class ErrorKind:
    """Códigos estáveis de erro ao conectar. A interface traduz cada um (connections.error.*)."""

    HOST_UNREACHABLE = "host_unreachable"
    TIMEOUT = "timeout"
    AUTH_FAILED = "auth_failed"
    DATABASE_NOT_FOUND = "database_not_found"
    CONNECTION_FAILED = "connection_failed"
    # erros de consulta (sessão já aberta)
    READ_ONLY = "read_only"
    PERMISSION_DENIED = "permission_denied"
    QUERY_FAILED = "query_failed"
    # o servidor derrubou a sessão (pg_terminate_backend, KILL, servidor reiniciado)
    CONNECTION_LOST = "connection_lost"
    # a sessão caiu no meio de um comando e o app já abriu outra: rodar de novo
    RECONNECTED = "reconnected"
    # o usuário parou o comando (botão Parar do editor SQL)
    CANCELLED = "cancelled"


# Mensagens simples (PT) para log e para quem chama sem interface. A tela usa o código.
MESSAGES = {
    ErrorKind.HOST_UNREACHABLE: "Não foi possível chegar ao servidor: confira host e porta, "
    "e se o banco está ligado.",
    ErrorKind.TIMEOUT: "O servidor não respondeu a tempo.",
    ErrorKind.AUTH_FAILED: "Usuário ou senha incorretos (ou o usuário não pode entrar daqui).",
    ErrorKind.DATABASE_NOT_FOUND: "O banco informado não existe nesse servidor "
    "(ou o usuário não tem acesso a ele).",
    ErrorKind.CONNECTION_FAILED: "Não foi possível conectar.",
    ErrorKind.READ_ONLY: "A sessão é somente leitura (modo seguro): o banco não foi alterado.",
    ErrorKind.PERMISSION_DENIED: "O usuário não tem permissão para essa consulta.",
    ErrorKind.QUERY_FAILED: "A consulta falhou.",
    ErrorKind.CONNECTION_LOST: "O banco encerrou a conexão do app: conecte de novo.",
    ErrorKind.RECONNECTED: "A conexão caiu durante o comando e o app já conectou de novo: "
    "rode outra vez.",
    ErrorKind.CANCELLED: "Comando parado pelo usuário.",
}


class DbAccessError(Exception):
    def __init__(self, kind: str, detail: str = "") -> None:
        super().__init__(MESSAGES.get(kind, MESSAGES[ErrorKind.CONNECTION_FAILED]))
        self.kind = kind
        self.message = str(self)
        self.detail = detail  # mensagem original do driver, para quem quiser o termo técnico
        self.code = ""  # erro da consulta no banco: número (MySQL) ou SQLSTATE (PostgreSQL)


@dataclass(frozen=True)
class ConnectionParams:
    engine: Engine
    host: str
    port: int
    username: str
    password: str = field(repr=False, default="")
    database: str = ""
    connect_timeout: int = CONNECT_TIMEOUT_S
    # 0 = sem tempo limite (editor SQL com "sem limite" em Configurações)
    statement_timeout_ms: int = STATEMENT_TIMEOUT_MS
    # somente leitura por padrão (ADR-008): só uma intervenção confirmada abre sessão de escrita
    read_only: bool = True
    # PostgreSQL: não impõe `statement_timeout` à sessão, para ela ver o valor do servidor
    inherit_timeouts: bool = False


class ServerVersionDict(TypedDict):
    engine: str
    product: str
    version: str
    major: int
    minor: int
    patch: int | None
    display: str
    raw: str


_PRODUCT_LABEL = {"postgresql": "PostgreSQL", "mysql": "MySQL", "mariadb": "MariaDB"}


@dataclass(frozen=True)
class ServerVersion:
    engine: Engine
    product: Product
    major: int
    minor: int
    patch: int | None
    raw: str

    @property
    def version(self) -> str:
        """Versão normalizada: "17.12" (PostgreSQL), "8.4.13" (MySQL)."""
        parts = [self.major, self.minor] + ([self.patch] if self.patch is not None else [])
        return ".".join(str(p) for p in parts)

    @property
    def display(self) -> str:
        return f"{_PRODUCT_LABEL[self.product]} {self.version}"

    def to_dict(self) -> ServerVersionDict:
        return {
            "engine": self.engine,
            "product": self.product,
            "version": self.version,
            "major": self.major,
            "minor": self.minor,
            "patch": self.patch,
            "display": self.display,
            "raw": self.raw,
        }


def parse_postgres_version(version_num: str | int, raw: str = "") -> ServerVersion:
    """`server_version_num` (170012) → 17.12. Do PostgreSQL 10 em diante: major*10000 + minor."""
    num = int(version_num)
    major, rest = divmod(num, 10000)
    if major >= 10:  # noqa: PLR2004
        return ServerVersion("postgresql", "postgresql", major, rest, None, raw or str(num))
    # 9.6.24 = 90624
    minor, patch = divmod(rest, 100)
    return ServerVersion("postgresql", "postgresql", major, minor, patch, raw or str(num))


_MYSQL_RE = re.compile(r"^(\d+)\.(\d+)(?:\.(\d+))?")


def parse_mysql_version(raw: str) -> ServerVersion:
    """`SELECT VERSION()` ("8.4.13", "8.0.40-0ubuntu0.22.04.1", "10.11.6-MariaDB-1") → versão."""
    match = _MYSQL_RE.match(raw.strip())
    if not match:
        raise ValueError(f"versão do MySQL não reconhecida: {raw!r}")
    major, minor, patch = match.groups()
    product: Product = "mariadb" if "mariadb" in raw.lower() else "mysql"
    return ServerVersion(
        "mysql", product, int(major), int(minor), int(patch) if patch else None, raw
    )


@dataclass(frozen=True)
class QueryResult:
    columns: list[str]
    rows: list[tuple[Any, ...]]
    # linhas afetadas (INSERT/UPDATE/DELETE) quando o driver informa; editor SQL
    row_count: int | None = None

    def dicts(self) -> list[dict[str, Any]]:
        return [dict(zip(self.columns, row, strict=False)) for row in self.rows]


_own_lock = threading.Lock()
_own: dict[int, tuple[str, int, int]] = {}


def remember_own_session(session: object, host: str, port: int, pid: int) -> None:
    """Anota uma sessão aberta pelo app (o app não cancela nem encerra as próprias)."""
    with _own_lock:
        _own[id(session)] = (host.lower(), port, pid)


def forget_own_session(session: object) -> None:
    with _own_lock:
        _own.pop(id(session), None)


def own_session_pids(host: str, port: int) -> set[int]:
    """Ids (no servidor) das sessões que este app tem abertas nesse host e porta."""
    key = (host.lower(), port)
    with _own_lock:
        return {pid for h, p, pid in _own.values() if (h, p) == key}


class Session(Protocol):
    """Sessão aberta num servidor. Só a camada de acesso cria sessões."""

    @property
    def server_version(self) -> ServerVersion: ...

    @property
    def read_only(self) -> bool: ...

    def query(self, sql: str, params: tuple[Any, ...] = ()) -> QueryResult:
        """Roda a consulta e devolve colunas (nomes como vieram, em minúsculas) e linhas."""
        ...

    def fetch_all(self, sql: str, params: tuple[Any, ...] = ()) -> list[tuple[Any, ...]]: ...

    @property
    def closed(self) -> bool:
        """True quando a sessão não serve mais (fechada pelo app ou perdida)."""
        ...

    def close(self) -> None: ...


class CommandSession(Session, Protocol):
    """Sessão que também roda comandos do usuário (editor SQL). As sessões reais são."""

    def run(self, sql: str, limit: int) -> QueryResult:
        """Roda um comando sem parâmetros: nomes de coluna como o banco devolveu, no máximo
        `limit` linhas lidas e as linhas afetadas em `row_count`."""
        ...
