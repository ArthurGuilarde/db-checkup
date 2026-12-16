"""Cadastro de conexões: dados no SQLite (sem senha), senha no cofre (ADR-006)."""

from __future__ import annotations

import sqlite3
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any, Literal, TypedDict

from dbcheckup.connections.secrets import SecretStore
from dbcheckup.storage import Database

Engine = Literal["postgresql", "mysql"]
ENGINES: tuple[Engine, ...] = ("postgresql", "mysql")
DEFAULT_PORTS: dict[Engine, int] = {"postgresql": 5432, "mysql": 3306}
NAME_MAX = 100


class ConnectionStoreError(Exception):
    code = "connection_error"

    def __init__(self, message: str, field: str | None = None) -> None:
        super().__init__(message)
        self.message = message
        self.field = field


class InvalidConnectionError(ConnectionStoreError):
    code = "invalid_connection"


class DuplicateConnectionNameError(ConnectionStoreError):
    code = "duplicate_connection_name"


class ConnectionNotFoundError(ConnectionStoreError):
    code = "connection_not_found"


class ConnectionRecord(TypedDict):
    id: int
    name: str
    engine: str
    host: str
    port: int
    username: str
    database: str
    safe_mode: bool
    server_version: str | None
    version_checked_at: str | None
    password_saved: bool
    created_at: str
    updated_at: str


@dataclass(frozen=True)
class ConnectionInput:
    name: str
    engine: Engine
    host: str
    port: int
    username: str
    database: str = ""

    @classmethod
    def parse(cls, data: Mapping[str, Any]) -> ConnectionInput:
        """Valida o que veio do formulário. Erro aponta o campo (`field`)."""
        name = _text(data, "name", required=True)
        if len(name) > NAME_MAX:
            raise InvalidConnectionError(f"O nome pode ter até {NAME_MAX} caracteres.", "name")
        engine = _text(data, "engine", required=True)
        if engine not in ENGINES:
            raise InvalidConnectionError(f"Tipo de banco não suportado: {engine}", "engine")
        typed_engine: Engine = engine
        port_raw = data.get("port")
        if port_raw in (None, ""):
            port = DEFAULT_PORTS[typed_engine]
        else:
            try:
                port = int(port_raw)
            except (TypeError, ValueError):
                raise InvalidConnectionError("A porta precisa ser um número.", "port") from None
            if isinstance(port_raw, bool) or not 1 <= port <= 65535:  # noqa: PLR2004
                raise InvalidConnectionError("A porta vai de 1 a 65535.", "port")
        database = _text(data, "database", required=False)
        if typed_engine == "postgresql" and not database:
            # No PostgreSQL a sessão só enxerga o banco em que conectou: sem ele,
            # o diagnóstico rodaria num banco vazio. No MySQL o campo é opcional.
            raise InvalidConnectionError(
                "No PostgreSQL, informe o banco de dados que quer diagnosticar.", "database"
            )
        return cls(
            name=name,
            engine=typed_engine,
            host=_text(data, "host", required=True),
            port=port,
            username=_text(data, "username", required=True),
            database=database,
        )


def _text(data: Mapping[str, Any], field: str, *, required: bool) -> str:
    value = data.get(field)
    if value is None:
        value = ""
    if not isinstance(value, str):
        raise InvalidConnectionError(f"Campo {field} inválido.", field)
    value = value.strip()
    if required and not value:
        raise InvalidConnectionError(f"Preencha o campo {field}.", field)
    return value


_COLUMNS = (
    "id, name, engine, host, port, username, database, safe_mode, server_version, "
    "version_checked_at, created_at, updated_at"
)


