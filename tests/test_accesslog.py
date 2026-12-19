"""Logs de acesso: leitura do log com sessão simulada, parsers e o comando da ponte."""

from __future__ import annotations

import json
from decimal import Decimal
from typing import Any

import pytest

from dbcheckup.accesslog import (
    MAX_ENTRIES,
    NotReadOnlyError,
    log_connections_enabled,
    parse_mysql_connect,
    parse_postgres_csvlog,
    parse_postgres_jsonlog,
    parse_postgres_log,
    pg_log_time,
    read_access_log,
)
from dbcheckup.bridge.api import BridgeApi
from dbcheckup.dbaccess import (
    DbAccessError,
    ErrorKind,
    QueryResult,
    ServerVersion,
    parse_mysql_version,
    parse_postgres_version,
)

_T = "2026-12-15 11:4"
PG_LOG = "\n".join(
    [
        f"{_T}1:06.100 UTC [80] LOG:  database system is ready to accept connections",
        f"{_T}2:00.001 UTC [91] LOG:  connection received: host=172.18.0.1 port=50412",
        f"{_T}2:00.010 UTC [91] LOG:  connection authorized: user=app database=shop "
        "application_name=billing app",
        f"{_T}2:05.000 UTC [92] LOG:  connection received: host=10.0.0.9 port=50500",
        f'{_T}2:05.020 UTC [92] FATAL:  password authentication failed for user "intruso"',
        f"{_T}3:00.000 UTC [91] LOG:  disconnection: session time: 0:01:00.000 user=app "
        "database=shop host=172.18.0.1 port=50412",
        "",
    ]
)


def test_parse_postgres_log_newest_first() -> None:
    entries = parse_postgres_log(PG_LOG)
    assert [e["event"] for e in entries] == ["disconnect", "auth_failed", "connect"]
    connect = entries[2]
    assert connect == {
        "at": "2026-12-15T11:42:00.010+00:00",
        "event": "connect",
        "user": "app",
        "client": "172.18.0.1",
        "database": "shop",
        "application": "billing app",
        "pid": "91",
    }
    assert (entries[1]["user"], entries[1]["client"]) == ("intruso", "10.0.0.9")


TRUST_LOG = "\n".join(
    [
        f"{_T}5:00.000 UTC [119] LOG:  connection received: host=10.0.0.7 port=5000",
        f'{_T}5:00.001 UTC [119] LOG:  connection authenticated: user="ghost" method=trust',
        f"{_T}5:00.002 UTC [119] LOG:  connection authorized: user=ghost database=shop",
        f'{_T}5:00.003 UTC [119] FATAL:  role "ghost" does not exist',
        f"{_T}5:01.000 UTC [121] LOG:  connection authorized: user=app database=nada",
        f'{_T}5:01.001 UTC [121] FATAL:  database "nada" does not exist',
        f"{_T}5:02.000 UTC [122] LOG:  connection received: host=10.0.0.8 port=5001",
        f'{_T}5:02.001 UTC [122] FATAL:  no pg_hba.conf entry for host "10.0.0.8", user "eve", '
        'database "shop", no encryption',
        f"{_T}5:03.000 UTC [119] LOG:  connection received: host=10.0.0.9 port=5002",
        f"{_T}5:03.001 UTC [119] LOG:  connection authorized: user=app database=shop",
        "",
    ]
)


def test_parse_postgres_refused_after_authorized() -> None:
    """Com trust, o PG grava "connection authorized" e só depois recusa (usuário inexistente)."""
    entries = parse_postgres_log(TRUST_LOG)
    assert [(e["event"], e["user"], e["database"], e["client"], e["pid"]) for e in entries] == [
        ("connect", "app", "shop", "10.0.0.9", "119"),
        ("auth_failed", "eve", "shop", "10.0.0.8", "122"),
        ("auth_failed", "app", "nada", "", "121"),
        ("auth_failed", "ghost", "shop", "10.0.0.7", "119"),
    ]
    assert entries[3]["at"] == "2026-12-15T11:45:00.003+00:00"


