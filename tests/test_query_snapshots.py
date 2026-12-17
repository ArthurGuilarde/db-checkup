"""Snapshots e comparação das consultas pesadas."""

from __future__ import annotations

import datetime as dt
from typing import Any, cast

import pytest

from dbcheckup.bridge.api import BridgeApi
from dbcheckup.bridge.commands import connection_store
from dbcheckup.queries import (
    SnapshotInfo,
    SnapshotStore,
    collect,
    compare,
    live_point,
    read_heavy_queries,
)
from dbcheckup.queries.snapshots import KEEP_DAYS, KEEP_SNAPSHOTS
from dbcheckup.storage import get_database
from test_queries import NOW, PG_ROWS, RESET, pg

T1 = NOW - dt.timedelta(days=1)


def store() -> SnapshotStore:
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
    return SnapshotStore(get_database(), record["id"])


def read_all(rows: list[tuple[Any, ...]], **change: Any) -> Any:
    return collect(cast("Any", pg(**{"FROM pg_stat_statements s": rows, **change})))


def test_save_list_and_load_keep_only_normalized_text_and_counts() -> None:
    snaps = store()
    info = snaps.save(read_all(PG_ROWS), T1)
    assert info["items"] == 3  # catálogo e texto escondido ficam de fora
    assert [s["id"] for s in snaps.list()] == [info["id"]]
    loaded = snaps.load(info["id"])
    assert loaded is not None
    head, items = loaded
    assert head["taken_at"] == T1.isoformat()
    first = next(q for q in items.values() if q["calls"] == 10)
    assert first["sql"].startswith("SELECT * FROM orders")
    assert first["sample_sql"] is None  # exemplo com valores nunca é guardado
    assert {t["name"] for t in first["tables"]} == {"orders", "customers"}
    columns = [r[1] for r in get_database().query("PRAGMA table_info(query_snapshot_items)")]
    assert "sample_sql" not in columns


def test_compare_is_the_difference_between_two_points() -> None:
    snaps = store()
    first = snaps.save(read_all(PG_ROWS), T1)
    later = [
        (
            "app",
            "shop",
            "SELECT * FROM orders o JOIN customers c ON c.id = o.cid",
            14,
            9000.0,
            0.0,
            0.0,
            0,
            9500,
        ),
        (
            "app",
            "shop",
            "UPDATE public.stock SET qty = qty - $1 WHERE id = $2",
            90000,
            1800.5,
            0.0,
            0.0,
            0,
            400000,
        ),
        ("app", "shop", "SELECT * FROM brand_new", 2, 100.0, 0.0, 0.0, 0, 5),
    ]
    second = snaps.save(read_all(later), NOW)
    result = compare(
        "postgresql", cast("Any", snaps.load(first["id"])), cast("Any", snaps.load(second["id"]))
    )
    assert not result["incomplete"]
    assert not result["to_now"]
    by_sql = {q["sql"][:25]: q for q in result["queries"]}
    heavy = by_sql["SELECT * FROM orders o JO"]
    assert heavy["calls"] == 4
    assert heavy["total_ms"] == 4000.0
    assert heavy["mean_ms"] == 1000.0
    assert heavy["rows_read"] == 500
    assert by_sql["SELECT * FROM brand_new"]["calls"] == 2  # nova entra inteira
    assert all("UPDATE" not in q["sql"] for q in result["queries"])  # sem execuções na janela
    assert [q["rank"] for q in result["queries"]] == [1, 2]
    assert result["period_from"] == T1.isoformat()
    assert result["period_to"] == NOW.isoformat()


def test_compare_detects_reset_between_points() -> None:
    snaps = store()
    first = snaps.save(read_all(PG_ROWS), T1)
    reset_rows = [
        (
            "app",
            "shop",
            "SELECT * FROM orders o JOIN customers c ON c.id = o.cid",
            3,
            100.0,
            0.0,
            0.0,
            0,
            9,
        )
    ]
    second = snaps.save(
        read_all(reset_rows, pg_stat_statements_info=[(NOW - dt.timedelta(hours=2),)]), NOW
    )
    result = compare(
        "postgresql", cast("Any", snaps.load(first["id"])), cast("Any", snaps.load(second["id"]))
    )
    assert result["incomplete"] is True
    assert result["queries"][0]["calls"] == 3  # vale o valor de depois do reset


