"""Servidor: limites, uso e pico de conexões com sessão simulada, relatório e ponte."""

from __future__ import annotations

import datetime as dt
from typing import Any

import pytest

from dbcheckup.bridge.api import BridgeApi
from dbcheckup.bridge.commands import connection_store
from dbcheckup.dbaccess import (
    DbAccessError,
    ErrorKind,
    QueryResult,
    ServerVersion,
    parse_mysql_version,
    parse_postgres_version,
)
from dbcheckup.report import ReportInput, build_report
from dbcheckup.sampling import SampleStore
from dbcheckup.server import (
    LocalPeak,
    NotReadOnlyError,
    ServerInfo,
    ServerLimit,
    read_server,
    read_session_limits,
)
from dbcheckup.storage import get_database


class ScriptedSession:
    def __init__(
        self,
        answers: dict[str, list[tuple[Any, ...]] | Exception],
        *,
        version: ServerVersion,
        read_only: bool = True,
    ) -> None:
        self.answers = answers
        self._version = version
        self._read_only = read_only
        self.closed = False
        self.calls: list[tuple[str, tuple[Any, ...]]] = []

    @property
    def server_version(self) -> ServerVersion:
        return self._version

    @property
    def read_only(self) -> bool:
        return self._read_only

    def fetch_all(self, sql: str, params: tuple[Any, ...] = ()) -> list[tuple[Any, ...]]:
        self.calls.append((sql, params))
        for key, answer in self.answers.items():
            if key in sql:
                if isinstance(answer, Exception):
                    raise answer
                return answer
        raise DbAccessError(ErrorKind.QUERY_FAILED, f"sem resposta para: {sql[:60]}")

    def query(self, sql: str, params: tuple[Any, ...] = ()) -> QueryResult:
        return QueryResult([], self.fetch_all(sql, params))

    def close(self) -> None:
        self.closed = True


def pg_setting(
    name: str,
    value: str,
    *,
    context: str = "user",
    pending: bool = False,
    source: str = "configuration file",
) -> tuple[Any, ...]:
    return (name, value, context, pending, source, "0")


PG_SETTINGS = [
    pg_setting("idle_session_timeout", "0"),
    pg_setting("idle_in_transaction_session_timeout", "0"),
    pg_setting("statement_timeout", "30000"),
    pg_setting("lock_timeout", "0"),
    pg_setting("tcp_keepalives_idle", "0"),
    pg_setting("tcp_keepalives_interval", "0"),
    pg_setting("tcp_keepalives_count", "0"),
    pg_setting("max_connections", "100", context="postmaster", pending=True),
    pg_setting("superuser_reserved_connections", "3", context="postmaster"),
]


def pg_session(**change: list[tuple[Any, ...]] | Exception) -> ScriptedSession:
    answers: dict[str, list[tuple[Any, ...]] | Exception] = {
        "pg_settings": PG_SETTINGS,
        "pg_stat_activity": [(85,)],
        "pg_db_role_setting": [
            ("app", "", "statement_timeout=5000"),
            ("", "shop", "lock_timeout=2000"),
            ("app", "shop", "work_mem=64MB"),
        ],
    }
    answers.update(change)
    return ScriptedSession(answers, version=parse_postgres_version(170012))


MY_VARIABLES = [
    ("wait_timeout", "28800"),
    ("interactive_timeout", "172800"),
    ("max_execution_time", "0"),
    ("net_read_timeout", "30"),
    ("net_write_timeout", "60"),
    ("lock_wait_timeout", "31536000"),
    ("innodb_lock_wait_timeout", "50"),
    ("max_connections", "151"),
    ("max_user_connections", "0"),
]
MY_STATUS = [
    ("Threads_connected", "12"),
    ("Max_used_connections", "98"),
    ("Max_used_connections_time", "2026-12-10 09:30:00"),
    ("Uptime", "86400"),
]


