"""Editor SQL no PostgreSQL 17 e no MySQL 8 do ambiente de teste."""

from __future__ import annotations

from dbcheckup.bridge.api import BridgeApi
from testenv.settings import SampleDatabase


def _open(api: BridgeApi, db: SampleDatabase) -> int:
    form = {
        "name": "Teste",
        "engine": db.engine,
        "host": db.host,
        "port": db.port,
        "username": db.user,
        "database": db.database,
    }
    cid = int(
        api.call("connections.create", {"connection": form, "save_password": False})["result"]["id"]
    )
    assert api.call("connections.open", {"id": cid, "password": db.password})["ok"] is True
    return cid


def test_editor_runs_reads_and_shows_errors(any_db: SampleDatabase) -> None:
    api = BridgeApi()
    cid = _open(api, any_db)
    try:
        res = api.call(
            "editor.run",
            {
                "id": cid,
                "statements": [
                    'SELECT id AS "OrderId", id * 1.5 AS total, created_at FROM orders ORDER BY id'
                    if any_db.engine == "postgresql"
                    else "SELECT id AS `OrderId`, id * 1.5 AS total, created_at "
                    "FROM orders ORDER BY id",
                    "SELECT * FROM tabela_que_nao_existe",
                    "SELECT 1",
                ],
                "max_rows": 5,
            },
        )
        assert res["ok"] is True, res
        run = res["result"]
        first, second = run["results"]
        assert first["columns"] == ["OrderId", "total", "created_at"]
        assert len(first["rows"]) == 5
        assert first["truncated"] is True
        assert isinstance(first["rows"][0][1], str)  # numeric/decimal vira texto exato
        assert first["duration_ms"] >= 0
        assert second["error"] is not None
        assert "tabela_que_nao_existe" in second["error"]["detail"]
        assert run["stopped"] is True
    finally:
        api.call("connections.close", {"id": cid})


def test_safe_mode_blocks_writes(any_db: SampleDatabase) -> None:
    api = BridgeApi()
    cid = _open(api, any_db)
    try:
        res = api.call(
            "editor.run",
            {"id": cid, "statements": ["UPDATE orders SET status = status WHERE id = 1"]},
        )
        error = res["result"]["results"][0]["error"]
        assert error is not None
        assert error["code"] == "safe_mode_write"
        assert res["result"]["read_only"] is True
        if any_db.engine == "postgresql":
            # parece leitura, mas grava: a sessão somente leitura barra
            res = api.call(
                "editor.run",
                {
                    "id": cid,
                    "statements": ["SELECT nextval(pg_get_serial_sequence('orders', 'id'))"],
                },
            )
            error = res["result"]["results"][0]["error"]
            assert error is not None
            assert error["code"] == "read_only"
    finally:
        api.call("connections.close", {"id": cid})


def test_writes_with_confirmation_without_safe_mode(any_db: SampleDatabase) -> None:
    api = BridgeApi()
    cid = _open(api, any_db)
    statements = [
        "CREATE TABLE editor_probe (id int primary key, name varchar(20))",
        "INSERT INTO editor_probe VALUES (1, 'a'), (2, 'b')",
        "SELECT name FROM editor_probe ORDER BY id",
    ]
    try:
        api.call("connections.set_safe_mode", {"id": cid, "enabled": False, "confirmed": True})
        res = api.call("editor.run", {"id": cid, "statements": statements})
        assert res["error"]["code"] == "confirmation_required"
        assert res["error"]["details"]["indexes"] == [0, 1]
        res = api.call("editor.run", {"id": cid, "statements": statements, "confirmed": True})
        assert res["ok"] is True, res
        create, insert, select = res["result"]["results"]
        assert create["error"] is None
        assert insert["row_count"] == 2
        assert select["rows"] == [["a"], ["b"]]
        assert res["result"]["read_only"] is False
    finally:
        api.call(
            "editor.run",
            {"id": cid, "statements": ["DROP TABLE IF EXISTS editor_probe"], "confirmed": True},
        )
        api.call("connections.close", {"id": cid})
