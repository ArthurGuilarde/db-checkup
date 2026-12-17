"""Usuários e atividade: comparação de leituras, estados, log de erros e relatório."""

from __future__ import annotations

import datetime as dt
from typing import Any

import pytest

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
from dbcheckup.server import NotReadOnlyError
from dbcheckup.server.errorlog import abort_reason, parse_mysql_entry, read_error_log
from dbcheckup.server.users import Reading, UserSnapshots, classify, last_growth, read_users
from dbcheckup.storage import get_database

NOW = dt.datetime(2026, 12, 16, 12, 0, tzinfo=dt.UTC)
DAY = dt.timedelta(days=1)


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
        pass


def snapshots() -> UserSnapshots:
    record = connection_store().create(
        {
            "name": "MY",
            "engine": "mysql",
            "host": "h",
            "port": 3306,
            "username": "u",
            "database": "shop",
        }
    )
    return UserSnapshots(get_database(), record["id"])


def mysql_session(
    *,
    started_days_ago: int = 200,
    accounts: list[tuple[Any, ...]] | None = None,
    statements: list[tuple[Any, ...]] | None = None,
) -> ScriptedSession:
    started = int(NOW.timestamp()) - started_days_ago * 86400
    return ScriptedSession(
        {
            "@@performance_schema": [(1,)],
            "global_status": [(int(NOW.timestamp()), int(NOW.timestamp()) - started)],
            "performance_schema.accounts": accounts or [],
            "events_statements_summary_by_account": statements or [],
            "mysql.user": [("app", "%"), ("ghost", "10.%"), ("ghost", "localhost")],
        },
        version=parse_mysql_version("8.4.13"),
    )


def by_user(result: Any) -> dict[str, Any]:
    return {u["user"]: u for u in result["users"]}


# --- classify / comparação -------------------------------------------------------------------


def kw(**over: Any) -> dict[str, Any]:
    base: dict[str, Any] = {
        "now": NOW,
        "limit_days": 60,
        "counters": (0, 0),
        "connected_now": 0,
        "grew_at": None,
        "history_seen": None,
        "counted_since": NOW - 200 * DAY,
        "observed_since": None,
    }
    return base | over


def test_classify_connected_is_active() -> None:
    assert classify(**kw(connected_now=2))[0] == "active"


def test_classify_unused_since_old_start_is_inactive() -> None:
    """Sem uso desde o início do servidor, que é mais antigo que o limite."""
    assert classify(**kw())[0] == "inactive"


def test_classify_unused_since_recent_restart_is_unknown() -> None:
    """Dados insuficientes quando o servidor reiniciou há menos que o limite."""
    assert classify(**kw(counted_since=NOW - 10 * DAY))[0] == "unknown"


def test_classify_used_but_cannot_prove_when_is_idle() -> None:
    state, last, source = classify(**kw(counters=(50, 3)))
    assert (state, last, source) == ("idle", None, None)


def test_classify_used_after_recent_start_is_active() -> None:
    state, _, source = classify(**kw(counters=(5, 1), counted_since=NOW - 10 * DAY))
    assert (state, source) == ("active", "counters")


def test_classify_growth_inside_limit_is_active() -> None:
    state, last, source = classify(**kw(counters=(50, 3), grew_at=NOW - 5 * DAY))
    assert (state, last, source) == ("active", NOW - 5 * DAY, "snapshots")


def test_classify_old_growth_with_covering_snapshots_is_inactive() -> None:
    state, _, _ = classify(
        **kw(counters=(50, 3), grew_at=NOW - 90 * DAY, observed_since=NOW - 120 * DAY)
    )
    assert state == "inactive"


def test_last_growth_compares_readings_and_handles_restart() -> None:
    old = Reading(NOW - 30 * DAY, 0, {"app": (10, 2)})
    mid = Reading(NOW - 20 * DAY, 0, {"app": (10, 2)})
    now = Reading(NOW, 0, {"app": (14, 2)})
    assert last_growth("app", [old, mid], now) == NOW
    same = Reading(NOW, 0, {"app": (10, 2)})
    assert last_growth("app", [old, mid], same) is None
    # contador menor que o anterior: o servidor reiniciou e a conta foi usada depois
    restarted = Reading(NOW, 0, {"app": (3, 1)})
    assert last_growth("app", [old, mid], restarted) == NOW


# --- MySQL ---------------------------------------------------------------------------------------


