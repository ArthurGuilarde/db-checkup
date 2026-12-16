"""Executar o comando sugerido de um achado: leitura x escrita, modo seguro e registro."""

from __future__ import annotations

import pytest

from dbcheckup.bridge.api import BridgeApi
from dbcheckup.dbaccess import ConnectionParams, DbAccessError, ErrorKind, parse_postgres_version
from dbcheckup.diagnostics.executor import fill
from dbcheckup.sampling import Sampler
from test_editor import FORM, FakeSession


@pytest.fixture
def opened(monkeypatch: pytest.MonkeyPatch) -> list[FakeSession]:
    sessions: list[FakeSession] = []

    def fake_open(params: ConnectionParams) -> FakeSession:
        sessions.append(FakeSession(params))
        return sessions[-1]

    monkeypatch.setattr("dbcheckup.bridge.commands.open_session", fake_open)
    monkeypatch.setattr(Sampler, "start", lambda self: None)
    monkeypatch.setattr(
        "dbcheckup.bridge.commands.probe", lambda params: parse_postgres_version(170012)
    )
    return sessions


def _connection(api: BridgeApi, safe_off: bool) -> int:
    cid = int(api.call("connections.create", {"connection": FORM, "password": "p"})["result"]["id"])
    if safe_off:
        api.call("connections.set_safe_mode", {"id": cid, "enabled": False, "confirmed": True})
    return cid


DROP = 'DROP INDEX CONCURRENTLY "public"."idx_copy";'


def test_preview_tells_read_from_write_and_blocks_writes_in_safe_mode() -> None:
    api = BridgeApi()
    cid = _connection(api, safe_off=False)
    read = api.call("findings.preview", {"id": cid, "statements": ["SELECT 1"]})["result"]
    assert (read["kind"], read["blocked"], read["safe_mode"]) == ("read", False, True)
    write = api.call("findings.preview", {"id": cid, "statements": [DROP]})["result"]
    assert (write["kind"], write["blocked"]) == ("write", True)
    assert write["statements"] == [DROP]
    api.call("connections.set_safe_mode", {"id": cid, "enabled": False, "confirmed": True})
    assert (
        api.call("findings.preview", {"id": cid, "statements": [DROP]})["result"]["blocked"]
        is False
    )


def test_unfilled_placeholders_are_refused() -> None:
    api = BridgeApi()
    cid = _connection(api, safe_off=True)
    res = api.call(
        "findings.preview", {"id": cid, "statements": ["ALTER TABLE t ADD PRIMARY KEY (<column>);"]}
    )
    assert res["error"]["code"] == "sql_incomplete"


def test_write_in_safe_mode_never_opens_a_session(opened: list[FakeSession]) -> None:
    api = BridgeApi()
    cid = _connection(api, safe_off=False)
    res = api.call("findings.run", {"id": cid, "statements": [DROP], "confirmed": True})
    assert res["error"]["code"] == "safe_mode_on"
    assert opened == []


def test_nothing_runs_without_confirmation(opened: list[FakeSession]) -> None:
    api = BridgeApi()
    cid = _connection(api, safe_off=True)
    res = api.call("findings.run", {"id": cid, "statements": [DROP]})
    assert res["error"]["code"] == "confirmation_required"
    assert res["error"]["details"]["statements"] == [DROP]
    assert opened == []


def test_read_runs_in_a_read_only_session_and_is_not_logged(opened: list[FakeSession]) -> None:
    api = BridgeApi()
    cid = _connection(api, safe_off=False)
    res = api.call(
        "findings.run",
        {"id": cid, "statements": ["SELECT pid FROM pg_stat_activity"], "confirmed": True},
    )
    assert res["ok"] is True, res
    run = res["result"]
    assert run["kind"] == "read"
    assert run["entry"] is None
    assert run["results"][0]["rows"] == [[1, "a"], [2, "b"]]
    assert opened[0].params is not None
    assert opened[0].params.read_only is True
    assert opened[0].closed
    assert api.call("interventions.log", {})["result"] == []


def test_write_runs_with_a_writing_session_and_is_logged(opened: list[FakeSession]) -> None:
    api = BridgeApi()
    cid = _connection(api, safe_off=True)
    res = api.call(
        "findings.run",
        {"id": cid, "statements": [DROP], "rule_id": "pg-index-duplicate", "confirmed": True},
    )
    assert res["ok"] is True, res
    run = res["result"]
    assert run["kind"] == "write"
    assert opened[0].params is not None
    assert opened[0].params.read_only is False
    assert opened[0].ran == [DROP]
    assert run["steps"][0]["sql"] == DROP
    assert run["entry"]["intervention_id"] == "finding:pg-index-duplicate"
    assert run["entry"]["status"] == "ok"
    log = api.call("interventions.log", {})["result"]
    assert [e["sql"] for e in log] == [DROP]


def test_database_error_is_in_the_result_and_in_the_log(
    opened: list[FakeSession], monkeypatch: pytest.MonkeyPatch
) -> None:
    api = BridgeApi()
    cid = _connection(api, safe_off=True)

    def fail(params: ConnectionParams) -> FakeSession:
        session = FakeSession(params)
        session.answers[DROP] = DbAccessError(ErrorKind.QUERY_FAILED, "índice em uso")
        return session

    monkeypatch.setattr("dbcheckup.bridge.commands.open_session", fail)
    res = api.call("findings.run", {"id": cid, "statements": [DROP], "confirmed": True})
    run = res["result"]
    assert run["results"][0]["error"]["detail"] == "índice em uso"
    assert run["entry"]["status"] == "error"
    assert "índice em uso" in run["entry"]["result"]


def test_loose_values_are_quoted_in_the_suggested_command() -> None:
    sql = "SELECT 1 WHERE q ILIKE '%{table_name}%' AND x = {pid}"
    values = {"table_name": "o'brien", "pid": "7"}
    assert fill(sql, values, "postgresql") == "SELECT 1 WHERE q ILIKE '%o''brien%' AND x = 7"
    assert fill(sql, {"table_name": "a\\b'", "pid": "7"}, "mysql").startswith(
        "SELECT 1 WHERE q ILIKE '%a\\\\b''%'"
    )
    # os textos explicativos (sem banco) não mudam
    assert fill("tabela {table_name}", values) == "tabela o'brien"
