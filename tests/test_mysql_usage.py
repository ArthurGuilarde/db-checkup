"""Uso recente no MySQL por leituras guardadas dos contadores, com sessão simulada."""

from __future__ import annotations

import datetime as dt
from pathlib import Path
from typing import Any

import pytest

from dbcheckup.dbaccess import DbAccessError, ErrorKind, parse_mysql_version
from dbcheckup.inventory import UsageSnapshots, apply_mysql_usage, read_inventory
from dbcheckup.inventory.mysql_usage import Snapshot, last_use
from dbcheckup.storage import Database

TODAY = dt.date(2026, 12, 16)
START = 1_700_000_000  # início do servidor (segundos desde 1970)


def day(n: int) -> dt.date:
    """A data de `n` dias antes de TODAY."""
    return TODAY - dt.timedelta(days=n)


def snap(days_ago: int, orders: int, status_reads: int = 0, started: int = START) -> Snapshot:
    return Snapshot(
        day(days_ago),
        started,
        {("t", "shop", "orders", ""): orders, ("i", "shop", "orders", "idx_status"): status_reads},
    )


# --- comparação das leituras -------------------------------------------------------

KEY = ("t", "shop", "orders", "")


def test_last_use_is_the_latest_stored_reading_with_a_smaller_counter() -> None:
    history = [snap(40, 100), snap(20, 150), snap(5, 200)]
    assert last_use(history, KEY, 200, START)[0] == day(20)  # só a leitura de 5 dias já tinha 200
    assert last_use(history, KEY, 260, START)[0] == day(5)  # subiu depois da leitura de 5 dias
    assert last_use(history, KEY, 160, START)[0] == day(20)


def test_unchanged_counter_gives_the_start_of_the_observation() -> None:
    history = [snap(40, 100), snap(20, 100)]
    assert last_use(history, KEY, 100, START) == (None, day(40))


def test_readings_from_another_server_run_are_ignored() -> None:
    # o servidor reiniciou: os contadores zeraram, a leitura antiga não serve de comparação
    history = [snap(40, 5000, started=START - 90 * 86400)]
    assert last_use(history, KEY, 100, START) == (None, None)
    near = [snap(10, 50, started=START + 30)]  # mesmo ciclo (diferença de segundos)
    assert last_use(near, KEY, 100, START)[0] == day(10)


# --- fluxo completo com SQLite e sessão simulada -------------------------------------------------

TABLE = ("shop", "orders", 100, 1000, 1000, 2000, 0, 0, True, 1, 0, "InnoDB")
IDX = ("shop", "orders", "idx_status", "status", False, False, 0)


class FakeMySql:
    def __init__(self, counters: list[tuple[Any, ...]], uptime_days: int, *, denied: bool = False):
        self.counters = counters
        self.uptime = uptime_days * 86400
        self.denied = denied
        self.update_time: list[tuple[Any, ...]] = []

    server_version = parse_mysql_version("8.4.13")
    read_only = True

    def fetch_all(self, sql: str, params: tuple[Any, ...] = ()) -> list[tuple[Any, ...]]:
        if "UNIX_TIMESTAMP" in sql:
            if self.denied:
                raise DbAccessError(ErrorKind.PERMISSION_DENIED, "denied")
            return [(START + self.uptime, self.uptime)]
        # primeira palavra-chave achada no SQL; a ordem importa (as mais específicas primeiro)
        answers: list[tuple[str, list[tuple[Any, ...]]]] = [
            ("SUM(count_read)", self.counters),
            ("DATE_FORMAT(update_time", self.update_time),
            ("s.expression", []),
            ("innodb_table_stats", []),
            ("innodb_index_stats", []),
            ("information_schema.tables", [TABLE]),
            ("information_schema.statistics", [IDX]),
            ("Uptime", [("2026-10-01",)]),
        ]
        for key, rows in answers:
            if key in sql:
                return rows
        raise AssertionError(sql[:80])


@pytest.fixture
def snapshots(tmp_path: Path) -> UsageSnapshots:
    db = Database(tmp_path / "app.db")
    with db.transaction() as conn:
        conn.execute(
            "INSERT INTO connections (id, name, engine, host, port, username) "
            "VALUES (1, 'c', 'mysql', 'h', 3306, 'u')"
        )
    return UsageSnapshots(db, 1)


def run(
    session: FakeMySql, snapshots: UsageSnapshots, today: dt.date, **limits: float
) -> dict[str, Any]:
    inventory = read_inventory(session)  # type: ignore[arg-type]
    apply_mysql_usage(inventory, session, snapshots, limits, today)  # type: ignore[arg-type]
    return {"inv": inventory, "table": inventory["tables"][0], "index": inventory["indexes"][0]}