@pytest.mark.parametrize(
    ("text", "zone", "expected"),
    [
        ("2026-12-15 11:43:00.000 UTC", "", "2026-12-15T11:43:00.000+00:00"),
        ("2026-12-15 08:43:00.000 -03", "", "2026-12-15T11:43:00.000+00:00"),
        ("2026-12-15 17:13:00.5 +0530", "", "2026-12-15T11:43:00.500+00:00"),
        ("2026-12-15 12:43:00.000 CET", "Europe/Paris", "2026-12-15T11:43:00.000+00:00"),
        ("2026-12-15 12:43:00.000 XYZ", "Nada/Nada", "2026-12-15 12:43:00.000 XYZ"),
        ("sem data", "", "sem data"),
    ],
)
def test_pg_log_time_is_utc_iso(text: str, zone: str, expected: str) -> None:
    assert pg_log_time(text, zone) == expected


@pytest.mark.parametrize(
    ("argument", "expected"),
    [
        ("app@172.18.0.1 on shop using TCP/IP", ("connect", "app", "172.18.0.1", "shop")),
        ("app@localhost on  using Socket", ("connect", "app", "localhost", "")),
        (
            "Access denied for user 'x'@'10.0.0.9' (using password: YES)",
            ("auth_failed", "x", "10.0.0.9", ""),
        ),
    ],
)
def test_parse_mysql_connect(argument: str, expected: tuple[str, str, str, str]) -> None:
    assert parse_mysql_connect(argument) == expected


class ScriptedSession:
    """Responde pela primeira palavra-chave achada no SQL."""

    def __init__(
        self,
        answers: dict[str, list[tuple[Any, ...]] | Exception],
        *,
        version: ServerVersion | None = None,
        read_only: bool = True,
    ) -> None:
        self.answers = answers
        self._version = version or parse_postgres_version(170012)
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


def pg_settings(**change: str) -> list[tuple[Any, ...]]:
    values = {
        "log_connections": "on",
        "log_disconnections": "on",
        "logging_collector": "on",
        "log_destination": "stderr",
        "log_line_prefix": "%m [%p] ",
    }
    values.update(change)
    return list(values.items())


def pg_session(**change: list[tuple[Any, ...]] | Exception) -> ScriptedSession:
    answers: dict[str, list[tuple[Any, ...]] | Exception] = {
        "pg_settings": pg_settings(),
        "pg_current_logfile": [("log/postgresql.log",)],
        "pg_stat_file": [(len(PG_LOG),)],
        "pg_read_file": [(PG_LOG,)],
    }
    answers.update(change)
    return ScriptedSession(answers)


def test_postgres_reads_the_current_log_file() -> None:
    session = pg_session()
    log = read_access_log(session)
    assert (log["enabled"], log["readable"], log["reason"]) == (True, True, None)
    assert log["source"] == "log/postgresql.log"
    assert len(log["entries"]) == 3
    assert log["settings"]["log_connections"] == "on"
    assert log["truncated"] is False
    read = next(p for sql, p in session.calls if "pg_read_file" in sql)
    assert read == ("log/postgresql.log", 0, 1024 * 1024)


def test_postgres_reads_only_the_end_of_big_files() -> None:
    session = pg_session(
        pg_stat_file=[(5 * 1024 * 1024,)], pg_read_file=[("meia linha\n" + PG_LOG,)]
    )
    log = read_access_log(session)
    assert log["truncated"] is True
    assert len(log["entries"]) == 3
    read = next(p for sql, p in session.calls if "pg_read_file" in sql)
    assert read[1] == 4 * 1024 * 1024


@pytest.mark.parametrize(
    ("settings", "reason", "enabled"),
    [
        ({"log_connections": "off"}, "logging_off", False),
        ({"log_connections": ""}, "logging_off", False),  # PostgreSQL 18+: lista vazia = desligado
        ({"log_connections": "receipt"}, "logging_off", False),  # não registra "authorized"
        ({"log_connections": "authorization", "logging_collector": "off"}, "no_log_file", True),
        ({"logging_collector": "off"}, "no_log_file", True),
        ({"log_destination": "syslog"}, "unsupported_format", True),
        ({"log_destination": "syslog,eventlog"}, "unsupported_format", True),
    ],
)
def test_postgres_explains_why_accesses_are_not_shown(
    settings: dict[str, str], reason: str, enabled: bool
) -> None:
    log = read_access_log(pg_session(pg_settings=pg_settings(**settings)))
    assert (log["enabled"], log["readable"], log["reason"]) == (enabled, False, reason)
    assert log["entries"] == []


