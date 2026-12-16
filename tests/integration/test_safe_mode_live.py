"""Modo seguro contra o ambiente de teste: com ele ligado, INSERT falha."""

import dataclasses

import pytest

from dbcheckup.dbaccess import ConnectionParams, DbAccessError, ErrorKind, open_session
from testenv.settings import SampleDatabase

INSERT = "INSERT INTO audit_log (actor, action) VALUES ('dbcheckup-test', 'safe-mode')"


def _params(db: SampleDatabase, **change: object) -> ConnectionParams:
    params = ConnectionParams(
        engine="postgresql" if db.engine == "postgresql" else "mysql",
        host=db.host,
        port=db.port,
        username=db.user,
        password=db.password,
        database=db.database,
    )
    return dataclasses.replace(params, **change)  # type: ignore[arg-type]


def _count(db: SampleDatabase) -> int:
    session = open_session(_params(db))
    try:
        rows = session.fetch_all("SELECT COUNT(*) FROM audit_log WHERE actor = 'dbcheckup-test'")
        return int(rows[0][0])
    finally:
        session.close()


def test_insert_fails_with_safe_mode_on(any_db: SampleDatabase) -> None:
    before = _count(any_db)
    session = open_session(_params(any_db, read_only=True))
    try:
        with pytest.raises(DbAccessError) as info:
            session.query(INSERT)
    finally:
        session.close()
    assert info.value.kind == ErrorKind.READ_ONLY
    assert "read" in info.value.detail.lower()
    assert _count(any_db) == before


def test_session_with_safe_mode_off_is_writable(any_db: SampleDatabase) -> None:
    """Só confere o modo da sessão; não grava nada no banco de exemplo."""
    sql = (
        "SELECT current_setting('transaction_read_only')"
        if any_db.engine == "postgresql"
        else "SELECT @@transaction_read_only"
    )
    session = open_session(_params(any_db, read_only=False))
    try:
        assert not session.read_only
        assert str(session.fetch_all(sql)[0][0]) in ("off", "0")
    finally:
        session.close()