def test_mysql_users_with_counters_and_never_seen() -> None:
    session = mysql_session(
        accounts=[("app", "10.0.0.1", 2, 40), ("app", "10.0.0.2", 0, 5)],
        statements=[("app", 900)],
    )
    result = read_users(session, snapshots(), now=NOW)  # type: ignore[arg-type]
    users = by_user(result)
    assert result["source"] == "performance_schema"
    assert users["app"]["state"] == "active"
    assert users["app"]["interactions"] == 900
    assert users["app"]["connections"] == 45
    assert users["app"]["hosts"] == ["10.0.0.1", "10.0.0.2"]
    assert users["ghost"]["never_seen"] is True
    assert users["ghost"]["state"] == "inactive"
    assert users["ghost"]["registered"] is True
    assert users["ghost"]["account_hosts"] == ["10.%", "localhost"]
    assert result["counts"]["inactive"] == 1
    assert "few_data" not in result["warnings"]


def test_mysql_recent_restart_says_not_enough_data() -> None:
    result = read_users(mysql_session(started_days_ago=3), snapshots(), now=NOW)  # type: ignore[arg-type]
    assert by_user(result)["ghost"]["state"] == "unknown"
    assert "few_data" in result["warnings"]


def test_mysql_snapshots_prove_recent_use() -> None:
    """Contador que subiu entre duas leituras guardadas."""
    store = snapshots()
    first = mysql_session(accounts=[("app", "h", 0, 5)], statements=[("app", 100)])
    read_users(first, store, now=NOW - 10 * DAY)  # type: ignore[arg-type]
    second = mysql_session(accounts=[("app", "h", 0, 6)], statements=[("app", 130)])
    result = read_users(second, store, now=NOW)  # type: ignore[arg-type]
    app = by_user(result)["app"]
    assert (app["state"], app["last_active_source"]) == ("active", "snapshots")
    assert app["last_active_at"] == NOW.isoformat(timespec="seconds")


def test_snapshots_keep_only_counts_and_hourly() -> None:
    """Só números por usuário; uma leitura por hora."""
    store = snapshots()
    session = mysql_session(accounts=[("app", "h", 0, 5)], statements=[("app", 100)])
    read_users(session, store, now=NOW)  # type: ignore[arg-type]
    read_users(session, store, now=NOW + dt.timedelta(minutes=10))  # type: ignore[arg-type]
    assert len(store.load()) == 1
    read_users(session, store, now=NOW + dt.timedelta(hours=2))  # type: ignore[arg-type]
    assert len(store.load()) == 2
    db = get_database()
    columns = {r["name"] for r in db.query("PRAGMA table_info(user_counters)")}
    assert columns == {"snapshot_id", "user_name", "statements", "connections"}


def test_mysql_perf_schema_off_falls_back_to_history() -> None:
    session = ScriptedSession(
        {"@@performance_schema": [(0,)]}, version=parse_mysql_version("8.4.13")
    )
    seen = {"app": (NOW - 90 * DAY, NOW - 3 * DAY)}
    result = read_users(session, snapshots(), history_seen=seen, now=NOW)  # type: ignore[arg-type]
    assert "perf_schema_off" in result["warnings"]
    app = by_user(result)["app"]
    assert (app["state"], app["last_active_source"]) == ("active", "history")
    assert app["interactions"] is None


def test_mysql_permission_denied_on_counters_warns() -> None:
    session = mysql_session()
    session.answers["performance_schema.accounts"] = DbAccessError(
        ErrorKind.PERMISSION_DENIED, "negado"
    )
    result = read_users(session, snapshots(), now=NOW)  # type: ignore[arg-type]
    assert "counters_unreadable" in result["warnings"]


def test_read_users_needs_read_only_session() -> None:
    session = mysql_session()
    session._read_only = False
    with pytest.raises(NotReadOnlyError):
        read_users(session, snapshots(), now=NOW)  # type: ignore[arg-type]


# --- PostgreSQL ----------------------------------------------------------------------------------


def pg_session(**change: list[tuple[Any, ...]] | Exception) -> ScriptedSession:
    answers: dict[str, list[tuple[Any, ...]] | Exception] = {
        "pg_stat_activity": [("app", 3)],
        "rolcanlogin": [("app",), ("ghost",)],
        "pg_extension": [(1,)],
        "FROM pg_stat_statements s": [("app", 5000, 2)],
        "pg_read_all_stats": [(True,)],
        "pg_stat_statements_info": [(NOW - 100 * DAY,)],
    }
    answers.update(change)
    return ScriptedSession(answers, version=parse_postgres_version(170012))


def test_postgres_counters_per_role() -> None:
    result = read_users(pg_session(), snapshots(), now=NOW)  # type: ignore[arg-type]
    users = by_user(result)
    assert result["source"] == "pg_stat_statements"
    assert users["app"]["interactions"] == 5000
    assert users["app"]["databases"] == 2
    assert users["ghost"]["never_seen"] is True
    assert users["ghost"]["state"] == "inactive"
    assert result["warnings"] == []