def test_postgres_without_permission_says_so() -> None:
    denied = DbAccessError(ErrorKind.PERMISSION_DENIED, "permission denied for function")
    log = read_access_log(pg_session(pg_read_file=denied))
    assert (log["readable"], log["reason"]) == (False, "permission_denied")
    log = read_access_log(pg_session(pg_current_logfile=denied))
    assert log["reason"] == "permission_denied"


def test_postgres_other_errors_are_not_hidden() -> None:
    with pytest.raises(DbAccessError):
        read_access_log(pg_session(pg_read_file=DbAccessError(ErrorKind.TIMEOUT, "slow")))


MY = parse_mysql_version("8.4.13")
MY_ROWS = [
    (Decimal("1797334980.000000"), "app[app] @  [172.18.0.1]", 51, "Quit", ""),
    (
        Decimal("1797334920.000000"),
        "app[app] @  [172.18.0.1]",
        51,
        "Connect",
        "app@172.18.0.1 on shop using TCP/IP",
    ),
]


def my_session(
    settings: tuple[Any, ...], rows: list[tuple[Any, ...]] | Exception = MY_ROWS
) -> ScriptedSession:
    return ScriptedSession(
        {"@@global.general_log": [settings], "mysql.general_log": rows}, version=MY
    )


def test_mysql_reads_general_log_table() -> None:
    log = read_access_log(my_session((1, "FILE,TABLE", "/var/lib/mysql/x.log", None)))
    assert (log["enabled"], log["readable"], log["source"]) == (True, True, "mysql.general_log")
    assert [(e["event"], e["user"], e["client"], e["database"]) for e in log["entries"]] == [
        ("disconnect", "app", "172.18.0.1", ""),
        ("connect", "app", "172.18.0.1", "shop"),
    ]
    # UNIX_TIMESTAMP(event_time): instante exato em UTC, qualquer que seja o fuso do servidor
    assert [e["at"] for e in log["entries"]] == [
        "2026-12-15T11:43:00.000+00:00",
        "2026-12-15T11:42:00.000+00:00",
    ]
    assert log["settings"] == {
        "general_log": "ON",
        "log_output": "FILE,TABLE",
        "general_log_file": "/var/lib/mysql/x.log",
    }


@pytest.mark.parametrize(
    ("settings", "reason", "enabled"),
    [
        ((0, "FILE", "", None), "logging_off", False),
        ((0, "FILE", "", "audit_log"), "audit_plugin", True),
        ((1, "FILE", "/x.log", None), "log_to_file", True),
    ],
)
def test_mysql_explains_why_accesses_are_not_shown(
    settings: tuple[Any, ...], reason: str, enabled: bool
) -> None:
    log = read_access_log(my_session(settings))
    assert (log["enabled"], log["readable"], log["reason"]) == (enabled, False, reason)


def test_mysql_without_select_on_general_log() -> None:
    denied = DbAccessError(ErrorKind.PERMISSION_DENIED, "1142")
    log = read_access_log(my_session((1, "TABLE", "", None), denied))
    assert (log["readable"], log["reason"]) == (False, "permission_denied")


def test_mysql_many_entries_are_cut() -> None:
    rows = MY_ROWS[:1] * (MAX_ENTRIES + 1)
    log = read_access_log(my_session((1, "TABLE", "", None), rows))
    assert len(log["entries"]) == MAX_ENTRIES
    assert log["truncated"] is True


def test_refuses_session_that_can_write() -> None:
    with pytest.raises(NotReadOnlyError):
        read_access_log(ScriptedSession({}, read_only=False))


FORM = {
    "name": "PG",
    "engine": "postgresql",
    "host": "localhost",
    "port": 5432,
    "username": "u",
    "database": "shop",
}


