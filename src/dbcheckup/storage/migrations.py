"""Migrações numeradas do banco local. O esquema só muda por aqui.

Regras:
- Nunca edite uma migração que já saiu numa versão; crie a próxima (version = última + 1).
- Cada migração é uma lista de comandos SQL, aplicada numa transação só.
- Nenhuma coluna guarda senha (ADR-006); `tests/test_storage.py` confere isso.
"""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class Migration:
    version: int
    description: str
    statements: tuple[str, ...]


MIGRATIONS: tuple[Migration, ...] = (
    Migration(
        1,
        "conexões (sem senha) e preferências",
        (
            """
            CREATE TABLE preferences (
                key         TEXT PRIMARY KEY,
                value       TEXT NOT NULL,          -- JSON
                updated_at  TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%SZ', 'now'))
            )
            """,
            """
            CREATE TABLE connections (
                id                  INTEGER PRIMARY KEY AUTOINCREMENT,
                name                TEXT NOT NULL UNIQUE COLLATE NOCASE,
                engine              TEXT NOT NULL CHECK (engine IN ('postgresql', 'mysql')),
                host                TEXT NOT NULL,
                port                INTEGER NOT NULL CHECK (port BETWEEN 1 AND 65535),
                username            TEXT NOT NULL,
                database            TEXT NOT NULL DEFAULT '',
                safe_mode           INTEGER NOT NULL DEFAULT 1 CHECK (safe_mode IN (0, 1)),
                server_version      TEXT,
                version_checked_at  TEXT,
                created_at          TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%SZ', 'now')),
                updated_at          TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%SZ', 'now'))
            )
            """,
        ),
    ),
    Migration(
        2,
        "amostras de clientes conectados",
        (
            """
            CREATE TABLE client_samples (
                id              INTEGER PRIMARY KEY AUTOINCREMENT,
                connection_id   INTEGER NOT NULL REFERENCES connections (id) ON DELETE CASCADE,
                sampled_at      TEXT NOT NULL,          -- UTC, ISO 8601 com segundos
                pid             INTEGER NOT NULL,
                user_name       TEXT NOT NULL,
                application     TEXT NOT NULL,
                client_host     TEXT NOT NULL,          -- origem sem a porta
                database_name   TEXT NOT NULL,
                state           TEXT NOT NULL,          -- active|idle|idle_in_transaction|other
                seconds         INTEGER,                -- duração mostrada na tela
                xact_seconds    INTEGER,
                query           TEXT NOT NULL DEFAULT ''  -- cortada; vazia quando parada
            )
            """,
            "CREATE INDEX client_samples_client ON client_samples "
            "(connection_id, user_name, application, client_host, sampled_at)",
            "CREATE INDEX client_samples_time ON client_samples (sampled_at)",
        ),
    ),
    Migration(
        3,
        "registro das intervenções executadas",
        (
            """
            CREATE TABLE intervention_log (
                id               INTEGER PRIMARY KEY AUTOINCREMENT,
                executed_at      TEXT NOT NULL,         -- UTC, ISO 8601
                -- a conexão pode ser apagada depois; o registro fica, com o nome da época
                connection_id    INTEGER REFERENCES connections (id) ON DELETE SET NULL,
                connection_name  TEXT NOT NULL,
                intervention_id  TEXT NOT NULL,
                sql              TEXT NOT NULL,         -- o comando exato que rodou
                status           TEXT NOT NULL CHECK (status IN ('ok', 'error')),
                result           TEXT NOT NULL DEFAULT ''
            )
            """,
            "CREATE INDEX intervention_log_connection ON intervention_log (connection_id, id)",
        ),
    ),
)
