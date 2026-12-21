"""o texto inteiro das consultas que o MySQL só guarda cortado fica no arquivo local."""

from __future__ import annotations

import datetime as dt
from collections.abc import Iterator
from contextlib import contextmanager
from typing import Any

import pytest

from dbcheckup.bridge.api import BridgeApi
from dbcheckup.bridge.commands import connection_store
from dbcheckup.queries import FullTextStore
from dbcheckup.queries.fulltext import KEEP_TEXTS
from dbcheckup.storage import get_database
from test_queries import CUT_DIGEST, DIGEST, FULL_SQL, PROCESSLIST, RUNNING, _cut_row, my, read


def _connection(name: str = "My") -> int:
    record = connection_store().create(
        {"name": name, "engine": "mysql", "host": "h", "port": 3306, "username": "u"}
    )
    return int(record["id"])


def _running_session() -> Any:
    return my(
        **{
            DIGEST: [_cut_row(None)],
            RUNNING: [("d6", 41)],
            PROCESSLIST: [(41, FULL_SQL)],
        }
    )


def test_full_text_seen_once_is_saved_and_used_later() -> None:
    """o texto pego de uma sessão fica guardado e volta quando ninguém a roda."""
    texts = FullTextStore(get_database(), _connection())
    first = read(_running_session())
    assert texts.save(first["queries"]) == 1
    later = read(my(**{DIGEST: [_cut_row(None)]}), saved=texts.load())
    q = later["queries"][0]
    assert q["full_sql"] == FULL_SQL
    assert q["full_sql_source"] == "saved"
    assert q["full_sql_seen_at"]
    assert {"schema": "shop", "name": "cartoes"} in q["tables"]
    # e o filtro por tabela também acha a consulta com o texto guardado
    assert (
        read(my(**{DIGEST: [_cut_row(None)]}), saved=texts.load(), table="cartoes")["matched"] == 1
    )


def test_saved_text_of_another_query_is_not_used() -> None:
    """o texto guardado só vale se começa como o texto cortado de agora."""
    saved = {
        "d6": {"sql": "SELECT * FROM outra " + "x" * 2000, "seen_at": "2026-12-21T10:00:00+00:00"}
    }
    q = read(my(**{DIGEST: [_cut_row(None)]}), saved=saved)["queries"][0]
    assert q["full_sql"] is None
    assert q["truncated"] is True


def test_only_texts_from_the_server_are_saved_and_kept_per_connection() -> None:
    """guarda o texto da sessão e o exemplo inteiro, não o que já veio guardado, e
    some com a conexão."""
    cid = _connection()
    texts = FullTextStore(get_database(), cid)
    saved_q = {"digest": "x", "schema": "s", "full_sql": "SELECT 1", "full_sql_source": "saved"}
    no_digest = {
        "digest": None,
        "schema": "s",
        "full_sql": "SELECT 1",
        "full_sql_source": "running",
    }
    assert texts.save([saved_q, no_digest]) == 0  # type: ignore[list-item]
    sample = read(my(**{DIGEST: [_cut_row(FULL_SQL)]}))["queries"]
    assert texts.save(sample) == 1
    assert texts.load()["d6"]["sql"] == FULL_SQL
    assert FullTextStore(get_database(), _connection("Outra")).load() == {}
    connection_store().delete(cid)
    assert FullTextStore(get_database(), cid).load() == {}


def test_keeps_only_the_most_recent_texts() -> None:
    """guarda no máximo KEEP_TEXTS por conexão, saem os vistos há mais tempo."""
    texts = FullTextStore(get_database(), _connection())
    start = dt.datetime(2026, 12, 1, tzinfo=dt.UTC)
    for i in range(KEEP_TEXTS + 3):
        q = {
            "digest": f"d{i}",
            "schema": "",
            "full_sql": f"SELECT {i}",
            "full_sql_source": "running",
        }
        texts.save([q], now=start + dt.timedelta(minutes=i))  # type: ignore[list-item]
    kept = texts.load()
    assert len(kept) == KEEP_TEXTS
    assert "d0" not in kept
    assert f"d{KEEP_TEXTS + 2}" in kept


def test_bridge_saves_and_reuses_the_full_text(monkeypatch: pytest.MonkeyPatch) -> None:
    """queries.top guarda o texto pego agora e usa o guardado na próxima leitura."""
    cid = _connection()
    sessions = iter([_running_session(), my(**{DIGEST: [_cut_row(None)]})])

    @contextmanager
    def fake_session(_id: int, _password: str | None) -> Iterator[dict[str, Any]]:
        yield {"session": next(sessions)}

    monkeypatch.setattr("dbcheckup.bridge.commands._diagnostic_session", fake_session)
    api = BridgeApi()
    first = api.call("queries.top", {"id": cid})
    assert first["ok"], first
    assert first["result"]["queries"][0]["full_sql_source"] == "running"
    second = api.call("queries.top", {"id": cid})
    q = second["result"]["queries"][0]
    assert q["full_sql"] == FULL_SQL
    assert q["full_sql_source"] == "saved"
    assert q["sql"] == CUT_DIGEST
