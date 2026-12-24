"""Ponte da alteração de tabela e da amostra, com sessões falsas."""

from __future__ import annotations

import logging
from typing import Any

import pytest

from dbcheckup.bridge import commands
from dbcheckup.bridge.api import BridgeApi
from dbcheckup.dbaccess import DbAccessError, ErrorKind, ServerVersion
from dbcheckup.diagnostics import progress
from dbcheckup.live import live_connections
from dbcheckup.storage import get_database

SHOW_CREATE = "CREATE TABLE `t` (\n  `id` int NOT NULL,\n  `nome` text,\n  `n` int DEFAULT NULL\n)"


class FakeMySql:
    """Catálogo de uma tabela `loja.t` e o registro do que foi pedido."""

    idle_limit_s = None

    def __init__(self, read_only: bool = True) -> None:
        self.read_only = read_only
        self.server_version = ServerVersion("mysql", "mysql", 8, 0, 46, "8.0.46")
        self.sql: list[str] = []
        self.fail: dict[str, DbAccessError] = {}
        self.sample: list[tuple[Any, ...]] = []
        self.closed = False

    def fetch_all(  # noqa: PLR0911 - uma resposta por consulta
        self, sql: str, params: tuple[Any, ...] = ()
    ) -> list[tuple[Any, ...]]:
        self.sql.append(sql)
        for text, error in self.fail.items():
            if text in sql:
                raise error
        if "information_schema.tables" in sql:
            return [("BASE TABLE", "InnoDB", 3, 16384, "")]
        if sql.startswith("SHOW CREATE"):
            return [("t", SHOW_CREATE)]
        if "column_comment" in sql:
            return [
                ("id", "int", "int", "NO", "", None, ""),
                ("nome", "text", "text", "YES", "", "utf8mb4", ""),
                ("n", "int", "int", "YES", "", None, ""),
            ]
        if "SELECT column_name, column_type, data_type" in sql:
            return [("id", "int", "int"), ("nome", "text", "text"), ("foto", "blob", "blob")]
        if "sql_mode" in sql:
            return [("STRICT_TRANS_TABLES",)]
        if sql.startswith("SELECT LEFT"):
            return self.sample
        return []

    def set_statement_timeout(self, timeout_ms: int) -> None:
        self.sql.append(f"timeout {timeout_ms}")

    def close(self) -> None:
        self.closed = True


class Env:
    def __init__(self, monkeypatch: pytest.MonkeyPatch, safe_mode: bool = False) -> None:
        self.api = BridgeApi()
        form = {
            "name": "Loja",
            "engine": "mysql",
            "host": "db",
            "port": 3306,
            "username": "u",
            "database": "loja",
        }
        created = self.api.call("connections.create", {"connection": form, "save_password": False})
        self.cid = int(created["result"]["id"])
        if not safe_mode:
            self.api.call(
                "connections.set_safe_mode", {"id": self.cid, "enabled": False, "confirmed": True}
            )
        self.reader = FakeMySql()
        self.writer = FakeMySql(read_only=False)
        self.opened: list[tuple[bool, int | None]] = []

        def opener(password: str, read_only: bool, timeout_ms: int | None) -> Any:
            self.opened.append((read_only, timeout_ms))
            self.reader.closed = False
            return self.reader

        live_connections().open(self.cid, "segredo", opener)
        self.writer_params: list[Any] = []

        def open_session(params: Any) -> Any:
            self.writer_params.append(params)
            return self.writer

        monkeypatch.setattr(commands, "open_session", open_session)

    def call(self, command: str, **params: Any) -> Any:
        return self.api.call(command, {"id": self.cid, "schema": "loja", "table": "t", **params})

    def shown(self, changes: dict[str, Any]) -> list[str]:
        res = self.call("table.design_plan", changes=changes)
        return [s["sql"] for s in res["result"]["statements"]]

    def run(self, wanted: dict[str, Any], **over: Any) -> Any:
        params: dict[str, Any] = {
            "changes": wanted,
            "statements": self.shown(wanted),
            "confirmed": True,
            "typed_name": "t",
            **over,
        }
        return self.call("table.design_run", **params)


