"""Inventário de tabelas e índices com sessão simulada, e o comando da ponte."""

from __future__ import annotations

from typing import Any

import pytest

from dbcheckup.bridge.api import BridgeApi
from dbcheckup.dbaccess import (
    DbAccessError,
    ErrorKind,
    QueryResult,
    ServerVersion,
    parse_mysql_version,
    parse_postgres_version,
)
from dbcheckup.inventory import MAX_TABLES, read_inventory
from dbcheckup.inventory.reader import NotReadOnlyError, mysql_index_definitions


class ScriptedSession:
    """Responde pela primeira palavra-chave achada no SQL; consultas sem resposta dão erro."""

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

    @property
    def server_version(self) -> ServerVersion:
        return self._version

    @property
    def read_only(self) -> bool:
        return self._read_only

    def fetch_all(self, sql: str, params: tuple[Any, ...] = ()) -> list[tuple[Any, ...]]:
        for key, answer in self.answers.items():
            if key in sql:
                if isinstance(answer, Exception):
                    raise answer
                return answer
        raise DbAccessError(ErrorKind.QUERY_FAILED, f"sem resposta para: {sql[:60]}")

    def query(self, sql: str, params: tuple[Any, ...] = ()) -> QueryResult:
        rows = self.fetch_all(sql, params)
        return QueryResult([f"c{i}" for i in range(len(rows[0]) if rows else 0)], rows)

    def close(self) -> None:
        self.closed = True


PG_TABLE = ("public", "orders", 20000, 1_000_000, 2_000_000, 3_000_000, 50, 7, True, 4)
PG_INDEX = (
    "public",
    "orders",
    "idx_orders_customer",
    "customer_id",
    False,
    False,
    360448,
    0,
    False,
    "CREATE INDEX idx_orders_customer ON public.orders USING btree (customer_id);",
)


def pg_session(**change: Any) -> ScriptedSession:
    answers: dict[str, list[tuple[Any, ...]] | Exception] = {
        "pg_stat_user_tables": [PG_TABLE],
        "pg_stat_user_indexes": [PG_INDEX],
        "pg_stat_database": [("2026-12-01",)],
    }
    answers.update(change)
    return ScriptedSession(answers)


def test_postgres_inventory() -> None:
    inventory = read_inventory(pg_session())
    assert inventory["engine"] == "postgresql"
    assert inventory["stats_since"] == "2026-12-01"
    assert inventory["tables"] == [
        {
            "schema": "public",
            "name": "orders",
            "estimated_rows": 20000,
            "data_bytes": 1_000_000,
            "index_bytes": 2_000_000,
            "total_bytes": 3_000_000,
            "full_scan_rows": 50,
            "index_rows": 7,
            "has_primary_key": True,
            "index_count": 4,
        }
    ]
    assert inventory["indexes"][0]["bytes"] == 360448
    assert inventory["indexes"][0]["rows_read"] == 0
    assert inventory["indexes"][0]["backs_constraint"] is False
    assert inventory["indexes"][0]["definition"].startswith("CREATE INDEX idx_orders_customer")
    assert inventory["index_sizes_available"] is True
    assert inventory["truncated"] is False


def test_refuses_session_that_can_write() -> None:
    with pytest.raises(NotReadOnlyError):
        read_inventory(ScriptedSession({}, read_only=False))


def test_large_databases_are_cut_and_flagged() -> None:
    many = [(*PG_TABLE[:1], f"t{i}", *PG_TABLE[2:]) for i in range(MAX_TABLES + 1)]
    inventory = read_inventory(pg_session(pg_stat_user_tables=many))
    assert len(inventory["tables"]) == MAX_TABLES
    assert inventory["truncated"] is True


MY_TABLE = ("shop", "orders", 20000, 1_589_248, 5_242_880, 6_832_128, 0, 12, 1, 5)
MY_INDEXES = [
    ("shop", "orders", "PRIMARY", "id", 1, 1, 12),
    ("shop", "orders", "idx_orders_status", "status", 0, 0, 0),
]


MY_INDEX_COLUMNS = [
    ("shop", "orders", "PRIMARY", "id", None, None, "A", 0, "BTREE", "YES"),
    ("shop", "orders", "idx_orders_status", "status", None, None, "A", 1, "BTREE", "YES"),
]


def mysql_session(sizes: list[tuple[Any, ...]] | Exception) -> ScriptedSession:
    return ScriptedSession(
        {
            "information_schema.tables": [MY_TABLE],
            "innodb_index_stats": sizes,
            # a consulta das colunas (definição) vem antes: ela também lê statistics
            "s.expression": MY_INDEX_COLUMNS,
            "information_schema.statistics": MY_INDEXES,
            "Uptime": [("2026-12-10",)],
        },
        version=parse_mysql_version("8.4.13"),
    )


