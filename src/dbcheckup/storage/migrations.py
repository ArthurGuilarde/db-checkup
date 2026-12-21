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
    Migration(
        10,
        "escuta de tabelas: conjuntos e eventos",
        (
            """
            CREATE TABLE listen_sets (
                id             INTEGER PRIMARY KEY AUTOINCREMENT,
                connection_id  INTEGER NOT NULL REFERENCES connections (id) ON DELETE CASCADE,
                name           TEXT NOT NULL,
                tables         TEXT NOT NULL,          -- lista JSON de "schema.tabela"
                created_at     TEXT NOT NULL,          -- UTC, ISO 8601 com segundos
                UNIQUE (connection_id, name)
            )
            """,
            # quem tocou a tabela em cada leitura; o SQL é cortado e fica só neste computador
            """
            CREATE TABLE listen_events (
                id           INTEGER PRIMARY KEY AUTOINCREMENT,
                set_id       INTEGER NOT NULL REFERENCES listen_sets (id) ON DELETE CASCADE,
                sampled_at   TEXT NOT NULL,            -- UTC, ISO 8601 com segundos
                kind         TEXT NOT NULL,            -- access | lock | wait | mdl | mdl_wait
                table_name   TEXT NOT NULL,
                pid          INTEGER NOT NULL,
                user_name    TEXT NOT NULL,
                host         TEXT NOT NULL,
                application  TEXT NOT NULL,
                state        TEXT NOT NULL,
                detail       TEXT NOT NULL,
                query        TEXT NOT NULL
            )
            """,
            "CREATE INDEX listen_events_set ON listen_events (set_id, sampled_at)",
        ),
    ),
    Migration(
        11,
        "escuta de tabelas: I/O por tabela",
        (
            # diferença entre duas leituras dos contadores do servidor, só números
            """
            CREATE TABLE listen_io (
                id          INTEGER PRIMARY KEY AUTOINCREMENT,
                set_id      INTEGER NOT NULL REFERENCES listen_sets (id) ON DELETE CASCADE,
                sampled_at  TEXT NOT NULL,             -- UTC, ISO 8601 com segundos
                table_name  TEXT NOT NULL,
                reads       INTEGER NOT NULL,
                writes      INTEGER NOT NULL,
                disk_reads  INTEGER NOT NULL
            )
            """,
            "CREATE INDEX listen_io_set ON listen_io (set_id, sampled_at)",
        ),
    ),
    Migration(
        12,
        "acompanhar consulta: acompanhamentos, versões e execuções",
        (
            # digest do servidor nos snapshots (vazio nos antigos)
            "ALTER TABLE query_snapshot_items ADD COLUMN digest TEXT",
            """
            CREATE TABLE trackings (
                id             INTEGER PRIMARY KEY AUTOINCREMENT,
                connection_id  INTEGER NOT NULL REFERENCES connections (id) ON DELETE CASCADE,
                name           TEXT NOT NULL,
                mode           TEXT NOT NULL CHECK (mode IN ('digest', 'text')),
                snippet        TEXT NOT NULL DEFAULT '',   -- trecho do texto (modo text)
                active         INTEGER NOT NULL DEFAULT 1 CHECK (active IN (0, 1)),
                created_at     TEXT NOT NULL,              -- UTC, ISO 8601 com segundos
                UNIQUE (connection_id, name)
            )
            """,
            # só texto normalizado e contagens: o exemplo vem sem valores
            """
            CREATE TABLE tracking_versions (
                id               INTEGER PRIMARY KEY AUTOINCREMENT,
                tracking_id      INTEGER NOT NULL REFERENCES trackings (id) ON DELETE CASCADE,
                number           INTEGER NOT NULL,
                query_key        TEXT NOT NULL DEFAULT '',  -- chave da aba Consultas
                digest           TEXT,                      -- MySQL DIGEST ou PostgreSQL queryid
                schema_name      TEXT NOT NULL DEFAULT '',
                sql_text         TEXT NOT NULL,
                example          TEXT,
                tables           TEXT NOT NULL DEFAULT '[]', -- lista JSON de {schema, name}
                role             TEXT NOT NULL CHECK (role IN ('previous', 'current', 'older')),
                first_seen       TEXT,
                last_seen        TEXT,
                base_executions  INTEGER NOT NULL DEFAULT 0, -- resumo importado da aba Consultas
                base_mean_ms     REAL NOT NULL DEFAULT 0,
                base_max_ms      REAL NOT NULL DEFAULT 0,
                base_rows_read   INTEGER NOT NULL DEFAULT 0,
                UNIQUE (tracking_id, number)
            )
            """,
            "CREATE INDEX tracking_versions_digest ON tracking_versions (digest)",
            """
            CREATE TABLE tracking_suggestions (
                id           INTEGER PRIMARY KEY AUTOINCREMENT,
                tracking_id  INTEGER NOT NULL REFERENCES trackings (id) ON DELETE CASCADE,
                digest       TEXT NOT NULL,
                query_key    TEXT NOT NULL DEFAULT '',
                schema_name  TEXT NOT NULL DEFAULT '',
                sql_text     TEXT NOT NULL,
                tables       TEXT NOT NULL DEFAULT '[]',
                calls        INTEGER NOT NULL DEFAULT 0,
                mean_ms      REAL NOT NULL DEFAULT 0,
                max_ms       REAL NOT NULL DEFAULT 0,
                rows_read    INTEGER NOT NULL DEFAULT 0,
                status       TEXT NOT NULL DEFAULT 'pending'
                             CHECK (status IN ('pending', 'ignored', 'accepted')),
                seen_at      TEXT NOT NULL,
                UNIQUE (tracking_id, digest)
            )
            """,
            """
            CREATE TABLE tracking_executions (
                id             INTEGER PRIMARY KEY AUTOINCREMENT,
                connection_id  INTEGER NOT NULL REFERENCES connections (id) ON DELETE CASCADE,
                tracking_id    INTEGER NOT NULL REFERENCES trackings (id) ON DELETE CASCADE,
                version_id     INTEGER NOT NULL REFERENCES tracking_versions (id) ON DELETE CASCADE,
                started_at     TEXT NOT NULL,              -- UTC, ISO 8601 com segundos
                ended_at       TEXT NOT NULL,
                duration_ms    REAL NOT NULL,              -- no lote, a média de cada execução
                rows_read      INTEGER,
                rows_sent      INTEGER,
                rows_affected  INTEGER,
                rows_locked    INTEGER,
                tables_locked  INTEGER,
                session_pid    INTEGER,
                origin         TEXT NOT NULL CHECK (origin IN ('execution', 'batch', 'history')),
                batch_count    INTEGER NOT NULL DEFAULT 1, -- quantas execuções o lote soma
                source_key     TEXT NOT NULL,              -- sem repetir a execução
                UNIQUE (version_id, source_key)
            )
            """,
            "CREATE INDEX tracking_executions_tracking ON tracking_executions "
            "(tracking_id, ended_at)",
            "CREATE INDEX tracking_executions_connection ON tracking_executions "
            "(connection_id, ended_at)",
        ),
    ),
    Migration(
        13,
        "texto inteiro das consultas que o MySQL só guarda cortado",
        (
            # o texto tem os valores reais da consulta: fica só neste arquivo local, como o
            # histórico de sessões; some com a conexão
            """
            CREATE TABLE query_full_texts (
                connection_id  INTEGER NOT NULL REFERENCES connections (id) ON DELETE CASCADE,
                digest         TEXT NOT NULL,
                schema_name    TEXT NOT NULL DEFAULT '',
                sql_text       TEXT NOT NULL,
                source         TEXT NOT NULL CHECK (source IN ('running', 'sample')),
                seen_at        TEXT NOT NULL,              -- UTC, ISO 8601 com segundos
                PRIMARY KEY (connection_id, digest)
            )
            """,
            "CREATE INDEX query_full_texts_seen ON query_full_texts (connection_id, seen_at)",
        ),
    ),
)
