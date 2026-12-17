"""Edição rápida na grade no PostgreSQL 17 e no MySQL 8 do ambiente de teste."""

from __future__ import annotations

from collections.abc import Iterator
from typing import Any

import pytest

from dbcheckup.bridge.api import BridgeApi
from dbcheckup.dbaccess import ConnectionParams, Session, open_session
from testenv.settings import SampleDatabase

TABLE = "teste_edicao_grade"


def _admin(db: SampleDatabase) -> Session:
    return open_session(
        ConnectionParams(
            engine=db.engine,  # type: ignore[arg-type]
            host=db.host,
            port=db.port,
            username=db.user,
            password=db.password,
            database=db.database,
            read_only=False,
        )
    )


@pytest.fixture
def table(any_db: SampleDatabase) -> Iterator[str]:
    session = _admin(any_db)
    try:
        session.fetch_all(f"DROP TABLE IF EXISTS {TABLE}")
        session.fetch_all(
            f"CREATE TABLE {TABLE} (id integer PRIMARY KEY, name varchar(40) NOT NULL, "
            "note varchar(40) NULL)"
        )
        session.fetch_all(
            f"INSERT INTO {TABLE} VALUES (1, 'a', NULL), (2, 'b', 'x'), (3, 'c', 'y')"
        )
        yield TABLE
    finally:
        session.fetch_all(f"DROP TABLE IF EXISTS {TABLE}")
        session.close()


def _rows(db: SampleDatabase) -> list[tuple[Any, ...]]:
    session = _admin(db)
    try:
        return [
            tuple(r) for r in session.fetch_all(f"SELECT id, name, note FROM {TABLE} ORDER BY id")
        ]
    finally:
        session.close()


def _connect(api: BridgeApi, db: SampleDatabase, safe_off: bool = True) -> int:
    form = {
        "name": "Teste",
        "engine": db.engine,
        "host": db.host,
        "port": db.port,
        "username": db.user,
        "database": db.database,
    }
    cid = int(
        api.call("connections.create", {"connection": form, "password": db.password})["result"][
            "id"
        ]
    )
    if safe_off:
        api.call("connections.set_safe_mode", {"id": cid, "enabled": False, "confirmed": True})
    assert api.call("connections.open", {"id": cid})["ok"] is True
    return cid


def _args(db: SampleDatabase, cid: int, changes: dict[str, Any]) -> dict[str, Any]:
    schema = "public" if db.engine == "postgresql" else db.database
    return {"id": cid, "schema": schema, "table": TABLE, "key": ["id"], "changes": changes}


def test_info_says_when_the_grid_is_editable(any_db: SampleDatabase, table: str) -> None:
    api = BridgeApi()
    cid = _connect(api, any_db)
    try:
        info = api.call(
            "editor.edit_info",
            {"id": cid, "sql": f"SELECT * FROM {table}", "columns": ["id", "name", "note"]},
        )["result"]
        assert info["editable"] is True
        assert info["key"] == ["id"]
        assert info["table"] == table
        no_key = api.call(
            "editor.edit_info", {"id": cid, "sql": f"SELECT name FROM {table}", "columns": ["name"]}
        )["result"]
        assert no_key["reason"] == "key_not_in_result"
        audit = api.call(
            "editor.edit_info", {"id": cid, "sql": "SELECT * FROM audit_log", "columns": ["id"]}
        )["result"]
        assert audit["editable"] is False
        join = api.call(
            "editor.edit_info",
            {"id": cid, "sql": f"SELECT * FROM {table} a JOIN orders b ON true", "columns": ["id"]},
        )["result"]
        assert join["reason"] == "no_single_table"
        api.call("connections.set_safe_mode", {"id": cid, "enabled": True})
        safe = api.call(
            "editor.edit_info", {"id": cid, "sql": f"SELECT * FROM {table}", "columns": ["id"]}
        )["result"]
        assert safe["reason"] == "safe_mode"
    finally:
        api.call("connections.close", {"id": cid})