def test_mysql_index_sizes_come_from_innodb_index_stats() -> None:
    sizes = [
        ("shop", "orders", "PRIMARY", 1_589_248),
        ("shop", "orders", "idx_orders_status", 147_456),
    ]
    inventory = read_inventory(mysql_session(sizes))
    assert inventory["stats_since"] == "2026-12-10"
    assert inventory["index_sizes_available"] is True
    assert [(i["name"], i["bytes"], i["is_primary"]) for i in inventory["indexes"]] == [
        ("PRIMARY", 1_589_248, True),
        ("idx_orders_status", 147_456, False),
    ]
    assert inventory["tables"][0]["has_primary_key"] is True


def test_mysql_without_permission_lists_indexes_without_size() -> None:
    denied = DbAccessError(ErrorKind.PERMISSION_DENIED, "SELECT command denied")
    inventory = read_inventory(mysql_session(denied))
    assert inventory["index_sizes_available"] is False
    assert [i["bytes"] for i in inventory["indexes"]] == [None, None]
    assert len(inventory["indexes"]) == 2


def test_mysql_other_errors_are_not_hidden() -> None:
    with pytest.raises(DbAccessError):
        read_inventory(mysql_session(DbAccessError(ErrorKind.TIMEOUT, "slow")))


FORM = {
    "name": "PG",
    "engine": "postgresql",
    "host": "localhost",
    "port": 5432,
    "username": "u",
    "database": "shop",
}


def test_bridge_returns_inventory_findings_and_read_time(monkeypatch: pytest.MonkeyPatch) -> None:
    session = pg_session()
    opened: list[Any] = []

    def fake_open(params: Any) -> ScriptedSession:
        opened.append(params)
        return session

    monkeypatch.setattr("dbcheckup.bridge.commands.open_session", fake_open)
    api = BridgeApi()
    cid = api.call("connections.create", {"connection": FORM, "password": "p"})["result"]["id"]
    res = api.call("inventory.tables_indexes", {"id": cid})
    assert res["ok"] is True, res
    result = res["result"]
    assert opened[0].read_only is True
    assert session.closed
    assert result["inventory"]["tables"][0]["name"] == "orders"
    assert result["read_at"].endswith("+00:00")
    # só regras de tabelas e índices rodam (a sessão de mentira não responde às consultas delas)
    assert result["rules_run"] >= 4
    assert {e["rule_id"].split(".")[1] for e in result["errors"]} <= {"tables", "indexes"}


def test_bridge_explains_inventory_errors(monkeypatch: pytest.MonkeyPatch) -> None:
    session = pg_session(pg_stat_user_tables=DbAccessError(ErrorKind.TIMEOUT, "57014"))
    monkeypatch.setattr("dbcheckup.bridge.commands.open_session", lambda _: session)
    api = BridgeApi()
    cid = api.call("connections.create", {"connection": FORM})["result"]["id"]
    assert api.call("inventory.tables_indexes", {"id": cid})["error"]["code"] == "password_required"
    res = api.call("inventory.tables_indexes", {"id": cid, "password": "x"})
    assert res["error"]["code"] == "timeout"
    assert res["error"]["details"] == {"detail": "57014"}
    assert session.closed


def test_mysql_index_definitions() -> None:
    rows = [
        ("shop", "orders", "PRIMARY", "id", None, None, "A", 0, "BTREE", "YES"),
        ("shop", "orders", "ix_multi", "customer_id", None, None, "A", 1, "BTREE", "YES"),
        ("shop", "orders", "ix_multi", "created_at", None, None, "D", 1, "BTREE", "YES"),
        ("shop", "orders", "uq_code", "co`de", None, 10, "A", 0, "BTREE", "NO"),
        ("shop", "orders", "ft_note", "note", None, None, None, 1, "FULLTEXT", "YES"),
        ("shop", "orders", "fx_lower", None, "lower(`email`)", None, "A", 1, "BTREE", "YES"),
    ]
    defs = mysql_index_definitions(rows)
    target = "`shop`.`orders`"
    assert defs[("shop", "orders", "PRIMARY")] == f"ALTER TABLE {target} ADD PRIMARY KEY (`id`);"
    assert defs[("shop", "orders", "ix_multi")] == (
        f"CREATE INDEX `ix_multi` ON {target} (`customer_id`, `created_at` DESC);"
    )
    assert defs[("shop", "orders", "uq_code")] == (
        f"CREATE UNIQUE INDEX `uq_code` ON {target} (`co``de`(10)) INVISIBLE;"
    )
    assert (
        defs[("shop", "orders", "ft_note")]
        == f"CREATE FULLTEXT INDEX `ft_note` ON {target} (`note`);"
    )
    assert defs[("shop", "orders", "fx_lower")] == (
        f"CREATE INDEX `fx_lower` ON {target} ((lower(`email`)));"
    )


def test_mysql_primary_and_unique_back_constraints() -> None:
    inventory = read_inventory(mysql_session([]))
    flags = {i["name"]: i["backs_constraint"] for i in inventory["indexes"]}
    assert flags == {"PRIMARY": True, "idx_orders_status": False}
    assert inventory["indexes"][1]["definition"] == (
        "CREATE INDEX `idx_orders_status` ON `shop`.`orders` (`status`);"
    )