CHANGES = {"columns": [{"name": "n", "type": "bigint"}], "indexes": [], "lock_wait_s": 3}


def test_design_read_and_plan_never_write(monkeypatch: pytest.MonkeyPatch) -> None:
    """ler e planejar usam só a sessão somente leitura."""
    env = Env(monkeypatch, safe_mode=True)
    design = env.call("table.design_read")["result"]
    assert design["safe_mode"] is True
    assert [c["name"] for c in design["columns"]] == ["id", "nome", "n"]
    assert env.shown(CHANGES)[0] == "SET SESSION lock_wait_timeout = 3"
    assert env.opened == [(True, 10_000)]
    assert env.writer_params == []
    assert not any(s.startswith(("ALTER", "SET SESSION lock")) for s in env.reader.sql)


@pytest.mark.parametrize(
    ("safe", "over", "code"),
    [
        (True, {}, "safe_mode_on"),
        (False, {"confirmed": False}, "confirmation_required"),
        (False, {"statements": ["DROP TABLE t"]}, "plan_changed"),
        (False, {"typed_name": None}, "name_mismatch"),
        (False, {"changes": {"columns": [{"name": "x", "nullable": True}]}}, "plan_blocked"),
    ],
)
def test_run_guards(
    monkeypatch: pytest.MonkeyPatch, safe: bool, over: dict[str, Any], code: str
) -> None:
    """modo seguro, confirmação, mesmos comandos e nome da tabela."""
    env = Env(monkeypatch, safe_mode=safe)
    res = env.run(CHANGES, **over)
    assert res["ok"] is False, res
    assert res["error"]["code"] == code
    assert env.writer_params == []


def test_run_without_connection(monkeypatch: pytest.MonkeyPatch) -> None:
    """sem conexão ligada não roda."""
    env = Env(monkeypatch)
    live_connections().close_all()
    for command in ("table.design_read", "schema.sample"):
        assert env.call(command)["error"]["code"] == "not_connected"