def counters(orders_total: int, idx_reads: int) -> list[tuple[Any, ...]]:
    return [
        ("shop", "orders", "idx_status", idx_reads, idx_reads),
        ("shop", "orders", "", 0, orders_total - idx_reads),
    ]


def test_first_reading_has_nothing_to_compare(snapshots: UsageSnapshots) -> None:
    out = run(FakeMySql(counters(500, 10), 200), snapshots, TODAY)
    assert out["table"]["usage_status"] == "insufficient"
    assert out["inv"]["usage_note"] == "building"
    assert out["inv"]["usage_supported"] is True
    # a leitura de hoje ficou guardada, uma só por dia
    run(FakeMySql(counters(500, 10), 200), snapshots, TODAY)
    assert len(snapshots.load()) == 1


def test_counter_growth_between_days_makes_the_object_active(snapshots: UsageSnapshots) -> None:
    run(FakeMySql(counters(500, 10), 200), snapshots, day(3))
    out = run(FakeMySql(counters(900, 40), 203), snapshots, TODAY)
    assert (out["table"]["last_used_at"], out["table"]["last_used_days"]) == (
        day(3).isoformat(),
        3,
    )
    assert out["table"]["usage_status"] == "active"
    assert out["index"]["usage_status"] == "active"


def test_no_growth_for_longer_than_the_limit_is_inactive(snapshots: UsageSnapshots) -> None:
    run(FakeMySql(counters(500, 10), 200), snapshots, day(80))
    out = run(FakeMySql(counters(500, 10), 280), snapshots, TODAY)
    assert out["table"]["last_used_at"] is None
    assert out["table"]["usage_window_days"] == 80
    assert out["table"]["usage_status"] == "inactive"
    assert out["inv"]["usage_note"] is None
    # o limite do usuário muda o veredito
    again = run(FakeMySql(counters(500, 10), 280), snapshots, TODAY, inactivity_days=120)
    assert again["table"]["usage_status"] == "insufficient"


def test_zero_counters_since_server_start(snapshots: UsageSnapshots) -> None:
    old = run(FakeMySql([], 100), snapshots, TODAY)
    assert old["table"]["usage_status"] == "inactive"
    assert old["table"]["usage_window_days"] == 100
    # servidor reiniciado há menos que o limite: dados insuficientes, nunca inativa
    fresh = run(FakeMySql([], 10), snapshots, TODAY)
    assert fresh["table"]["usage_status"] == "insufficient"


def test_update_time_counts_as_use_when_more_recent(snapshots: UsageSnapshots) -> None:
    session = FakeMySql(counters(500, 10), 200)
    session.update_time = [("shop", "orders", "2026-12-14 08:30", 2)]
    out = run(session, snapshots, TODAY)
    assert (out["table"]["last_used_at"], out["table"]["last_used_days"]) == ("2026-12-14 08:30", 2)
    assert out["table"]["usage_status"] == "active"


def test_server_restart_discards_old_readings(snapshots: UsageSnapshots) -> None:
    run(FakeMySql(counters(5000, 900), 300), snapshots, day(20))
    # reiniciou depois: contador menor que o guardado, mas não deve virar "uso"
    restarted = FakeMySql(counters(100, 5), 10)
    restarted.uptime = 10 * 86400
    out = run(restarted, snapshots, TODAY)
    assert out["table"]["last_used_at"] is None


def test_without_permission_the_column_is_off_with_a_note(snapshots: UsageSnapshots) -> None:
    out = run(FakeMySql([], 5, denied=True), snapshots, TODAY)
    assert out["inv"]["usage_supported"] is False
    assert out["inv"]["usage_note"] == "unavailable"
    assert out["table"]["usage_status"] == "unknown"


def test_old_readings_are_pruned_at_twice_the_inactivity_limit(snapshots: UsageSnapshots) -> None:
    snapshots.save(snap(130, 1))
    snapshots.save(snap(100, 2))
    run(FakeMySql(counters(5, 1), 300), snapshots, TODAY)
    kept = [s.taken_on for s in snapshots.load()]
    assert day(130) not in kept
    assert day(100) in kept  # 100 dias < 120 (2 × 60)
    assert TODAY in kept


def test_readings_hold_only_counters_never_text(snapshots: UsageSnapshots) -> None:
    run(FakeMySql(counters(500, 10), 200), snapshots, TODAY)
    columns = {
        r["name"]
        for table in ("usage_snapshots", "usage_counters")
        for r in snapshots._db.query(f"PRAGMA table_info({table})")
    }
    assert not columns & {"query", "sql", "password", "text"}
