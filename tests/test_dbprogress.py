"""Progresso real lido do banco durante intervenções e Executar."""

from __future__ import annotations

import time
from typing import Any

import pytest

from dbcheckup.bridge.api import BridgeApi
from dbcheckup.diagnostics import dbprogress, progress


class Fake:
    """Sessão de mentira: devolve linhas por trecho do SQL."""

    def __init__(self, answers: dict[str, list[tuple[Any, ...]]]) -> None:
        self.answers = answers
        self.queries: list[tuple[str, tuple[Any, ...]]] = []
        self.closed = False

    def fetch_all(self, sql: str, params: tuple[Any, ...] = ()) -> list[tuple[Any, ...]]:
        self.queries.append((sql, params))
        for key, rows in self.answers.items():
            if key in sql:
                return rows
        return []

    def close(self) -> None:
        self.closed = True


def test_percent_of_handles_unknown_totals() -> None:
    assert dbprogress.percent_of(50, 200) == 25
    assert dbprogress.percent_of(10, 0) is None
    assert dbprogress.percent_of(None, 10) is None
    assert dbprogress.percent_of(300, 200) == 100


def test_postgres_vacuum_progress_is_read_by_pid() -> None:
    """pg_stat_progress_vacuum vira fase, feito, total e %."""
    session = Fake({"pg_stat_progress_vacuum": [("scanning heap", 250, 1000)]})
    info = dbprogress.read_postgres(session, 4242)
    assert info == {
        "source": "pg_stat_progress_vacuum",
        "phase": "scanning heap",
        "done": 250,
        "total": 1000,
        "percent": 25,
        "unavailable": None,
    }
    assert session.queries[0][1] == (4242,)


def test_postgres_falls_through_views_and_returns_none_when_idle() -> None:
    """Sem operação em andamento não há progresso (nada de barra inventada)."""
    analyze = Fake({"pg_stat_progress_analyze": [("acquiring sample rows", 5, 10)]})
    info = dbprogress.read_postgres(analyze, 1)
    assert info is not None
    assert info["source"] == "pg_stat_progress_analyze"
    assert dbprogress.read_postgres(Fake({}), 1) is None


def test_mysql_stage_progress_and_stages_off() -> None:
    """Estágio do ALTER; consumidor desligado é avisado, não inventado."""
    on = Fake({"events_stages_current s": [("stage/innodb/alter table (merge sort)", 30, 120)]})
    info = dbprogress.read_mysql(on, 9)
    assert info is not None
    assert (info["phase"], info["percent"]) == ("innodb/alter table (merge sort)", 25)
    off = Fake({"setup_consumers": [("NO",)]})
    info = dbprogress.read_mysql(off, 9)
    assert info is not None
    assert info["unavailable"] == "stages_off"
    assert info["percent"] is None
    assert dbprogress.read_mysql(Fake({"setup_consumers": [("YES",)]}), 9) is None


def test_backend_id_per_engine() -> None:
    assert dbprogress.backend_id(Fake({"pg_backend_pid": [(77,)]}), "postgresql") == 77
    assert dbprogress.backend_id(Fake({"CONNECTION_ID": [(5,)]}), "mysql") == 5


def test_watch_updates_the_run_and_closes_its_session() -> None:
    """A leitura em segundo plano alimenta o progresso e fecha a sessão no fim."""
    session = Fake({"pg_stat_progress_vacuum": [("vacuuming heap", 5, 10)]})
    with progress.track("run-w") as run:
        assert run is not None
        with dbprogress.watch("postgresql", lambda: session, 1, interval=0.01):
            deadline = time.monotonic() + 2
            while run.db is None and time.monotonic() < deadline:
                time.sleep(0.01)
            assert run.db is not None
            assert run.db["percent"] == 50
    assert session.closed is True


def test_watch_does_nothing_without_a_tracked_run() -> None:
    opened: list[int] = []

    def opener() -> Fake:
        opened.append(1)
        return Fake({})

    with dbprogress.watch("postgresql", opener, 1, interval=0.01):
        pass
    assert opened == []


def test_watch_swallows_read_errors() -> None:
    class Broken(Fake):
        def fetch_all(self, sql: str, params: tuple[Any, ...] = ()) -> list[tuple[Any, ...]]:
            raise RuntimeError("sem permissão")

    with progress.track("run-b") as run:
        assert run is not None
        with dbprogress.watch("postgresql", lambda: Broken({}), 1, interval=0.01):
            time.sleep(0.05)
        assert run.db is None


def test_progress_info_carries_the_running_command() -> None:
    """O comando atual e a posição saem em progress.get; some quando termina."""
    api = BridgeApi()
    with progress.track("run-c") as run:
        assert run is not None
        run.begin_command("VACUUM public.orders", 2, 3)
        run.set_db({"percent": 40})
        info = api.call("progress.get", {"run_id": "run-c"})["result"]
        assert (info["command"], info["command_index"], info["command_total"]) == (
            "VACUUM public.orders",
            2,
            3,
        )
        assert info["db"] == {"percent": 40}
    done = api.call("progress.get", {"run_id": "run-c"})["result"]
    assert done["command"] is None
    assert done["db"] is None


@pytest.mark.parametrize("engine", ["postgresql", "mysql"])
def test_unknown_engine_reader_is_selected(engine: str) -> None:
    session = Fake({})
    assert dbprogress.read(session, engine, 1) is None
