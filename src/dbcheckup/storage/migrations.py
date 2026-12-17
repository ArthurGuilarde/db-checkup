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
    Migration(
        4,
        "limites ajustáveis por conexão",
        (
            """
            CREATE TABLE connection_limits (
                connection_id  INTEGER NOT NULL REFERENCES connections (id) ON DELETE CASCADE,
                param_id       TEXT NOT NULL,
                value          REAL NOT NULL,
                PRIMARY KEY (connection_id, param_id)
            )
            """,
        ),
    ),
    Migration(
        5,
        "leituras dos contadores de uso das tabelas e índices do MySQL",
        (
            """
            CREATE TABLE usage_snapshots (
                id              INTEGER PRIMARY KEY AUTOINCREMENT,
                connection_id   INTEGER NOT NULL REFERENCES connections (id) ON DELETE CASCADE,
                taken_on        TEXT NOT NULL,
                server_started  INTEGER NOT NULL
            )
            """,
            "CREATE INDEX usage_snapshots_connection ON usage_snapshots (connection_id, taken_on)",
            """
            CREATE TABLE usage_counters (
                snapshot_id  INTEGER NOT NULL REFERENCES usage_snapshots (id) ON DELETE CASCADE,
                kind         TEXT NOT NULL,
                schema_name  TEXT NOT NULL,
                table_name   TEXT NOT NULL,
                index_name   TEXT NOT NULL,
                value        INTEGER NOT NULL,
                PRIMARY KEY (snapshot_id, kind, schema_name, table_name, index_name)
            ) WITHOUT ROWID
            """,
        ),
    ),
    Migration(
        6,
        "histórico de ações: tipo e duração no registro",
        (
            "ALTER TABLE intervention_log ADD COLUMN kind TEXT NOT NULL DEFAULT 'intervention'",
            "ALTER TABLE intervention_log ADD COLUMN duration_ms INTEGER",
            "UPDATE intervention_log SET kind = 'finding' WHERE intervention_id LIKE 'finding:%'",
            "UPDATE intervention_log SET kind = 'grid_edit' WHERE intervention_id = 'editor:grid'",
            "CREATE INDEX intervention_log_kind ON intervention_log (kind, id)",
        ),
    ),
    Migration(
        7,
        "leituras dos contadores de atividade por usuário",
        (
            """
            CREATE TABLE user_snapshots (
                id              INTEGER PRIMARY KEY AUTOINCREMENT,
                connection_id   INTEGER NOT NULL REFERENCES connections (id) ON DELETE CASCADE,
                taken_at        TEXT NOT NULL,          -- UTC, ISO 8601 com segundos
                counted_since   INTEGER NOT NULL        -- início dos contadores (UNIX) ou 0
            )
            """,
            "CREATE INDEX user_snapshots_connection ON user_snapshots (connection_id, taken_at)",
            # só contagens por conta: nunca texto de consulta nem senha
            """
            CREATE TABLE user_counters (
                snapshot_id  INTEGER NOT NULL REFERENCES user_snapshots (id) ON DELETE CASCADE,
                user_name    TEXT NOT NULL,
                statements   INTEGER NOT NULL,
                connections  INTEGER NOT NULL,
                PRIMARY KEY (snapshot_id, user_name)
            ) WITHOUT ROWID
            """,
        ),
    ),
    Migration(
        8,
        "linhas e tabelas travadas por leitura no histórico de clientes",
        (
            # só contagens da transação aberta, nunca dados das linhas; NULL = sem transação ou
            # o banco não informa (PostgreSQL não conta linhas)
            "ALTER TABLE client_samples ADD COLUMN rows_modified INTEGER",
            "ALTER TABLE client_samples ADD COLUMN rows_locked INTEGER",
            "ALTER TABLE client_samples ADD COLUMN tables_locked INTEGER",
        ),
    ),
    Migration(
        9,
        "snapshots do ranking de consultas pesadas",
        (
            """
            CREATE TABLE query_snapshots (
                id              INTEGER PRIMARY KEY AUTOINCREMENT,
                connection_id   INTEGER NOT NULL REFERENCES connections (id) ON DELETE CASCADE,
                taken_at        TEXT NOT NULL,          -- UTC, ISO 8601 com segundos
                stats_since     TEXT                    -- início do acumulado no servidor
            )
            """,
            "CREATE INDEX query_snapshots_connection ON query_snapshots (connection_id, taken_at)",
            # só texto normalizado e contagens: nunca valores de parâmetros nem exemplos de consulta
            """
            CREATE TABLE query_snapshot_items (
                snapshot_id  INTEGER NOT NULL REFERENCES query_snapshots (id) ON DELETE CASCADE,
                key          TEXT NOT NULL,
                schema       TEXT NOT NULL,
                user_name    TEXT,
                sql          TEXT NOT NULL,
                calls        INTEGER NOT NULL,
                total_ms     REAL NOT NULL,
                rows_read    INTEGER NOT NULL,
                PRIMARY KEY (snapshot_id, key)
            ) WITHOUT ROWID
            """,
        ),
    ),
)
