"""Consulta do rastro de auditoria com dados de auditoria simulados."""

from __future__ import annotations

import datetime as dt
from typing import Any

import pytest

from dbcheckup.audit import trail
from dbcheckup.bridge.api import BridgeApi
from dbcheckup.dbaccess import DbAccessError, ErrorKind

UTC = dt.UTC


class FakeSession:
    """Responde à checagem da tabela e à busca; guarda o SQL e os parâmetros recebidos."""

    def __init__(self, rows: list[tuple[Any, ...]], exists: bool = True) -> None:
        self.rows = rows
        self.exists = exists
        self.calls: list[tuple[str, tuple[Any, ...]]] = []
        self.error: DbAccessError | None = None

    def fetch_all(self, sql: str, params: tuple[Any, ...] = ()) -> list[tuple[Any, ...]]:
        self.calls.append((sql, params))
        if "information_schema.tables" in sql:
            return [(1 if self.exists else 0,)]
        if self.error is not None:
            raise self.error
        return self.rows


def row(  # noqa: PLR0913, PLR0917
    rid: int,
    at: dt.datetime,
    user: str = "maria",
    table: str = "pedidos",
    action: str = "UPDATE",
    before: str | dict[str, Any] | None = '{"id": 1, "total": 10}',
    after: str | None = '{"id": 1, "total": 12}',
    result: str = "ok",
) -> tuple[Any, ...]:
    return (rid, at, user, "10.0.0.5", "app-web", "public", table, action, before, after, result, 1)