def my_session(**change: list[tuple[Any, ...]] | Exception) -> ScriptedSession:
    answers: dict[str, list[tuple[Any, ...]] | Exception] = {
        "SHOW GLOBAL VARIABLES": MY_VARIABLES,
        "SHOW GLOBAL STATUS": MY_STATUS,
        "UNIX_TIMESTAMP": [(1796895000,)],
        "mysql.user": [("etl", "%", 5, 0, 0, 0), ("ro", "10.%", 0, 0, 1000, 0)],
    }
    answers.update(change)
    return ScriptedSession(answers, version=parse_mysql_version("8.4.13"))


def limit(info: ServerInfo, name: str) -> ServerLimit:
    return next(lim for lim in info["limits"] if lim["name"] == name)


def test_postgres_limits_with_units_and_risks() -> None:
    info = read_server(pg_session())
    assert [lim["name"] for lim in info["limits"]][:3] == [
        "idle_session_timeout",
        "idle_in_transaction_session_timeout",
        "statement_timeout",
    ]
    idle = limit(info, "idle_in_transaction_session_timeout")
    assert (idle["unlimited"], idle["risk"], idle["unit"]) == (
        True,
        "idle_in_transaction_unlimited",
        "ms",
    )
    assert limit(info, "idle_session_timeout")["risk"] == "idle_unlimited"
    statement = limit(info, "statement_timeout")
    assert (statement["value"], statement["unlimited"], statement["risk"]) == (30000, False, None)
    # keepalive 0 = padrão do sistema, não "sem limite"
    assert limit(info, "tcp_keepalives_idle")["unlimited"] is False
    maximum = limit(info, "max_connections")
    assert (maximum["needs_restart"], maximum["pending_restart"]) == (True, True)
    assert maximum["when"]["pt"]
    assert maximum["when"]["en"]


def test_postgres_older_version_skips_missing_parameters() -> None:
    older = [row for row in PG_SETTINGS if row[0] != "idle_session_timeout"]
    info = read_server(pg_session(pg_settings=older))
    assert "idle_session_timeout" not in [lim["name"] for lim in info["limits"]]


def test_postgres_usage_and_peak_from_local_history() -> None:
    peak: LocalPeak = {
        "peak": 91,
        "at": "2026-12-12T10:00:00+00:00",
        "since": "2026-12-01T00:00:00+00:00",
    }
    info = read_server(pg_session(), local_peak=peak, warn_percent=80)
    usage = info["connections"]
    assert (usage["max"], usage["current"], usage["percent"]) == (100, 85, 85.0)
    assert usage["near_limit"] is True
    assert usage["reserved"] == 3
    assert (usage["peak"], usage["peak_source"], usage["peak_since"]) == (
        91,
        "history",
        "2026-12-01T00:00:00+00:00",
    )
    # o uso de agora pode passar do pico guardado
    higher = read_server(pg_session(pg_stat_activity=[(95,)]), local_peak=peak)
    assert higher["connections"]["peak"] == 95


def test_postgres_without_history_says_why() -> None:
    usage = read_server(pg_session())["connections"]
    assert (usage["peak"], usage["peak_source"], usage["peak_note"]) == (None, "none", "no_history")


def test_postgres_overrides_by_role_and_database() -> None:
    overrides = read_server(pg_session())["overrides"]
    assert [(o["scope"], o["role"], o["database"], o["name"], o["value"]) for o in overrides] == [
        ("role", "app", "", "statement_timeout", "5000"),
        ("database", "", "shop", "lock_timeout", "2000"),
    ]  # work_mem não é um dos limites


