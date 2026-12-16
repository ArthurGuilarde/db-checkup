"""Base das intervenções: declaração, comando exato, modo seguro, confirmação e registro."""

from __future__ import annotations

from collections.abc import Iterator
from typing import Any

import pytest

from dbcheckup.bridge.api import BridgeApi
from dbcheckup.dbaccess import DbAccessError, ErrorKind
from dbcheckup.interventions import (
    Intervention,
    InterventionError,
    Param,
    get_intervention,
    register,
    render_sql,
    unregister,
)

TEXTS = {"pt": "texto", "en": "text"}


def make(
    sql: str = "SELECT pg_cancel_backend({pid:int})",
    params: tuple[Param, ...] = (Param("pid", "int"),),
    engine: Any = "postgresql",
    id: str = "test.cancel",
) -> Intervention:
    return Intervention(
        id=id,
        engine=engine,
        title=TEXTS,
        description=TEXTS,
        effect=TEXTS,
        sql=sql,
        params=params,
    )


@pytest.fixture
def cancel() -> Iterator[Intervention]:
    item = register(make())
    yield item
    unregister(item.id)


def test_declaration_needs_both_languages() -> None:
    with pytest.raises(ValueError, match="title"):
        Intervention(
            id="x",
            engine="postgresql",
            title={"pt": "só pt"},
            description=TEXTS,
            effect=TEXTS,
            sql="SELECT 1",
        )


def test_declaration_placeholders_match_params() -> None:
    with pytest.raises(ValueError, match="marcadores"):
        make(sql="SELECT {pid:int}", params=())
    with pytest.raises(ValueError, match="marcadores"):
        make(sql="SELECT {pid:text}", params=(Param("pid", "int"),))


def test_register_refuses_repeated_id(cancel: Intervention) -> None:
    with pytest.raises(ValueError, match="repetida"):
        register(make())
    assert get_intervention(cancel.id) is cancel


def test_unknown_intervention() -> None:
    with pytest.raises(InterventionError) as err:
        get_intervention("nao.existe")
    assert err.value.code == "intervention_not_found"


@pytest.mark.parametrize(("raw", "expected"), [(42, "42"), ("  7 ", "7"), ("-3", "-3")])
def test_render_int(raw: Any, expected: str) -> None:
    assert render_sql(make(), {"pid": raw}) == f"SELECT pg_cancel_backend({expected})"


@pytest.mark.parametrize("raw", ["1; DROP TABLE x", "abc", True, 1.5, None, ""])
def test_render_int_refuses_anything_else(raw: Any) -> None:
    with pytest.raises(InterventionError) as err:
        render_sql(make(), {"pid": raw})
    assert err.value.code == "invalid_params"


def test_render_quotes_identifiers_and_text_per_engine() -> None:
    params = (Param("table", "ident"), Param("note", "text"))
    sql = "COMMENT ON TABLE {table:ident} IS {note:text}"
    pg = make(sql=sql, params=params)
    my = make(sql=sql, params=params, engine="mysql")
    values = {"table": 'a"b`c', "note": "it's \\ ok"}
    assert render_sql(pg, values) == "COMMENT ON TABLE \"a\"\"b`c\" IS 'it''s \\ ok'"
    assert render_sql(my, values) == "COMMENT ON TABLE `a\"b``c` IS 'it''s \\\\ ok'"


def test_render_refuses_missing_and_extra_params() -> None:
    with pytest.raises(InterventionError) as err:
        render_sql(make(), {"other": 1})
    assert err.value.details == {"missing": ["pid"], "unexpected": ["other"]}
    with pytest.raises(InterventionError):
        render_sql(make(sql="SELECT {t:text}", params=(Param("t", "text"),)), {"t": "a\x00b"})


# --- ponte -------------------------------------------------------------------------------------

FORM = {
    "name": "PG",
    "engine": "postgresql",
    "host": "localhost",
    "port": 5432,
    "username": "u",
    "database": "shop",
}


class FakeSession:
    def __init__(self, answer: list[tuple[Any, ...]] | Exception) -> None:
        self.answer = answer
        self.sql: list[str] = []
        self.closed = False

    def fetch_all(self, sql: str, params: tuple[Any, ...] = ()) -> list[tuple[Any, ...]]:
        self.sql.append(sql)
        if isinstance(self.answer, Exception):
            raise self.answer
        return self.answer

    def close(self) -> None:
        self.closed = True


class Opened:
    def __init__(self, monkeypatch: pytest.MonkeyPatch, session: FakeSession) -> None:
        self.params: list[Any] = []
        self.session = session

        def fake_open(params: Any) -> FakeSession:
            self.params.append(params)
            return session

        monkeypatch.setattr("dbcheckup.bridge.commands.open_session", fake_open)


def connection(api: BridgeApi, safe_mode: bool = True) -> int:
    cid = int(api.call("connections.create", {"connection": FORM, "password": "p"})["result"]["id"])
    if not safe_mode:
        api.call("connections.set_safe_mode", {"id": cid, "enabled": False, "confirmed": True})
    return cid