def test_bridge_returns_access_log_and_logs_findings(monkeypatch: pytest.MonkeyPatch) -> None:
    session = pg_session(pg_settings=pg_settings(log_connections="off"))
    opened: list[Any] = []

    def fake_open(params: Any) -> ScriptedSession:
        opened.append(params)
        return session

    monkeypatch.setattr("dbcheckup.bridge.commands.open_session", fake_open)
    api = BridgeApi()
    cid = api.call("connections.create", {"connection": FORM, "password": "p"})["result"]["id"]
    res = api.call("logs.access", {"id": cid})
    assert res["ok"] is True, res
    assert opened[0].read_only is True
    assert session.closed
    assert res["result"]["access_log"]["reason"] == "logging_off"
    assert res["result"]["rules_run"] == 1
    assert {e["rule_id"] for e in res["result"]["errors"]} <= {
        "postgresql.logs.connections_not_logged"
    }


def test_bridge_explains_errors(monkeypatch: pytest.MonkeyPatch) -> None:
    session = pg_session(pg_settings=DbAccessError(ErrorKind.TIMEOUT, "57014"))
    monkeypatch.setattr("dbcheckup.bridge.commands.open_session", lambda _: session)
    api = BridgeApi()
    cid = api.call("connections.create", {"connection": FORM, "password": "p"})["result"]["id"]
    res = api.call("logs.access", {"id": cid})
    assert res["error"]["code"] == "timeout"
    assert session.closed


# --- csvlog e jsonlog ---------------------------------------------------------------------

CSV_LOG = "\n".join(
    [
        '2026-12-15 11:42:00.001 UTC,,,91,"172.18.0.1:50412",abc.1,1,"",'
        "2026-12-15 11:42:00 UTC,,0,LOG,00000,"
        '"connection received: host=172.18.0.1 port=50412",,,,,,,,,"","not initialized",,0',
        '2026-12-15 11:42:00.010 UTC,"app","shop",91,"172.18.0.1:50412",abc.1,2,"authentication",'
        "2026-12-15 11:42:00 UTC,5/1,0,LOG,00000,"
        '"connection authorized: user=app database=shop application_name=billing app",,,,,,,,,'
        '"","client backend",,0',
        '2026-12-15 11:42:05.020 UTC,"intruso","shop",92,"10.0.0.9:50500",abc.2,1,'
        '"authentication",2026-12-15 11:42:05 UTC,6/1,0,FATAL,28P01,'
        '"password authentication failed for user ""intruso""",'
        '"Connection matched file ""x"" line 1",,,,,,,"","client backend",,0',
        '2026-12-15 11:42:30.000 UTC,"app","shop",91,"172.18.0.1:50412",abc.1,3,"SELECT",'
        "2026-12-15 11:42:00 UTC,5/2,0,LOG,00000,"
        '"statement: SELECT 1,\nSELECT 2 -- user=fake database=x",,,,,,,,,"","client backend",,0',
        '2026-12-15 11:43:00.000 UTC,"app","shop",91,"172.18.0.1:50412",abc.1,4,"idle",'
        "2026-12-15 11:42:00 UTC,,0,LOG,00000,"
        '"disconnection: session time: 0:01:00.000 user=app database=shop host=172.18.0.1 '
        'port=50412",,,,,,,,,"","client backend",,0',
        "",
    ]
)


def _json_line(pid: int, severity: str, message: str, **extra: Any) -> str:
    record = {
        "timestamp": "2026-12-15 11:42:00.010 UTC",
        "pid": pid,
        "error_severity": severity,
        "message": message,
        **extra,
    }
    return json.dumps(record)


JSON_LOG = "\n".join(
    [
        _json_line(91, "LOG", "connection received: host=172.18.0.1 port=50412"),
        _json_line(
            91,
            "LOG",
            "connection authorized: user=app database=shop application_name=billing app",
            user="app",
            dbname="shop",
        ),
        _json_line(
            92,
            "FATAL",
            'password authentication failed for user "intruso"',
            timestamp="2026-12-15 11:42:05.020 UTC",
        ),
        "{linha cortada",
        _json_line(
            91,
            "LOG",
            "disconnection: session time: 0:01:00.000 user=app database=shop host=172.18.0.1 "
            "port=50412",
            timestamp="2026-12-15 11:43:00.000 UTC",
        ),
        "",
    ]
)


def test_parse_csvlog_handles_quotes_commas_and_newlines() -> None:
    entries = parse_postgres_csvlog(CSV_LOG)
    assert [(e["event"], e["user"]) for e in entries] == [
        ("disconnect", "app"),
        ("auth_failed", "intruso"),
        ("connect", "app"),
    ]
    connect = entries[2]
    assert connect["application"] == "billing app"
    assert connect["at"] == "2026-12-15T11:42:00.010+00:00"
    # o texto de uma consulta com "user=fake" na mensagem não vira acesso
    assert len(entries) == 3