def test_compare_counter_going_down_without_date_is_a_reset() -> None:
    snaps = store()
    no_date: dict[str, Any] = {"pg_stat_statements_info": []}
    first = snaps.save(read_all(PG_ROWS, **no_date), T1)
    second = snaps.save(
        read_all(
            [
                (
                    "app",
                    "shop",
                    "SELECT * FROM orders o JOIN customers c ON c.id = o.cid",
                    2,
                    50.0,
                    0.0,
                    0.0,
                    0,
                    1,
                )
            ],
            **no_date,
        ),
        NOW,
    )
    result = compare(
        "postgresql", cast("Any", snaps.load(first["id"])), cast("Any", snaps.load(second["id"]))
    )
    assert result["incomplete"] is True


def test_compare_with_now_sort_and_table_filter() -> None:
    snaps = store()
    first = snaps.save(read_all(PG_ROWS), T1)
    live_rows = [
        (
            "app",
            "shop",
            "SELECT * FROM orders o JOIN customers c ON c.id = o.cid",
            12,
            7000.0,
            0.0,
            0.0,
            0,
            9100,
        ),
        (
            "app",
            "shop",
            "UPDATE public.stock SET qty = qty - $1 WHERE id = $2",
            90500,
            1900.5,
            0.0,
            0.0,
            0,
            400900,
        ),
    ]
    live = live_point(read_all(live_rows), NOW)
    before = cast("Any", snaps.load(first["id"]))
    by_calls = compare("postgresql", before, live, to_now=True, sort="calls")
    assert by_calls["to_now"] is True
    assert [q["calls"] for q in by_calls["queries"]] == [500, 2]
    only_stock = compare("postgresql", before, live, table="public.stock")
    assert [q["calls"] for q in only_stock["queries"]] == [500]
    assert only_stock["matched"] == 1
    with pytest.raises(ValueError, match="ordenação"):
        compare("postgresql", before, live, sort="nope")


def test_prune_by_count_and_age_and_delete() -> None:
    snaps = store()
    result = read_all(PG_ROWS)
    old = snaps.save(result, NOW - dt.timedelta(days=KEEP_DAYS + 5))
    snaps.prune(NOW)
    assert snaps.list() == []  # passou dos dias de guarda
    assert old["items"] == 3
    infos: list[SnapshotInfo] = [
        snaps.save(result, NOW - dt.timedelta(minutes=KEEP_SNAPSHOTS + 5 - n))
        for n in range(KEEP_SNAPSHOTS + 3)
    ]
    kept = snaps.list()
    assert len(kept) == KEEP_SNAPSHOTS
    assert kept[0]["id"] == infos[-1]["id"]  # o mais novo primeiro
    assert snaps.delete(kept[0]["id"]) is True
    assert snaps.delete(kept[0]["id"]) is False
    assert len(snaps.list()) == KEEP_SNAPSHOTS - 1
    assert snaps.load(kept[0]["id"]) is None


def test_collect_unavailable_returns_the_reason_without_items() -> None:
    session = pg(pg_extension=[], shared_preload_libraries=[])
    result = collect(cast("Any", session))
    assert not result["available"]
    assert result["queries"] == []
    # e a leitura comum continua igual
    assert read_heavy_queries(cast("Any", pg()), now=NOW)["since"] == RESET.isoformat()


def test_bridge_snapshot_commands_report_missing_snapshots_and_bad_sort() -> None:
    from test_editor import FORM  # noqa: PLC0415

    api = BridgeApi()
    cid = int(api.call("connections.create", {"connection": FORM, "password": "p"})["result"]["id"])
    assert api.call("queries.snapshots", {"id": cid})["result"] == []
    gone = api.call("queries.compare", {"id": cid, "from_id": 999, "to_id": 998})
    assert gone["ok"] is False
    assert gone["error"]["code"] == "snapshot_not_found"
    bad = api.call("queries.compare", {"id": cid, "from_id": 1, "sort": "nope"})
    assert bad["ok"] is False
    assert bad["error"]["code"] == "invalid_params"
    assert api.call("queries.snapshot_delete", {"id": cid, "snapshot_id": 1})["result"] is False
