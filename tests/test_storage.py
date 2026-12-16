"""Banco local SQLite e migrações, sempre num banco temporário."""

import sqlite3
from pathlib import Path

import pytest

from dbcheckup.__main__ import main
from dbcheckup.storage import (
    DB_FILE_NAME,
    MIGRATIONS,
    Database,
    Migration,
    database_path,
    get_database,
)


def _tables(db: Database) -> set[str]:
    return {r["name"] for r in db.query("SELECT name FROM sqlite_master WHERE type = 'table'")}


def test_file_is_created_in_the_user_data_folder(isolated_config: Path) -> None:
    db = get_database()
    assert db.path == (isolated_config / DB_FILE_NAME).resolve()
    assert db.path.exists()
    assert database_path() == isolated_config / DB_FILE_NAME


def test_opening_the_app_creates_the_database(isolated_config: Path) -> None:
    assert main([], opener=lambda **_: None) == 0
    assert (isolated_config / DB_FILE_NAME).exists()


def test_all_migrations_are_applied_and_version_is_recorded(tmp_path: Path) -> None:
    db = Database(tmp_path / "x.sqlite3")
    assert db.schema_version == len(MIGRATIONS)
    history = db.query("SELECT version FROM schema_migrations ORDER BY version")
    assert [r["version"] for r in history] == [m.version for m in MIGRATIONS]
    assert {"connections", "preferences"} <= _tables(db)


def test_reopening_applies_nothing_new(tmp_path: Path) -> None:
    path = tmp_path / "x.sqlite3"
    Database(path).close()
    db = Database(path)
    assert db.migrate() == []


def test_pending_migrations_are_applied_in_order(tmp_path: Path) -> None:
    path = tmp_path / "x.sqlite3"
    first = Database(path, MIGRATIONS)
    first.close()
    extra = Migration(len(MIGRATIONS) + 1, "teste", ("CREATE TABLE extra (id INTEGER)",))
    db = Database(path, (*MIGRATIONS, extra))
    assert db.schema_version == extra.version
    assert "extra" in _tables(db)


def test_failed_migration_is_rolled_back(tmp_path: Path) -> None:
    path = tmp_path / "x.sqlite3"
    Database(path).close()
    broken = Migration(
        len(MIGRATIONS) + 1, "quebrada", ("CREATE TABLE half (id INTEGER)", "NOT SQL")
    )
    with pytest.raises(sqlite3.OperationalError):
        Database(path, (*MIGRATIONS, broken))
    db = Database(path)
    assert db.schema_version == len(MIGRATIONS)
    assert "half" not in _tables(db)


def test_migrations_must_be_numbered_in_sequence(tmp_path: Path) -> None:
    with pytest.raises(ValueError, match="numeradas"):
        Database(tmp_path / "x.sqlite3", (Migration(2, "pula", ()),))


def test_database_newer_than_the_app_is_refused(tmp_path: Path) -> None:
    path = tmp_path / "x.sqlite3"
    extra = Migration(len(MIGRATIONS) + 1, "futuro", ("CREATE TABLE future (id INTEGER)",))
    Database(path, (*MIGRATIONS, extra)).close()
    with pytest.raises(RuntimeError, match="mais nova"):
        Database(path)


def test_no_column_can_hold_a_password(tmp_path: Path) -> None:
    db = Database(tmp_path / "x.sqlite3")
    for table in _tables(db):
        columns = {r["name"].lower() for r in db.query(f"PRAGMA table_info({table})")}
        assert not any(word in c for c in columns for word in ("password", "secret", "senha"))


def test_connections_table_constraints(tmp_path: Path) -> None:
    db = Database(tmp_path / "x.sqlite3")
    insert = "INSERT INTO connections (name, engine, host, port, username) VALUES (?, ?, ?, ?, ?)"
    with db.transaction() as conn:
        conn.execute(insert, ("Local", "postgresql", "localhost", 5432, "postgres"))
    row = db.query("SELECT * FROM connections")[0]
    assert row["safe_mode"] == 1  # modo seguro começa ligado
    for bad in [
        ("local", "postgresql", "h", 5432, "u"),  # nome repetido, sem diferenciar maiúsculas
        ("Outro", "oracle", "h", 1521, "u"),
        ("Outro", "mysql", "h", 70000, "u"),
    ]:
        with pytest.raises(sqlite3.IntegrityError), db.transaction() as conn:
            conn.execute(insert, bad)