def test_parse_jsonlog_reads_one_record_per_line() -> None:
    entries = parse_postgres_jsonlog(JSON_LOG)
    assert [(e["event"], e["user"], e["pid"]) for e in entries] == [
        ("disconnect", "app", "91"),
        ("auth_failed", "intruso", "92"),
        ("connect", "app", "91"),
    ]
    assert entries[2]["client"] == "172.18.0.1"
    assert entries[2]["application"] == "billing app"


def test_csvlog_and_jsonlog_give_the_same_fields_as_stderr() -> None:
    stderr = parse_postgres_log(PG_LOG)
    keys = {"event", "user", "database", "application"}
    for parsed in (parse_postgres_csvlog(CSV_LOG), parse_postgres_jsonlog(JSON_LOG)):
        assert {tuple(e[k] for k in sorted(keys)) for e in parsed} >= {  # type: ignore[literal-required]
            tuple(e[k] for k in sorted(keys))  # type: ignore[literal-required]
            for e in stderr
            if e["event"] == "connect"
        }


def test_csvlog_cut_in_the_middle_does_not_break() -> None:
    assert parse_postgres_csvlog('2026-12-15 11:42:00.001 UTC,"app","sh') == []
    assert parse_postgres_csvlog('lixo,sem,formato\n\n"aberta') == []


def test_postgres_prefers_jsonlog_then_csvlog_then_stderr() -> None:
    session = pg_session(
        pg_settings=pg_settings(log_destination="stderr, csvlog,jsonlog"),
        pg_read_file=[(JSON_LOG,)],
        pg_stat_file=[(len(JSON_LOG),)],
    )
    log = read_access_log(session)
    assert (log["format"], log["destinations"]) == ("jsonlog", ["stderr", "csvlog", "jsonlog"])
    assert next(p for sql, p in session.calls if "pg_current_logfile" in sql) == ("jsonlog",)
    assert len(log["entries"]) == 3


def test_postgres_reads_csvlog_alone() -> None:
    log = read_access_log(
        pg_session(
            pg_settings=pg_settings(log_destination="csvlog"),
            pg_read_file=[(CSV_LOG,)],
            pg_stat_file=[(len(CSV_LOG),)],
        )
    )
    assert (log["readable"], log["format"], log["reason"]) == (True, "csvlog", None)
    assert len(log["entries"]) == 3


def test_postgres_falls_back_when_the_preferred_file_does_not_exist_yet() -> None:
    class Fallback(ScriptedSession):
        def fetch_all(self, sql: str, params: tuple[Any, ...] = ()) -> list[tuple[Any, ...]]:
            if "pg_current_logfile" in sql and params == ("jsonlog",):
                self.calls.append((sql, params))
                return [(None,)]
            return super().fetch_all(sql, params)

    session = Fallback(
        {
            "pg_settings": pg_settings(log_destination="jsonlog,stderr"),
            "pg_current_logfile": [("log/postgresql.log",)],
            "pg_stat_file": [(len(PG_LOG),)],
            "pg_read_file": [(PG_LOG,)],
        }
    )
    log = read_access_log(session)
    assert (log["format"], len(log["entries"])) == ("stderr", 3)


def test_mysql_has_no_postgres_format() -> None:
    log = read_access_log(my_session((1, "TABLE", "", None)))
    assert (log["format"], log["destinations"]) == (None, [])


@pytest.mark.parametrize(
    ("value", "enabled"),
    [
        ("on", True),
        ("off", False),
        ("", False),
        ("authorization", True),
        ("receipt,authentication,authorization", True),
        ("receipt, authorization", True),
        ("all", True),
        ("Authorization", True),
        ("receipt", False),
        ("authentication", False),
        ("setup_durations", False),
        ("receipt,authentication", False),
    ],
)
def test_log_connections_boolean_and_list(value: str, enabled: bool) -> None:
    """Até o PostgreSQL 17 é "on"/"off"; da 18 em diante é uma lista."""
    assert log_connections_enabled(value) is enabled