def test_mysql_limits_usage_and_server_peak() -> None:
    info = read_server(my_session(), warn_percent=80)
    names = [lim["name"] for lim in info["limits"]]
    assert "max_user_connections" not in names
    assert limit(info, "max_execution_time")["unlimited"] is True
    assert limit(info, "interactive_timeout")["risk"] == "long_idle"
    assert limit(info, "wait_timeout")["risk"] is None
    assert limit(info, "max_connections")["needs_restart"] is False
    usage = info["connections"]
    assert (usage["max"], usage["current"], usage["near_limit"]) == (151, 12, False)
    assert (usage["peak"], usage["peak_source"]) == (98, "server")
    assert usage["peak_at"] == "2026-12-10T09:30:00+00:00"
    assert usage["peak_since"] is not None
    started = dt.datetime.fromisoformat(usage["peak_since"])
    assert abs((dt.datetime.now(dt.UTC) - started - dt.timedelta(days=1)).total_seconds()) < 60
    assert info["started_at"] == usage["peak_since"]
    assert usage["per_user_max"] == 0


def test_mysql_account_limits_and_missing_permission() -> None:
    info = read_server(my_session())
    assert info["overrides_readable"] is True
    assert [(o["role"], o["name"], o["value"]) for o in info["overrides"]] == [
        ("etl@%", "max_user_connections", "5"),
        ("ro@10.%", "max_questions", "1000"),
    ]
    denied = DbAccessError(ErrorKind.PERMISSION_DENIED, "SELECT command denied")
    info = read_server(my_session(**{"mysql.user": denied}))
    assert (info["overrides"], info["overrides_readable"]) == ([], False)
    broken = DbAccessError(ErrorKind.TIMEOUT, "slow")
    with pytest.raises(DbAccessError):
        read_server(my_session(**{"mysql.user": broken}))


def test_refuses_session_that_can_write() -> None:
    session = pg_session()
    session._read_only = False
    with pytest.raises(NotReadOnlyError):
        read_server(session)


def test_peak_sessions_from_samples() -> None:
    db = get_database()
    record = connection_store().create(
        {
            "name": "PG",
            "engine": "postgresql",
            "host": "h",
            "port": 5432,
            "username": "u",
            "database": "shop",
        }
    )
    samples = SampleStore(db)
    assert samples.peak_sessions(record["id"]) is None

    def sessions(n: int) -> list[Any]:
        return [
            {
                "pid": i,
                "user": "u",
                "application": "",
                "client": "1.1.1.1:1",
                "database": "shop",
                "state": "idle",
                "state_seconds": 1,
                "query_seconds": None,
                "xact_seconds": None,
                "query": "",
                "trx_rows_modified": None,
                "trx_rows_locked": None,
                "trx_tables_locked": None,
            }
            for i in range(n)
        ]

    t0 = dt.datetime(2026, 12, 1, tzinfo=dt.UTC)
    samples.record(record["id"], t0, sessions(3))
    samples.record(record["id"], t0 + dt.timedelta(minutes=1), sessions(7))
    samples.record(record["id"], t0 + dt.timedelta(minutes=2), sessions(5))
    assert samples.peak_sessions(record["id"]) == (
        7,
        "2026-12-01T00:01:00+00:00",
        "2026-12-01T00:00:00+00:00",
    )


# --- Relatório e ponte -----------------------------------------------------------------------

CONN = {
    "id": 1,
    "name": "PG",
    "engine": "postgresql",
    "host": "h",
    "port": 5432,
    "username": "u",
    "database": "shop",
    "server_version": "17.12",
}


@pytest.mark.parametrize("language", ["pt", "en"])
def test_report_lists_limits_with_when_and_peak(language: str) -> None:
    peak: LocalPeak = {
        "peak": 91,
        "at": "2026-12-12T10:00:00+00:00",
        "since": "2026-12-01T00:00:00+00:00",
    }
    out = build_report(
        ReportInput(
            tab="server",
            language=language,
            generated_at="2026-12-16T12:00:00+00:00",
            connection=CONN,
            result={"server": read_server(pg_session(), local_peak=peak)},
        )
    )
    md = out["markdown"]
    assert "idle_in_transaction_session_timeout" in md
    assert "statement_timeout" in md
    assert "30 s" in md
    assert ("sem limite" if language == "pt" else "no limit") in md
    assert ("sessão parada com transação aberta" if language == "pt" else "open transaction") in md
    assert "91" in md
    assert "statement_timeout" in md
    assert "achado(s)" not in md
    assert "finding(s)" not in md