def test_apply_edit_insert_and_delete_in_one_transaction(
    any_db: SampleDatabase, table: str
) -> None:
    api = BridgeApi()
    cid = _connect(api, any_db)
    changes = {
        "updates": [{"key": {"id": 2}, "set": {"name": "o'neil", "note": None}}],
        "inserts": [{"values": {"id": "4", "name": "d"}}],
        "deletes": [{"key": {"id": 1}}],
    }
    try:
        args = _args(any_db, cid, changes)
        preview = api.call("editor.edit_preview", args)["result"]
        assert len(preview["statements"]) == 3
        assert preview["statements"][0].startswith("DELETE FROM")
        assert api.call("editor.edit_apply", args)["error"]["code"] == "confirmation_required"
        assert _rows(any_db)[0] == (1, "a", None)
        res = api.call("editor.edit_apply", {**args, "confirmed": True})
        assert res["ok"] is True, res
        run = res["result"]
        assert run["ok"] is True
        assert [r["row_count"] for r in run["results"]] == [1, 1, 1]
        assert run["statements"] == preview["statements"]
        assert _rows(any_db) == [(2, "o'neil", None), (3, "c", "y"), (4, "d", None)]
        log = api.call("interventions.log", {"id": cid})["result"]
        assert log[0]["intervention_id"] == "editor:grid"
    finally:
        api.call("connections.close", {"id": cid})


def test_a_failure_in_the_middle_undoes_everything(any_db: SampleDatabase, table: str) -> None:
    api = BridgeApi()
    cid = _connect(api, any_db)
    changes = {
        "updates": [{"key": {"id": 2}, "set": {"name": "mudou"}}],
        # chave repetida: o banco recusa depois do UPDATE já ter rodado
        "inserts": [{"values": {"id": "3", "name": "dup"}}],
        "deletes": [],
    }
    try:
        res = api.call("editor.edit_apply", {**_args(any_db, cid, changes), "confirmed": True})
        run = res["result"]
        assert run["ok"] is False
        assert run["rolled_back"] is True
        assert run["error"]["index"] == 1
        assert run["error"]["detail"]
        assert _rows(any_db) == [(1, "a", None), (2, "b", "x"), (3, "c", "y")]
    finally:
        api.call("connections.close", {"id": cid})


def test_a_row_count_different_from_one_undoes_everything(
    any_db: SampleDatabase, table: str
) -> None:
    api = BridgeApi()
    cid = _connect(api, any_db)
    changes = {
        "updates": [{"key": {"id": 1}, "set": {"name": "novo"}}],
        # a linha 99 não existe: o DELETE afetaria 0 linhas
        "inserts": [],
        "deletes": [{"key": {"id": 99}}],
    }
    try:
        res = api.call("editor.edit_apply", {**_args(any_db, cid, changes), "confirmed": True})
        run = res["result"]
        assert run["error"]["code"] == "rows_mismatch"
        assert run["rolled_back"] is True
        assert _rows(any_db)[0] == (1, "a", None)
    finally:
        api.call("connections.close", {"id": cid})


def test_the_same_value_still_counts_as_one_row(any_db: SampleDatabase, table: str) -> None:
    api = BridgeApi()
    cid = _connect(api, any_db)
    changes = {"updates": [{"key": {"id": 1}, "set": {"name": "a"}}], "inserts": [], "deletes": []}
    try:
        res = api.call("editor.edit_apply", {**_args(any_db, cid, changes), "confirmed": True})
        assert res["result"]["ok"] is True, res
    finally:
        api.call("connections.close", {"id": cid})


def test_safe_mode_refuses_to_edit(any_db: SampleDatabase, table: str) -> None:
    api = BridgeApi()
    cid = _connect(api, any_db, safe_off=False)
    changes = {"updates": [], "inserts": [], "deletes": [{"key": {"id": 1}}]}
    try:
        res = api.call("editor.edit_apply", {**_args(any_db, cid, changes), "confirmed": True})
        assert res["error"]["code"] == "safe_mode_on"
        assert len(_rows(any_db)) == 3
    finally:
        api.call("connections.close", {"id": cid})
