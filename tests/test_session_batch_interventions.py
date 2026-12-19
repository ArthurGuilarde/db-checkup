"""Cancelar e encerrar várias sessões de uma vez: um comando por sessão, um histórico."""

from __future__ import annotations

from typing import Any

import pytest

from dbcheckup.bridge.api import BridgeApi
from dbcheckup.dbaccess import DbAccessError, ErrorKind
from dbcheckup.interventions import (
    InterventionError,
    get_intervention,
    render_sql,
    render_statements,
)
from dbcheckup.interventions.catalog import MAX_REPEAT_VALUES, Intervention, Param

FORM = {
    "name": "PG",
    "engine": "postgresql",
    "host": "localhost",
    "port": 5432,
    "username": "u",
    "database": "shop",
}


@pytest.mark.parametrize(
    ("intervention", "one"),
    [
        ("postgresql.sessions.cancel_many", "SELECT pg_cancel_backend({})"),
        ("postgresql.sessions.terminate_many", "SELECT pg_terminate_backend({})"),
        ("mysql.sessions.cancel_many", "KILL QUERY {}"),
        ("mysql.sessions.terminate_many", "KILL {}"),
    ],
)
def test_batch_session_interventions_are_declared(intervention: str, one: str) -> None:
    """Um comando por sessão marcada, na ordem, sem repetir."""
    item = get_intervention(intervention)
    statements = render_statements(item, {"pid": [11, "12", 11, 13]})
    assert statements == [one.format(11), one.format(12), one.format(13)]
    assert render_sql(item, {"pid": [11, 12]}) == f"{one.format(11)};\n{one.format(12)}"
    assert item.session_param == "pid"
    assert item.repeat_param == "pid"
    assert item.keep_going is True
    for texts in (item.title, item.description, item.effect):
        assert texts["pt"]
        assert texts["en"]
        assert texts["pt"] != texts["en"]


@pytest.mark.parametrize("raw", [[], "11", 11, None, [1, "x"], [True], ["1; DROP"]])
def test_batch_refuses_anything_but_a_list_of_integers(raw: Any) -> None:
    item = get_intervention("postgresql.sessions.terminate_many")
    with pytest.raises(InterventionError) as err:
        render_statements(item, {"pid": raw})
    assert err.value.code == "invalid_params"


def test_batch_has_a_maximum() -> None:
    item = get_intervention("mysql.sessions.terminate_many")
    assert (
        len(render_statements(item, {"pid": list(range(1, MAX_REPEAT_VALUES + 1))}))
        == MAX_REPEAT_VALUES
    )
    with pytest.raises(InterventionError):
        render_statements(item, {"pid": list(range(1, MAX_REPEAT_VALUES + 2))})


def test_ints_param_only_in_a_batch() -> None:
    texts = {"pt": "a", "en": "b"}
    with pytest.raises(ValueError, match="lote"):
        Intervention(
            id="x.batch",
            engine="postgresql",
            title=texts,
            description=texts,
            effect=texts,
            sql="SELECT {pid:int}",
            params=(Param("pid", "ints"),),
        )


class Session:
    """Sessão falsa: o pid 13 já saiu (erro do banco)."""

    def __init__(self) -> None:
        self.sql: list[str] = []
        self.closed = False

    def fetch_all(self, sql: str, params: tuple[Any, ...] = ()) -> list[tuple[Any, ...]]:
        self.sql.append(sql)
        if sql.endswith(" 13"):
            raise DbAccessError(ErrorKind.QUERY_FAILED, "Unknown thread id: 13")
        return []

    def close(self) -> None:
        self.closed = True


def _api(monkeypatch: pytest.MonkeyPatch, engine: str = "mysql") -> tuple[BridgeApi, int, Session]:
    session = Session()
    monkeypatch.setattr("dbcheckup.bridge.commands.open_session", lambda params: session)
    api = BridgeApi()
    form = {**FORM, "engine": engine, "name": "My"}
    cid = int(api.call("connections.create", {"connection": form, "password": "p"})["result"]["id"])
    return api, cid, session