def test_report_mysql_account_limits() -> None:
    out = build_report(
        ReportInput(
            tab="server",
            language="pt",
            generated_at="2026-12-16T12:00:00+00:00",
            connection={**CONN, "engine": "mysql"},
            result={"server": read_server(my_session())},
        )
    )
    assert "etl@%" in out["markdown"]
    assert "max_user_connections" in out["markdown"]
    assert "SELECT" in out["markdown"]  # max_execution_time vale só para SELECT


def test_bridge_server_info_uses_a_read_only_session(monkeypatch: pytest.MonkeyPatch) -> None:
    session = pg_session()
    opened: list[Any] = []

    def fake_open(params: Any) -> ScriptedSession:
        opened.append(params)
        return session

    monkeypatch.setattr("dbcheckup.bridge.commands.open_session", fake_open)
    api = BridgeApi()
    form = {k: CONN[k] for k in ("name", "engine", "host", "port", "username", "database")}
    cid = api.call("connections.create", {"connection": form, "password": "p"})["result"]["id"]
    res = api.call("server.info", {"id": cid})
    assert res["ok"] is True, res
    assert opened[0].read_only is True
    assert session.closed
    assert res["result"]["server"]["connections"]["warn_percent"] == 80
    assert res["result"]["server"]["connections"]["peak_source"] == "none"
    # o limite de aviso vem de Configurações
    api.call("limits.set", {"id": "connections_warn_pct", "value": 90})
    res = api.call("server.info", {"id": cid})
    assert res["result"]["server"]["connections"]["warn_percent"] == 90
    assert res["result"]["server"]["connections"]["near_limit"] is False
    report = api.call("report.build", {"id": cid, "tab": "server"})
    assert report["ok"] is True, report
    assert "statement_timeout" in report["result"]["markdown"]


def test_postgres_marks_a_value_that_is_the_apps_own_session() -> None:
    settings = [
        pg_setting("statement_timeout", "15000", source="client"),
        pg_setting("lock_timeout", "0"),
    ]
    info = read_server(pg_session(pg_settings=settings))
    assert limit(info, "statement_timeout")["session_override"] is True
    assert limit(info, "lock_timeout")["session_override"] is False


def test_postgres_reads_the_servers_value_from_the_view_without_the_apps_timeout() -> None:
    own = pg_session(pg_settings=[pg_setting("statement_timeout", "15000", source="client")])
    server_view = pg_session(pg_settings=[pg_setting("statement_timeout", "60000")])
    info = read_server(own, server_view=server_view)
    assert limit(info, "statement_timeout")["value"] == 60000
    assert limit(info, "statement_timeout")["session_override"] is False
    # só os limites vêm da sessão do servidor; o uso e o pico vêm da sessão de leitura
    assert not any("pg_stat_activity" in sql for sql, _ in server_view.calls)


def test_session_limits_for_the_duration_filter() -> None:
    """A referência de cada estado vem do limite do servidor, em segundos."""
    pg = read_session_limits(pg_session())
    assert pg["active"] == {"name": "statement_timeout", "seconds": 30.0}
    # 0 no PostgreSQL = sem limite
    assert pg["idle"] == {"name": "idle_session_timeout", "seconds": None}
    assert pg["idle_in_transaction"] == {
        "name": "idle_in_transaction_session_timeout",
        "seconds": None,
    }
    my = read_session_limits(my_session())
    assert my["idle"] == {"name": "wait_timeout", "seconds": 28800.0}
    assert my["idle_in_transaction"] == {"name": "wait_timeout", "seconds": 28800.0}
    assert my["active"] == {"name": "max_execution_time", "seconds": None}
