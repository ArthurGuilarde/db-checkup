"""Conexão ligada enquanto o app está aberto, com sessões simuladas."""

from __future__ import annotations

from typing import Any

import pytest

from dbcheckup.bridge.api import BridgeApi
from dbcheckup.dbaccess import (
    ConnectionParams,
    DbAccessError,
    ErrorKind,
    QueryResult,
    ServerVersion,
    parse_postgres_version,
)
from dbcheckup.interventions import Intervention, Param, register, unregister
from dbcheckup.live import LiveConnections, live_connections
from dbcheckup.live.registry import LiveConnection
from dbcheckup.paths import config_dir
from dbcheckup.sampling import Sampler

PG_ROW = (7, "app", "billing", "10.0.0.5", "shop", "active", "SELECT 1", 3, 3, None, 60, "", None)
FORM = {
    "name": "PG",
    "engine": "postgresql",
    "host": "localhost",
    "port": 5432,
    "username": "u",
    "database": "shop",
}
SECRET = "s3nha-que-nao-vai-pro-disco"


class FakeSession:
    def __init__(self, params: ConnectionParams) -> None:
        self.params = params
        self.closed = False
        self.error: Exception | None = None

    @property
    def server_version(self) -> ServerVersion:
        return parse_postgres_version(170012)

    @property
    def read_only(self) -> bool:
        return self.params.read_only

    def fetch_all(self, sql: str, params: tuple[Any, ...] = ()) -> list[tuple[Any, ...]]:
        if self.error is not None:
            raise self.error
        return [PG_ROW] if "pg_stat_activity" in sql else []

    def query(self, sql: str, params: tuple[Any, ...] = ()) -> QueryResult:
        return QueryResult([], self.fetch_all(sql, params))

    def close(self) -> None:
        self.closed = True


@pytest.fixture
def opened(monkeypatch: pytest.MonkeyPatch) -> list[FakeSession]:
    sessions: list[FakeSession] = []

    def fake_open(params: ConnectionParams) -> FakeSession:
        sessions.append(FakeSession(params))
        return sessions[-1]

    monkeypatch.setattr("dbcheckup.bridge.commands.open_session", fake_open)
    # amostragem sem thread e sem sessão: aqui só importa a sessão das abas
    monkeypatch.setattr(Sampler, "start", lambda self: None)
    monkeypatch.setattr(
        "dbcheckup.bridge.commands.probe", lambda params: parse_postgres_version(170012)
    )
    return sessions


@pytest.fixture
def api() -> BridgeApi:
    return BridgeApi()


def _create_without_vault(api: BridgeApi) -> int:
    res = api.call(
        "connections.create",
        {"connection": FORM, "password": None, "save_password": False},
    )
    return int(res["result"]["id"])


def test_tabs_do_not_ask_the_password_again_after_connect(
    api: BridgeApi, opened: list[FakeSession]
) -> None:
    cid = _create_without_vault(api)
    assert api.call("clients.list", {"id": cid})["error"]["code"] == "password_required"
    assert api.call("connections.open", {"id": cid, "password": SECRET})["ok"] is True
    for command in ("clients.list", "diagnostics.run", "inventory.tables_indexes", "logs.access"):
        res = api.call(command, {"id": cid})
        assert res["ok"] is True, (command, res)
    # uma só sessão somente leitura serve todas as abas, com a senha digitada no Conectar
    assert len(opened) == 1
    assert opened[0].read_only is True
    assert opened[0].params.password == SECRET
    assert api.call("connections.live")["result"] == {"live": [cid]}


def test_password_stays_only_in_memory(api: BridgeApi, opened: list[FakeSession]) -> None:
    cid = _create_without_vault(api)
    api.call("connections.open", {"id": cid, "password": SECRET})
    api.call("clients.list", {"id": cid})
    for path in config_dir().rglob("*"):
        if path.is_file():
            assert SECRET.encode() not in path.read_bytes(), path
    assert SECRET not in repr(live_connections().get(cid))


def test_disconnect_forgets_the_password(api: BridgeApi, opened: list[FakeSession]) -> None:
    cid = _create_without_vault(api)
    api.call("connections.open", {"id": cid, "password": SECRET})
    api.call("clients.list", {"id": cid})
    assert api.call("connections.close", {"id": cid})["result"]["was_live"] is True
    assert opened[0].closed
    assert live_connections().password(cid) is None
    assert api.call("clients.list", {"id": cid})["error"]["code"] == "password_required"
    assert api.call("connections.live")["result"] == {"live": []}


def test_restarting_the_app_starts_with_nothing_connected(
    api: BridgeApi, opened: list[FakeSession]
) -> None:
    cid = _create_without_vault(api)
    api.call("connections.open", {"id": cid, "password": SECRET})
    # um processo novo tem um registro novo, vazio
    assert LiveConnections().ids() == []
    live_connections().close_all()
    assert api.call("clients.list", {"id": cid})["error"]["code"] == "password_required"


