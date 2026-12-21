"""Conexão ligada no ambiente de teste: abas sem senha, queda pelo banco e reinício."""

from __future__ import annotations

from dbcheckup.bridge.api import BridgeApi
from dbcheckup.dbaccess import ConnectionParams, open_session
from dbcheckup.live import live_connections
from testenv.settings import SampleDatabase


def _create(api: BridgeApi, db: SampleDatabase) -> int:
    form = {
        "name": "Teste",
        "engine": db.engine,
        "host": db.host,
        "port": db.port,
        "username": db.user,
        "database": db.database,
    }
    # senha não fica no cofre: só o Conectar a recebe
    res = api.call("connections.create", {"connection": form, "save_password": False})
    return int(res["result"]["id"])


def _kill(db: SampleDatabase, pid: int) -> None:
    session = open_session(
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
    try:
        if db.engine == "postgresql":
            session.fetch_all("SELECT pg_terminate_backend(%s)", (pid,))
        else:
            session.fetch_all(f"KILL {int(pid)}")
    finally:
        session.close()


def test_tabs_use_the_live_connection_and_survive_a_drop(any_db: SampleDatabase) -> None:
    api = BridgeApi()
    cid = _create(api, any_db)
    assert api.call("clients.list", {"id": cid})["error"]["code"] == "password_required"
    assert api.call("connections.open", {"id": cid, "password": any_db.password})["ok"] is True

    for command in ("clients.list", "inventory.tables_indexes", "logs.access", "diagnostics.run"):
        res = api.call(command, {"id": cid})
        assert res["ok"] is True, (command, res)
    live = live_connections().get(cid)
    assert live is not None
    pid = live.backend_pid
    assert pid is not None
    # a mesma sessão serve as abas: o pid não muda
    api.call("clients.list", {"id": cid})
    assert live.backend_pid == pid

    # o banco derruba a sessão do app; ela é trocada por outra com a senha em
    # memória, a tela é avisada para rodar de novo e a conexão segue ligada
    _kill(any_db, pid)
    res = api.call("clients.list", {"id": cid})
    assert res["ok"] is False
    assert res["error"]["code"] == "reconnected", res
    assert api.call("connections.live")["result"]["live"] == [cid]
    assert api.call("clients.list", {"id": cid})["ok"] is True
    assert live.backend_pid not in (None, pid)
    api.call("connections.close", {"id": cid})
    assert api.call("clients.list", {"id": cid})["error"]["code"] == "password_required"


def test_restart_starts_disconnected(any_db: SampleDatabase) -> None:
    api = BridgeApi()
    cid = _create(api, any_db)
    api.call("connections.open", {"id": cid, "password": any_db.password})
    assert api.call("logs.access", {"id": cid})["ok"] is True
    # fechar o app: o processo leva a memória junto
    live_connections().close_all()
    assert api.call("connections.live")["result"]["live"] == []
    assert api.call("logs.access", {"id": cid})["error"]["code"] == "password_required"