def test_batch_runs_every_session_and_one_entry_in_history(monkeypatch: pytest.MonkeyPatch) -> None:
    """Um comando por sessão, uma confirmação, uma linha no histórico."""
    api, cid, session = _api(monkeypatch)
    api.call("connections.set_safe_mode", {"id": cid, "enabled": False, "confirmed": True})
    args = {"id": cid, "intervention": "mysql.sessions.terminate_many", "params": {"pid": [11, 12]}}
    preview = api.call("interventions.preview", args)["result"]
    assert preview["sql"] == "KILL 11;\nKILL 12"
    assert preview["blocked"] is False
    res = api.call("interventions.run", {**args, "confirmed": True})
    assert res["ok"] is True, res
    assert session.sql == ["KILL 11", "KILL 12"]
    assert [s["sql"] for s in res["result"]["steps"]] == ["KILL 11", "KILL 12"]
    log = api.call("interventions.log", {"id": cid})["result"]
    assert len(log) == 1
    assert log[0]["status"] == "ok"
    assert log[0]["result"] == "2/2 ok"
    assert log[0]["sql"] == "KILL 11;\nKILL 12"


def test_batch_goes_on_when_a_session_already_left(monkeypatch: pytest.MonkeyPatch) -> None:
    """A sessão que já saiu fica com o erro no passo e as outras seguem."""
    api, cid, session = _api(monkeypatch)
    api.call("connections.set_safe_mode", {"id": cid, "enabled": False, "confirmed": True})
    res = api.call(
        "interventions.run",
        {
            "id": cid,
            "intervention": "mysql.sessions.terminate_many",
            "params": {"pid": [11, 13, 12]},
            "confirmed": True,
        },
    )
    assert res["ok"] is True, res
    assert session.sql == ["KILL 11", "KILL 13", "KILL 12"]
    steps = res["result"]["steps"]
    assert [s.get("error") for s in steps] == [None, "Unknown thread id: 13", None]
    entry = res["result"]["entry"]
    assert entry["status"] == "error"
    assert entry["result"].startswith("2/3 ok; KILL 13: Unknown thread id: 13")


def test_batch_blocked_by_safe_mode_and_needs_confirmation(monkeypatch: pytest.MonkeyPatch) -> None:
    """Modo seguro e confirmação valem para o lote como para uma sessão."""
    api, cid, session = _api(monkeypatch, "postgresql")
    args = {"id": cid, "intervention": "postgresql.sessions.cancel_many", "params": {"pid": [5, 6]}}
    assert api.call("interventions.preview", args)["result"]["blocked"] is True
    assert (
        api.call("interventions.run", {**args, "confirmed": True})["error"]["code"]
        == "safe_mode_on"
    )
    api.call("connections.set_safe_mode", {"id": cid, "enabled": False, "confirmed": True})
    assert api.call("interventions.run", args)["error"]["code"] == "confirmation_required"
    assert session.sql == []


def test_batch_refuses_when_any_session_is_the_apps_own(monkeypatch: pytest.MonkeyPatch) -> None:
    """Se uma das sessões é do próprio app, nada roda."""
    api, cid, session = _api(monkeypatch, "postgresql")
    monkeypatch.setattr("dbcheckup.bridge.commands.own_session_pids", lambda host, port: {77})
    api.call("connections.set_safe_mode", {"id": cid, "enabled": False, "confirmed": True})
    args = {
        "id": cid,
        "intervention": "postgresql.sessions.terminate_many",
        "params": {"pid": [5, 77]},
    }
    for command, extra in (
        ("interventions.preview", {}),
        ("interventions.run", {"confirmed": True}),
    ):
        res = api.call(command, {**args, **extra})
        assert res["error"]["code"] == "own_session"
        assert res["error"]["details"] == {"pid": 77}
    assert session.sql == []