@pytest.mark.parametrize("command", ["clients.list", "diagnostics.run", "inventory.tables_indexes"])
def test_connection_dropped_mid_command_reconnects_by_itself(
    api: BridgeApi, opened: list[FakeSession], command: str
) -> None:
    """a sessão cai no meio do comando, o servidor responde: o app abre outra
    sessão com a senha em memória, avisa para rodar de novo e a conexão segue ligada."""
    cid = _create_without_vault(api)
    api.call("connections.open", {"id": cid, "password": SECRET})
    assert api.call(command, {"id": cid})["ok"] is True
    before = len(opened)
    opened[0].error = DbAccessError(ErrorKind.CONNECTION_LOST, "terminating connection")
    res = api.call(command, {"id": cid})
    assert res["ok"] is False
    assert res["error"]["code"] == "reconnected"
    assert res["error"]["details"]["id"] == cid
    assert opened[0].closed
    assert len(opened) > before
    assert opened[-1].params.password == SECRET
    assert live_connections().is_live(cid)
    assert live_connections().dropped(cid) is None
    # rodar de novo funciona, sem pedir a senha
    assert api.call(command, {"id": cid})["ok"] is True


@pytest.mark.parametrize("command", ["clients.list", "diagnostics.run", "inventory.tables_indexes"])
def test_connection_dropped_by_the_server(
    api: BridgeApi,
    opened: list[FakeSession],
    monkeypatch: pytest.MonkeyPatch,
    command: str,
) -> None:
    """quando nem outra sessão abre (servidor fora), a conexão é desligada."""
    cid = _create_without_vault(api)
    api.call("connections.open", {"id": cid, "password": SECRET})
    assert api.call(command, {"id": cid})["ok"] is True
    opened[0].error = DbAccessError(ErrorKind.CONNECTION_LOST, "terminating connection")

    def unreachable(params: ConnectionParams) -> FakeSession:
        raise DbAccessError(ErrorKind.HOST_UNREACHABLE, "connection refused")

    monkeypatch.setattr("dbcheckup.bridge.commands.open_session", unreachable)
    res = api.call(command, {"id": cid})
    assert res["ok"] is False
    assert res["error"]["code"] == "connection_lost"
    assert res["error"]["details"]["id"] == cid
    assert opened[0].closed
    assert live_connections().dropped(cid) == "terminating connection"
    assert api.call("connections.live")["result"] == {"live": []}
    # sem senha no cofre, conectar de novo pede a senha
    assert api.call("clients.list", {"id": cid})["error"]["code"] == "password_required"
    assert api.call("connections.open", {"id": cid})["error"]["code"] == "password_required"


def test_other_errors_keep_the_connection(api: BridgeApi, opened: list[FakeSession]) -> None:
    cid = _create_without_vault(api)
    api.call("connections.open", {"id": cid, "password": SECRET})
    api.call("clients.list", {"id": cid})
    opened[0].error = DbAccessError(ErrorKind.PERMISSION_DENIED, "sem permissão")
    res = api.call("clients.list", {"id": cid})
    assert res["error"]["code"] == "permission_denied"
    assert live_connections().is_live(cid)


def test_a_session_closed_by_a_timeout_is_reopened(
    api: BridgeApi, opened: list[FakeSession]
) -> None:
    cid = _create_without_vault(api)
    api.call("connections.open", {"id": cid, "password": SECRET})
    api.call("clients.list", {"id": cid})
    opened[0].closed = True
    assert api.call("clients.list", {"id": cid})["ok"] is True
    assert len(opened) == 2
    assert opened[1].params.password == SECRET


def test_interventions_use_the_password_of_the_live_connection(
    api: BridgeApi, opened: list[FakeSession]
) -> None:
    cid = _create_without_vault(api)
    api.call("connections.set_safe_mode", {"id": cid, "enabled": False, "confirmed": True})
    api.call("connections.open", {"id": cid, "password": SECRET})
    texts = {"pt": "Teste", "en": "Test"}
    item = Intervention(
        "test.live", "postgresql", texts, texts, texts, "SELECT {n:int}", (Param("n", "int"),)
    )
    register(item)
    try:
        res = api.call(
            "interventions.run",
            {"id": cid, "intervention": item.id, "params": {"n": 1}, "confirmed": True},
        )
    finally:
        unregister(item.id)
    assert res["ok"] is True, res
    assert opened[-1].read_only is False
    assert opened[-1].params.password == SECRET


def test_editing_or_deleting_disconnects(api: BridgeApi, opened: list[FakeSession]) -> None:
    cid = _create_without_vault(api)
    api.call("connections.open", {"id": cid, "password": SECRET})
    api.call("connections.update", {"id": cid, "connection": {**FORM, "port": 5433}})
    assert not live_connections().is_live(cid)
    api.call("connections.open", {"id": cid, "password": SECRET})
    api.call("connections.delete", {"id": cid})
    assert live_connections().ids() == []


def test_reopen_closes_only_the_named_session() -> None:
    opened: list[Any] = []

    class _S:
        closed = False

        def close(self) -> None:
            self.closed = True

    def opener(password: str, read_only: bool, timeout_ms: int | None) -> Any:
        opened.append(_S())
        return opened[-1]

    live = LiveConnection(1, "p", opener)
    with live.reading():
        pass
    with live.using("editor", read_only=True):
        pass
    live.reopen()
    assert opened[0].closed is True
    assert opened[1].closed is False
    with live.reading() as session:
        assert session is opened[2]
