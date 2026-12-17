"""Abre o arquivo SQLite na pasta de dados do usuário e aplica as migrações pendentes.

- Arquivo: `<pasta de configuração>/dbcheckup.sqlite3` (Windows: %APPDATA%\\DB-Checkup).
  `DBCHECKUP_CONFIG_DIR` troca a pasta, como nas preferências.
- Versão do esquema: `PRAGMA user_version`, mais o histórico na tabela `schema_migrations`.
- As chamadas da ponte chegam de threads diferentes: uma conexão por banco, protegida por trava.
"""

from __future__ import annotations

import sqlite3
import threading
from collections.abc import Iterator, Sequence
from contextlib import contextmanager
from pathlib import Path

from dbcheckup.paths import config_dir
from dbcheckup.storage.migrations import MIGRATIONS, Migration

DB_FILE_NAME = "dbcheckup.sqlite3"


def database_path(directory: Path | None = None) -> Path:
    return (directory or config_dir()) / DB_FILE_NAME


class Database:
    def __init__(self, path: Path, migrations: Sequence[Migration] = MIGRATIONS) -> None:
        self.path = path
        path.parent.mkdir(parents=True, exist_ok=True)
        # isolation_level=None: as transações são abertas à mão em transaction()
        self._conn = sqlite3.connect(path, check_same_thread=False, isolation_level=None)
        self._conn.row_factory = sqlite3.Row
        self._conn.execute("PRAGMA foreign_keys = ON")
        self._lock = threading.RLock()
        self.migrate(migrations)

    @property
    def schema_version(self) -> int:
        with self._lock:
            return int(self._conn.execute("PRAGMA user_version").fetchone()[0])

    @contextmanager
    def transaction(self) -> Iterator[sqlite3.Connection]:
        """Tudo dentro do bloco entra junto ou nada entra."""
        with self._lock:
            self._conn.execute("BEGIN IMMEDIATE")
            try:
                yield self._conn
            except BaseException:
                self._conn.execute("ROLLBACK")
                raise
            self._conn.execute("COMMIT")

    def query(self, sql: str, params: Sequence[object] = ()) -> list[sqlite3.Row]:
        with self._lock:
            return list(self._conn.execute(sql, params).fetchall())

    def vacuum(self) -> None:
        """Devolve ao disco o espaço livre do arquivo (VACUUM; precisa rodar fora de transação)."""
        with self._lock:
            self._conn.execute("VACUUM")

    def file_stats(self) -> tuple[int, int]:
        """(tamanho do arquivo em bytes, bytes livres que o VACUUM devolveria)."""
        with self._lock:
            page = int(self._conn.execute("PRAGMA page_size").fetchone()[0])
            pages = int(self._conn.execute("PRAGMA page_count").fetchone()[0])
            free = int(self._conn.execute("PRAGMA freelist_count").fetchone()[0])
        return pages * page, free * page

    def migrate(self, migrations: Sequence[Migration] = MIGRATIONS) -> list[int]:
        """Aplica, em ordem, as migrações acima da versão gravada. Devolve as aplicadas."""
        versions = [m.version for m in migrations]
        if versions != list(range(1, len(versions) + 1)):
            raise ValueError(f"migrações precisam ser numeradas 1, 2, 3...: {versions}")
        applied: list[int] = []
        with self._lock:
            current = self.schema_version
            if current > len(migrations):
                raise RuntimeError(
                    f"o banco local está na versão {current}, mais nova que este app "
                    f"({len(migrations)}): use uma versão mais nova do DB-Checkup"
                )
            for migration in migrations[current:]:
                with self.transaction() as conn:
                    conn.execute(
                        "CREATE TABLE IF NOT EXISTS schema_migrations ("
                        " version INTEGER PRIMARY KEY, description TEXT NOT NULL,"
                        " applied_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%SZ','now')))"
                    )
                    for statement in migration.statements:
                        conn.execute(statement)
                    conn.execute(
                        "INSERT INTO schema_migrations (version, description) VALUES (?, ?)",
                        (migration.version, migration.description),
                    )
                    conn.execute(f"PRAGMA user_version = {int(migration.version)}")
                applied.append(migration.version)
        return applied

    def close(self) -> None:
        with self._lock:
            self._conn.close()


_open: dict[Path, Database] = {}
_open_lock = threading.Lock()


def get_database(directory: Path | None = None) -> Database:
    """O banco local da pasta de dados (criado e migrado na primeira chamada)."""
    path = database_path(directory).resolve()
    with _open_lock:
        db = _open.get(path)
        if db is None:
            db = _open[path] = Database(path)
        return db