def test_postgres_without_extension_uses_history_and_says_how() -> None:
    """Sem a extensão, histórico local e aviso de como ligar."""
    session = pg_session(
        pg_extension=[],
        shared_preload_libraries=[("",)],
    )
    seen = {"app": (NOW - 90 * DAY, NOW - 2 * DAY)}
    result = read_users(session, snapshots(), history_seen=seen, now=NOW)  # type: ignore[arg-type]
    assert result["source"] == "history"
    assert {"no_counters", "pgss_not_loaded"} <= set(result["warnings"])
    assert "shared_preload_libraries" in (result["howto"] or "")
    assert by_user(result)["app"]["last_active_source"] in ("connected", "history")


def test_postgres_partial_view_warns() -> None:
    result = read_users(pg_session(pg_read_all_stats=[(False,)]), snapshots(), now=NOW)  # type: ignore[arg-type]
    assert "pgss_partial" in result["warnings"]


# --- Log de erros ------------------------------------------------------------------------------

# linha no formato real do MySQL 8, com dados inventados
ABORTED = (
    "Aborted connection 4242 to db: 'shop_dev' user: 'app_user' host: '192.0.2.10' "
    "(Got an error writing communication packets)"
)


def test_parse_aborted_connection_line() -> None:
    entry = parse_mysql_entry((1796900000, 4242, "Note", "MY-010914", "Server", ABORTED))
    assert entry["kind"] == "aborted_connection"
    assert (entry["user"], entry["host"], entry["database"]) == (
        "app_user",
        "192.0.2.10",
        "shop_dev",
    )
    assert entry["thread_id"] == 4242
    assert entry["reason"] == "net_write"
    assert entry["level"] == "note"


@pytest.mark.parametrize(
    ("text", "code"),
    [
        ("Got an error writing communication packets", "net_write"),
        ("Got an error reading communication packets", "net_read"),
        ("Got timeout reading communication packets", "read_timeout"),
        ("The client was disconnected by the server because of inactivity", "idle_timeout"),
        ("algo novo", "other"),
        ("", ""),
    ],
)
def test_abort_reason(text: str, code: str) -> None:
    assert abort_reason(text) == code


def test_error_log_mysql_by_user_and_unavailable() -> None:
    row = (1796900000, 4242, "Note", "MY-010914", "Server", ABORTED)
    session = ScriptedSession(
        {"performance_schema.error_log": [row, row]}, version=parse_mysql_version("8.4.13")
    )
    result = read_error_log(session, user="app_user")  # type: ignore[arg-type]
    assert result["available"]
    assert result["aborted"] == 2
    assert result["by_user"][0]["reasons"] == {"net_write": 2}
    sql, params = session.calls[0]
    assert "LIKE" in sql
    assert params == ("%user: 'app\\_user' %",)

    denied = ScriptedSession(
        {"performance_schema.error_log": DbAccessError(ErrorKind.PERMISSION_DENIED, "x")},
        version=parse_mysql_version("8.4.13"),
    )
    assert read_error_log(denied)["reason"] == "permission_denied"  # type: ignore[arg-type]
    missing = ScriptedSession(
        {
            "performance_schema.error_log": DbAccessError(
                ErrorKind.QUERY_FAILED, "1146 Table 'performance_schema.error_log' missing"
            )
        },
        version=parse_mysql_version("8.0.20"),
    )
    assert read_error_log(missing)["reason"] == "not_available"  # type: ignore[arg-type]


def test_error_log_by_thread() -> None:
    row = (1796900000, 4242, "Note", "MY-010914", "Server", ABORTED)
    session = ScriptedSession(
        {"performance_schema.error_log": [row]}, version=parse_mysql_version("8.4.13")
    )
    read_error_log(session, thread_id=4242)  # type: ignore[arg-type]
    sql, params = session.calls[0]
    assert "THREAD_ID = %s" in sql
    assert params == (4242,)


# --- Relatório -----------------------------------------------------------------------------------


@pytest.mark.parametrize("language", ["pt", "en"])
def test_report_users_tab(language: str) -> None:
    users = read_users(
        mysql_session(accounts=[("app", "10.0.0.1", 1, 4)], statements=[("app", 77)]),  # type: ignore[arg-type]
        snapshots(),
        now=NOW,
    )
    row = (1796900000, 4242, "Note", "MY-010914", "Server", ABORTED)
    log = read_error_log(
        ScriptedSession(
            {"performance_schema.error_log": [row]}, version=parse_mysql_version("8.4.13")
        ),  # type: ignore[arg-type]
    )
    out = build_report(
        ReportInput(
            tab="users",
            language=language,
            generated_at="2026-12-16T12:00:00+00:00",
            connection={
                "id": 1,
                "name": "MY",
                "engine": "mysql",
                "host": "h",
                "port": 3306,
                "username": "u",
                "database": "shop",
                "server_version": "8.4.13",
            },
            result={"users": users},
            extra={"error_log": log},
        )
    )
    md = out["markdown"]
    assert "app" in md
    assert "ghost" in md
    assert "77" in md
    assert "app_user" in md
    assert "app_user" in md
    assert "(1)" in md