def test_run_uses_own_session_without_app_timeout_and_logs(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """sessão própria sem tempo limite, registro e cada passo."""
    env = Env(monkeypatch)
    res = env.run(CHANGES, run_id="r1")["result"]
    assert res["status"] == "ok"
    assert res["failed_index"] is None
    params = env.writer_params[0]
    assert (params.read_only, params.statement_timeout_ms) == (False, 0)
    assert env.writer.closed
    assert [s["sql"] for s in res["steps"]] == env.shown(CHANGES)
    assert [s for s in env.writer.sql if s.startswith(("SET SESSION lock", "ALTER"))] == env.shown(
        CHANGES
    )
    assert res["entry"]["intervention_id"] == "table:design"
    assert (res["entry"]["kind"], res["entry"]["status"]) == ("intervention", "ok")
    assert res["entry"]["result"] == "2/2 ok"


@pytest.mark.parametrize(
    ("error", "status", "message"),
    [
        (("query_failed", "1205"), "error", {"code": "lock_timeout", "params": {"seconds": 3}}),
        ((ErrorKind.CANCELLED, "1317"), "cancelled", {"code": "stopped", "params": {}}),
        (("query_failed", "1062"), "error", None),
    ],
)
def test_run_stops_at_the_first_error(
    monkeypatch: pytest.MonkeyPatch, error: tuple[str, str], status: str, message: Any
) -> None:
    """espera esgotada, Parar e erro: para e diz o que já valeu."""
    env = Env(monkeypatch)
    failure = DbAccessError(error[0], "falhou")
    failure.code = error[1]
    env.writer.fail["ALTER TABLE"] = failure
    changes = {**CHANGES, "indexes": [{"name": "i", "columns": [{"name": "n", "desc": False}]}]}
    res = env.run(changes)["result"]
    assert (res["status"], res["msg"], res["failed_index"]) == (status, message, 1)
    assert [s["error"] for s in res["steps"]] == [None, "falhou"]
    assert not any(s.startswith("CREATE") for s in env.writer.sql)
    assert res["entry"]["status"] == "error"
    assert res["entry"]["result"].startswith("1/3 ok")


def test_stop_before_the_next_statement(monkeypatch: pytest.MonkeyPatch) -> None:
    """Parar pedido antes: o comando seguinte não vai ao banco."""
    env = Env(monkeypatch)
    original = env.writer.fetch_all

    def fetch_all(sql: str, params: tuple[Any, ...] = ()) -> list[tuple[Any, ...]]:
        if sql.startswith("SET SESSION lock"):
            progress.cancel("parar")
        return original(sql, params)

    monkeypatch.setattr(env.writer, "fetch_all", fetch_all)
    res = env.run(CHANGES, run_id="parar")["result"]
    assert (res["status"], res["failed_index"], len(res["steps"])) == ("cancelled", 1, 1)
    assert res["msg"] == {"code": "stopped", "params": {}}


def test_check_never_fails_on_timeout(monkeypatch: pytest.MonkeyPatch) -> None:
    """consulta que não dá tempo vira not_checked; sem permissão, sessions_unknown."""
    env = Env(monkeypatch)
    env.reader.fail["FROM `loja`.`t`"] = DbAccessError(ErrorKind.TIMEOUT)
    env.reader.fail["performance_schema"] = DbAccessError(ErrorKind.PERMISSION_DENIED)
    env.reader.fail.pop("SHOW CREATE", None)
    changes = {"columns": [{"name": "n", "type": "tinyint", "nullable": False}], "indexes": []}
    res = env.call("table.design_check", changes=changes)["result"]
    found = [
        (i["level"], i["msg"]["code"], i["msg"]["params"].get("seconds")) for i in res["items"]
    ]
    assert found == [
        ("warn", "not_checked", 10),
        ("warn", "not_checked", 10),
        ("ok", "fk_free", None),
        ("warn", "sessions_unknown", None),
    ]
    assert "timeout 10000" in env.reader.sql


def test_sample_is_read_only_cut_and_never_stored(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    """LIMIT 20 sem ORDER BY, 5 s, corte no servidor, nada gravado."""
    env = Env(monkeypatch)
    env.reader.sample = [(1, "x" * 201, 4096), (2, "", None), (3, None, 0)]
    with caplog.at_level(logging.DEBUG):
        res = env.call("schema.sample")["result"]
    assert env.opened == [(True, 5_000)]
    query = env.reader.sql[-1]
    assert query == (
        "SELECT LEFT(CAST(`id` AS CHAR), 201), LEFT(CAST(`nome` AS CHAR), 201), LENGTH(`foto`) "
        "FROM `loja`.`t` LIMIT 20"
    )
    assert res["limit"] == 20
    assert res["columns"][2] == {"name": "foto", "type": "blob"}
    assert res["rows"][0][1] == {"text": "x" * 200, "cut": True, "binary": False}
    assert res["rows"][0][2] == {"text": "4096", "cut": False, "binary": True}
    assert res["rows"][1][1] == {"text": "", "cut": False, "binary": False}
    assert res["rows"][1][2] is None
    assert res["rows"][2][1] is None
    assert "xxxx" not in caplog.text
    assert get_database().query("SELECT COUNT(*) AS n FROM intervention_log WHERE sql LIKE ?",
                                ("%LIMIT 20%",))[0]["n"] == 0  # fmt: skip


@pytest.mark.parametrize("kind", [ErrorKind.PERMISSION_DENIED, ErrorKind.TIMEOUT])
def test_sample_errors_have_their_own_code(monkeypatch: pytest.MonkeyPatch, kind: str) -> None:
    """sem permissão e tempo esgotado chegam com o código deles."""
    env = Env(monkeypatch)
    env.reader.fail["SELECT LEFT"] = DbAccessError(kind)
    assert env.call("schema.sample")["error"]["code"] == kind