class ConnectionStore:
    def __init__(self, db: Database, secrets: SecretStore | None = None) -> None:
        self.db = db
        self.secrets = secrets or SecretStore()

    def _record(self, row: sqlite3.Row) -> ConnectionRecord:
        return {
            "id": row["id"],
            "name": row["name"],
            "engine": row["engine"],
            "host": row["host"],
            "port": row["port"],
            "username": row["username"],
            "database": row["database"],
            "safe_mode": bool(row["safe_mode"]),
            "server_version": row["server_version"],
            "version_checked_at": row["version_checked_at"],
            "password_saved": self.secrets.has(row["id"]),
            "created_at": row["created_at"],
            "updated_at": row["updated_at"],
        }

    def all(self) -> list[ConnectionRecord]:
        rows = self.db.query(f"SELECT {_COLUMNS} FROM connections ORDER BY name COLLATE NOCASE")
        return [self._record(r) for r in rows]

    def get(self, connection_id: int) -> ConnectionRecord:
        rows = self.db.query(f"SELECT {_COLUMNS} FROM connections WHERE id = ?", (connection_id,))
        if not rows:
            raise ConnectionNotFoundError(f"Conexão {connection_id} não encontrada.")
        return self._record(rows[0])

    def create(
        self, data: Mapping[str, Any], password: str | None = None, *, save_password: bool = True
    ) -> ConnectionRecord:
        item = ConnectionInput.parse(data)
        try:
            with self.db.transaction() as conn:
                cursor = conn.execute(
                    "INSERT INTO connections (name, engine, host, port, username, database) "
                    "VALUES (?, ?, ?, ?, ?, ?)",
                    (item.name, item.engine, item.host, item.port, item.username, item.database),
                )
                connection_id = int(cursor.lastrowid or 0)
        except sqlite3.IntegrityError as exc:
            raise self._integrity(exc, item.name) from None
        if password and save_password:
            self.secrets.set(connection_id, password)
        return self.get(connection_id)

    def update(
        self,
        connection_id: int,
        data: Mapping[str, Any],
        password: str | None = None,
        *,
        save_password: bool = True,
    ) -> ConnectionRecord:
        """`password=None` mantém a senha guardada; `save_password=False` tira ela do cofre."""
        current = self.get(connection_id)
        item = ConnectionInput.parse(data)
        target_changed = (item.engine, item.host, item.port) != (
            current["engine"],
            current["host"],
            current["port"],
        )
        try:
            with self.db.transaction() as conn:
                conn.execute(
                    "UPDATE connections SET name = ?, engine = ?, host = ?, port = ?, "
                    "username = ?, database = ?, "
                    "server_version = CASE WHEN ? THEN NULL ELSE server_version END, "
                    "version_checked_at = CASE WHEN ? THEN NULL ELSE version_checked_at END, "
                    "updated_at = strftime('%Y-%m-%dT%H:%M:%SZ', 'now') WHERE id = ?",
                    (
                        item.name,
                        item.engine,
                        item.host,
                        item.port,
                        item.username,
                        item.database,
                        target_changed,
                        target_changed,
                        connection_id,
                    ),
                )
        except sqlite3.IntegrityError as exc:
            raise self._integrity(exc, item.name) from None
        if not save_password:
            self.secrets.delete(connection_id)
        elif password:
            self.secrets.set(connection_id, password)
        return self.get(connection_id)

    def delete(self, connection_id: int) -> None:
        """Apaga a conexão e a senha dela no cofre."""
        self.get(connection_id)
        with self.db.transaction() as conn:
            conn.execute("DELETE FROM connections WHERE id = ?", (connection_id,))
        self.secrets.delete(connection_id)

    def password(self, connection_id: int) -> str | None:
        """Senha guardada no cofre, ou None (o app precisa pedir ao usuário)."""
        self.get(connection_id)
        return self.secrets.get(connection_id)

    def set_safe_mode(self, connection_id: int, enabled: bool) -> ConnectionRecord:
        """Liga ou desliga o modo seguro desta conexão (ADR-008). Nasce ligado."""
        self.get(connection_id)
        with self.db.transaction() as conn:
            conn.execute(
                "UPDATE connections SET safe_mode = ?, "
                "updated_at = strftime('%Y-%m-%dT%H:%M:%SZ', 'now') WHERE id = ?",
                (1 if enabled else 0, connection_id),
            )
        return self.get(connection_id)

    def record_server_version(self, connection_id: int, version: str) -> None:
        with self.db.transaction() as conn:
            conn.execute(
                "UPDATE connections SET server_version = ?, "
                "version_checked_at = strftime('%Y-%m-%dT%H:%M:%SZ', 'now') WHERE id = ?",
                (version, connection_id),
            )

    @staticmethod
    def _integrity(exc: sqlite3.IntegrityError, name: str) -> ConnectionStoreError:
        if "UNIQUE" in str(exc) and "name" in str(exc):
            return DuplicateConnectionNameError(f"Já existe uma conexão chamada {name}.", "name")
        return InvalidConnectionError(f"Dados inválidos: {exc}")