def run_args(cid: int, **extra: Any) -> dict[str, Any]:
    return {"id": cid, "intervention": "test.cancel", "params": {"pid": 91}, **extra}


def test_list_and_preview(cancel: Intervention) -> None:
    api = BridgeApi()
    listed = api.call("interventions.list", {"engine": "postgresql"})["result"]
    test_item = next(i for i in listed if i["id"] == "test.cancel")
    assert test_item["params"] == [{"name": "pid", "kind": "int"}]
    assert all(i["engine"] == "postgresql" for i in listed)
    mysql_ids = [i["id"] for i in api.call("interventions.list", {"engine": "mysql"})["result"]]
    assert "test.cancel" not in mysql_ids
    cid = connection(api)
    preview = api.call("interventions.preview", run_args(cid))["result"]
    assert preview["sql"] == "SELECT pg_cancel_backend(91)"
    assert preview["blocked"] is True
    assert preview["intervention"]["effect"] == TEXTS


def test_preview_errors(cancel: Intervention) -> None:
    api = BridgeApi()
    cid = connection(api)
    assert (
        api.call("interventions.preview", {**run_args(cid), "params": {"pid": "x"}})["error"][
            "code"
        ]
        == "invalid_params"
    )
    assert (
        api.call("interventions.preview", {**run_args(cid), "intervention": "nada"})["error"][
            "code"
        ]
        == "intervention_not_found"
    )
    assert (
        api.call("interventions.preview", run_args(999))["error"]["code"] == "connection_not_found"
    )
    mysql = int(
        api.call(
            "connections.create",
            {"connection": {**FORM, "engine": "mysql", "name": "My"}, "password": "p"},
        )["result"]["id"]
    )
    wrong = api.call("interventions.preview", run_args(mysql))
    assert wrong["error"]["code"] == "intervention_wrong_engine"


def test_run_is_blocked_while_safe_mode_is_on(
    cancel: Intervention, monkeypatch: pytest.MonkeyPatch
) -> None:
    opened = Opened(monkeypatch, FakeSession([(True,)]))
    api = BridgeApi()
    cid = connection(api)
    res = api.call("interventions.run", run_args(cid, confirmed=True))
    assert res["error"]["code"] == "safe_mode_on"
    assert opened.params == []
    assert api.call("interventions.log", {})["result"] == []


def test_run_needs_explicit_confirmation(
    cancel: Intervention, monkeypatch: pytest.MonkeyPatch
) -> None:
    opened = Opened(monkeypatch, FakeSession([(True,)]))
    api = BridgeApi()
    cid = connection(api, safe_mode=False)
    for confirmed in (False, "yes", 1):
        res = api.call("interventions.run", run_args(cid, confirmed=confirmed))
        assert res["error"]["code"] == "confirmation_required"
        assert res["error"]["details"]["sql"] == "SELECT pg_cancel_backend(91)"
    assert opened.params == []


def test_run_executes_and_records(cancel: Intervention, monkeypatch: pytest.MonkeyPatch) -> None:
    opened = Opened(monkeypatch, FakeSession([(True,)]))
    api = BridgeApi()
    cid = connection(api, safe_mode=False)
    res = api.call("interventions.run", run_args(cid, confirmed=True))
    assert res["ok"] is True, res
    assert opened.params[0].read_only is False
    assert opened.session.sql == ["SELECT pg_cancel_backend(91)"]
    assert opened.session.closed
    entry = res["result"]["entry"]
    assert entry["status"] == "ok"
    assert entry["result"] == "True"
    assert entry["connection_name"] == "PG"
    assert entry["sql"] == "SELECT pg_cancel_backend(91)"
    assert api.call("interventions.log", {"id": cid})["result"] == [entry]


def test_run_failure_is_recorded(cancel: Intervention, monkeypatch: pytest.MonkeyPatch) -> None:
    failure = DbAccessError(ErrorKind.QUERY_FAILED, "permission denied")
    opened = Opened(monkeypatch, FakeSession(failure))
    api = BridgeApi()
    cid = connection(api, safe_mode=False)
    res = api.call("interventions.run", run_args(cid, confirmed=True))
    assert res["error"]["code"] == "query_failed"
    assert opened.session.closed
    log = api.call("interventions.log", {})["result"]
    assert [e["status"] for e in log] == ["error"]
    assert "permission denied" in log[0]["result"]
    assert res["error"]["details"]["log_id"] == log[0]["id"]


def test_log_survives_deleting_the_connection(
    cancel: Intervention, monkeypatch: pytest.MonkeyPatch
) -> None:
    Opened(monkeypatch, FakeSession([]))
    api = BridgeApi()
    cid = connection(api, safe_mode=False)
    api.call("interventions.run", run_args(cid, confirmed=True))
    api.call("connections.delete", {"id": cid})
    log = api.call("interventions.log", {})["result"]
    assert log[0]["connection_id"] is None
    assert log[0]["connection_name"] == "PG"
    assert log[0]["result"] == "ok"