@pytest.fixture(autouse=True)
def no_access_log(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(
        trail,
        "read_access_log",
        lambda _s: {
            "engine": "postgresql",
            "enabled": False,
            "readable": False,
            "reason": "logging_off",
            "entries": [],
        },
    )


def run(session: FakeSession, query: dict[str, Any], engine: str = "postgresql") -> Any:
    return trail.search(session, engine, query)  # type: ignore[arg-type]


def test_times_use_sao_paulo_with_milliseconds() -> None:
    """O filtro entra em America/Sao_Paulo; o evento sai nos dois fusos, em ms."""
    assert trail.parse_moment("2026-12-17T14:30:00.123") == dt.datetime(
        2026, 12, 17, 17, 30, 0, 123000, tzinfo=UTC
    )
    assert trail.parse_moment("2026-12-17T14:30:00+00:00") == dt.datetime(
        2026, 12, 17, 14, 30, tzinfo=UTC
    )
    session = FakeSession([row(1, dt.datetime(2026, 12, 17, 17, 30, 1, 456000, tzinfo=UTC))])
    event = run(session, {})["events"][0]
    assert event["at"] == "2026-12-17T17:30:01.456+00:00"
    assert event["at_local"] == "2026-12-17 14:30:01.456"


def test_mysql_trail_times_are_utc_without_zone() -> None:
    session = FakeSession([row(1, dt.datetime(2026, 12, 17, 17, 30, 1, 456000))])
    event = run(session, {}, "mysql")["events"][0]
    assert event["at_local"] == "2026-12-17 14:30:01.456"


def test_filters_by_user_period_object_action_and_result_become_parameters() -> None:
    """Usuário, período, objeto, ação e resultado viram parâmetros do SELECT."""
    session = FakeSession([])
    run(
        session,
        {
            "user": "mar_ia",
            "start": "2026-12-17T14:00:00",
            "end": "2026-12-17T15:00:00.999",
            "object": "public.ped",
            "action": "DELETE",
            "result": "error",
        },
    )
    sql, params = session.calls[-1]
    for fragment in (
        "nm_usuario",
        "nm_esquema",
        "tp_acao = %s",
        "st_resultado <> 'ok'",
        ">= %s",
        "<= %s",
    ):
        assert fragment in sql
    assert "mar_ia" not in sql
    assert params[0] == "%mar\\_ia%"
    assert params[1] == "%public.ped%"
    assert params[2] == "DELETE"
    assert params[3] == dt.datetime(2026, 12, 17, 17, 0, tzinfo=UTC)
    assert params[4] == dt.datetime(2026, 12, 17, 18, 0, 0, 999999, tzinfo=UTC)
    assert params[-1] == trail.DEFAULT_LIMIT + 1


def test_mysql_period_is_sent_as_naive_utc() -> None:
    session = FakeSession([])
    run(session, {"start": "2026-12-17T14:00:00"}, "mysql")
    assert session.calls[-1][1][0] == dt.datetime(2026, 12, 17, 17, 0)
    assert "CONCAT" not in session.calls[-1][0]
    run(session, {"object": "x"}, "mysql")
    assert "CONCAT(nm_esquema" in session.calls[-1][0]


def test_event_detail_has_before_after_and_the_changed_columns() -> None:
    """O detalhe traz antes e depois (JSON) e destaca o que mudou."""
    session = FakeSession(
        [
            row(3, dt.datetime(2026, 12, 17, 18, tzinfo=UTC)),
            row(
                2,
                dt.datetime(2026, 12, 17, 17, tzinfo=UTC),
                action="INSERT",
                before=None,
                after='{"id": 2}',
            ),
            row(
                1,
                dt.datetime(2026, 12, 17, 16, tzinfo=UTC),
                action="DELETE",
                before='{"id": 1}',
                after=None,
            ),
        ]
    )
    events = run(session, {})["events"]
    assert [e["action"] for e in events] == ["UPDATE", "INSERT", "DELETE"]
    update, insert, delete = events
    assert update["before"] == {"id": 1, "total": 10}
    assert update["after"] == {"id": 1, "total": 12}
    assert update["changed"] == ["total"]
    assert insert["before"] is None
    assert insert["after"] == {"id": 2}
    assert delete["after"] is None
    assert update["object"] == "public.pedidos"
    assert update["key"] == "trail:3"


def test_mysql_returns_json_already_parsed_or_as_text() -> None:
    session = FakeSession(
        [row(1, dt.datetime(2026, 12, 17, 17), before={"a": 1}, after='{"a": 2}')]
    )
    event = run(session, {}, "mysql")["events"][0]
    assert event["before"] == {"a": 1}
    assert event["changed"] == ["a"]


def test_limit_cuts_and_flags_truncated() -> None:
    rows = [row(i, dt.datetime(2026, 12, 17, 12, i, tzinfo=UTC)) for i in range(5)]
    result = run(FakeSession(rows), {"limit": 3})
    assert len(result["events"]) == 3
    assert result["truncated"] is True
    assert run(FakeSession(rows[:2]), {"limit": 3})["truncated"] is False
    assert run(FakeSession([]), {"limit": 99999})["limit"] == trail.MAX_LIMIT


def test_missing_trail_table_is_reported_not_an_error() -> None:
    result = run(FakeSession([], exists=False), {})
    assert result["trail_exists"] is False
    assert result["trail_error"] is None
    assert result["events"] == []


def test_unreadable_trail_reports_the_database_error() -> None:
    session = FakeSession([])
    session.error = DbAccessError(ErrorKind.QUERY_FAILED, "permission denied for table")
    result = run(session, {})
    assert result["trail_exists"] is True
    assert result["trail_error"] == "permission denied for table"


def test_server_log_entries_are_merged_and_filtered(monkeypatch: pytest.MonkeyPatch) -> None:
    """Lê também os logs do servidor; falha de login conta como erro."""

    def entry(at: str, event: str, user: str) -> dict[str, str]:
        return {
            "at": at,
            "event": event,
            "user": user,
            "client": "10.0.0.9",
            "database": "shop",
            "application": "psql",
            "pid": "7",
        }

    log = {
        "engine": "postgresql",
        "enabled": True,
        "readable": True,
        "reason": None,
        "entries": [
            entry("2026-12-17T17:00:00.000+00:00", "connect", "maria"),
            entry("2026-12-17T19:00:00.000+00:00", "auth_failed", "joao"),
            entry("sem fuso", "connect", "maria"),
        ],
    }
    monkeypatch.setattr(trail, "read_access_log", lambda _s: log)
    session = FakeSession([row(1, dt.datetime(2026, 12, 17, 18, tzinfo=UTC))])
    result = run(session, {})
    assert [e["source"] for e in result["events"]] == ["log", "trail", "log"]
    assert result["log"] == {"enabled": True, "readable": True, "reason": None}
    failed = run(session, {"result": "error", "source": "log"})["events"]
    assert [(e["user"], e["result"]) for e in failed] == [("joao", "error")]
    # filtro de objeto ou de ação de linha deixa o log de acesso de fora
    assert run(session, {"object": "pedidos"})["log"] is None
    assert run(session, {"action": "UPDATE"})["log"] is None
    only_log = run(session, {"action": "connect"})
    assert [e["source"] for e in only_log["events"]] == ["log"]
    assert only_log["trail_exists"] is False


@pytest.mark.parametrize(
    "query",
    [
        {"start": "ontem"},
        {"start": "2026-12-18T00:00:00", "end": "2026-12-17T00:00:00"},
        {"action": "DROP"},
        {"result": "talvez"},
        {"source": "x"},
        {"limit": 0},
        {"user": 5},
    ],
)
def test_invalid_filters_are_refused(query: dict[str, Any]) -> None:
    with pytest.raises(trail.QueryError):
        trail.validate(query)


def test_bridge_refuses_a_bad_filter_before_connecting() -> None:
    res = BridgeApi().call("audit.trail_search", {"id": 1, "query": {"action": "DROP"}})
    assert res["ok"] is False


def test_csv_export_keeps_local_time_and_json() -> None:
    """A exportação traz o que a tela mostra, em CSV que o Excel abre."""
    session = FakeSession(
        [row(1, dt.datetime(2026, 12, 17, 17, 30, 1, 456000, tzinfo=UTC), user='zé; "x"')]
    )
    events = run(session, {})["events"]
    text = trail.to_csv(events)
    assert text.startswith("\ufeffat,source,user,host")
    lines = text.splitlines()
    assert lines[1].startswith(
        '2026-12-17 14:30:01.456,trail,"zé; ""x""",10.0.0.5,app-web,public.pedidos,UPDATE,ok,1,'
    )
    assert '""total"": 12' in lines[1]
    assert (
        trail.filename(dt.datetime(2026, 12, 17, 17, 30, tzinfo=UTC))
        == "rastro-auditoria-20261217-143000.csv"
    )
