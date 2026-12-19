"""Inventário de tabelas e índices com sessão simulada, e o comando da ponte."""

from __future__ import annotations

import datetime as dt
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
from dbcheckup.inventory import MAX_TABLES, apply_usage, classify_usage, read_inventory
from dbcheckup.inventory.reader import NotReadOnlyError, _pg_tables_sql, mysql_index_definitions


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
            "free_bytes": None,
            "free_pct": None,
            "stats_updated_at": None,
            "stats_age_days": None,
            "last_used_at": None,
            "last_used_days": None,
            "inserts": None,
            "updates": None,
            "deletes": None,
            "usage_status": "unknown",
            "usage_window_days": None,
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


# as duas últimas colunas: DATA_FREE e engine
MY_TABLE = (
    "shop",
    "orders",
    20000,
    1_589_248,
    5_242_880,
    6_832_128,
    0,
    12,
    1,
    5,
    2_097_152,
    "InnoDB",
)
MY_INDEXES = [
    ("shop", "orders", "PRIMARY", "id", 1, 1, 12),
    ("shop", "orders", "idx_orders_status", "status", 0, 0, 0),
]


MY_INDEX_COLUMNS = [
    ("shop", "orders", "PRIMARY", "id", None, None, "A", 0, "BTREE", "YES"),
    ("shop", "orders", "idx_orders_status", "status", None, None, "A", 1, "BTREE", "YES"),
]


MY_TABLE_STATS = [("shop", "orders", "2026-11-01T03:00:00", 45)]


def mysql_session(
    sizes: list[tuple[Any, ...]] | Exception,
    table_stats: list[tuple[Any, ...]] | Exception | None = None,
) -> ScriptedSession:
    return ScriptedSession(
        {
            "information_schema.tables": [MY_TABLE],
            "innodb_table_stats": MY_TABLE_STATS if table_stats is None else table_stats,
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


def test_mysql_table_maintenance_columns() -> None:
    inventory = read_inventory(mysql_session([]))
    table = inventory["tables"][0]
    assert table["free_bytes"] == 2_097_152
    # 2 MiB livres de 6,5 MiB de dados e índices mais os 2 MiB livres
    assert table["free_pct"] == 23.5
    assert table["stats_updated_at"] == "2026-11-01T03:00:00"
    assert table["stats_age_days"] == 45
    assert inventory["table_stats_available"] is True


def test_mysql_without_permission_on_table_stats_keeps_the_rest() -> None:
    denied = DbAccessError(ErrorKind.PERMISSION_DENIED, "SELECT command denied")
    inventory = read_inventory(mysql_session([], denied))
    table = inventory["tables"][0]
    assert inventory["table_stats_available"] is False
    assert table["stats_updated_at"] is None
    assert table["stats_age_days"] is None
    assert table["free_bytes"] == 2_097_152


def test_mysql_table_without_innodb_stats_has_no_date() -> None:
    inventory = read_inventory(mysql_session([], []))
    assert inventory["tables"][0]["stats_updated_at"] is None
    assert inventory["table_stats_available"] is True


def test_postgres_has_no_mysql_maintenance_columns() -> None:
    table = read_inventory(pg_session())["tables"][0]
    assert table["free_bytes"] is None
    assert table["free_pct"] is None
    assert table["stats_updated_at"] is None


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


# --- uso recente ------------------------------------------------------------------------


def _days_ago(n: int) -> str:
    return (dt.date.today() - dt.timedelta(days=n)).isoformat()


def test_classify_usage_thresholds() -> None:
    """Ativa até 30 dias, parada até o limite, inativa acima dele."""
    assert classify_usage(0, 400) == "active"
    assert classify_usage(30, 400) == "active"
    assert classify_usage(31, 400) == "idle"
    assert classify_usage(60, 400) == "idle"
    assert classify_usage(61, 400) == "inactive"
    # os limites vêm do usuário
    assert classify_usage(61, 400, inactivity_days=90) == "idle"
    assert classify_usage(10, 400, active_days=5) == "idle"


def test_classify_usage_without_any_recorded_use() -> None:
    """Sem uso desde um reset recente não dá para afirmar inatividade."""
    assert classify_usage(None, 10) == "insufficient"
    assert classify_usage(None, 59) == "insufficient"
    assert classify_usage(None, 60) == "inactive"
    assert classify_usage(None, 400) == "inactive"
    assert classify_usage(None, None) == "unknown"


def pg_usage_session(since: str) -> ScriptedSession:
    table = (*PG_TABLE, None, None, None, None, 10, 5, 1)  # nunca usada
    head = ("public", "customers", 10, 1, 1, 2, 0, 0, True, 1, None, None)
    used = (*head, "2026-12-10 10:00", 6, 100, 20, 3)
    idx_old = (*PG_INDEX, "2026-09-01 08:00", 106)
    return pg_session(
        **{
            "pg_stat_user_tables": [table, used],
            "pg_stat_user_indexes": [idx_old],
            "pg_stat_database": [(since,)],
        }
    )


def test_postgres_usage_columns_and_status() -> None:
    """Data do último uso, contagens e selo por tabela e índice."""
    inventory = apply_usage(read_inventory(pg_usage_session(_days_ago(400))), {})
    assert inventory["usage_supported"] is True
    assert inventory["stats_since_days"] == 400
    never, recent = inventory["tables"]
    assert (never["last_used_at"], never["usage_status"]) == (None, "inactive")
    assert never["inserts"] == 10
    assert (recent["last_used_at"], recent["last_used_days"]) == ("2026-12-10 10:00", 6)
    assert (recent["inserts"], recent["updates"], recent["deletes"]) == (100, 20, 3)
    assert recent["usage_status"] == "active"
    index = inventory["indexes"][0]
    assert (index["last_used_days"], index["usage_status"]) == (106, "inactive")


def test_postgres_recent_reset_gives_insufficient_data() -> None:
    inventory = apply_usage(read_inventory(pg_usage_session(_days_ago(5))), {})
    never = inventory["tables"][0]
    assert never["usage_status"] == "insufficient"


def test_user_limits_change_the_status() -> None:
    inventory = read_inventory(pg_usage_session(_days_ago(400)))
    apply_usage(inventory, {"inactivity_days": 200})
    assert inventory["indexes"][0]["usage_status"] == "idle"


def test_postgres_before_16_asks_without_last_use_columns() -> None:
    seen: list[str] = []

    class Spy(ScriptedSession):
        def fetch_all(self, sql: str, params: tuple[Any, ...] = ()) -> list[tuple[Any, ...]]:
            seen.append(sql)
            return super().fetch_all(sql, params)

    session = Spy(
        {
            "pg_stat_user_tables": [PG_TABLE],
            "pg_stat_user_indexes": [PG_INDEX],
            "pg_stat_database": [("2026-12-01",)],
        },
        version=parse_postgres_version(150004),
    )
    inventory = apply_usage(read_inventory(session), {})
    assert inventory["usage_supported"] is False
    assert not any("last_seq_scan" in sql or "last_idx_scan" in sql for sql in seen)
    assert {i["usage_status"] for i in (*inventory["tables"], *inventory["indexes"])} == {"unknown"}
    assert "greatest(s.last_seq_scan, s.last_idx_scan)" in _pg_tables_sql(True)


class _NoPerfSchemaSession(ScriptedSession):
    """Usuário sem SELECT em performance_schema (categoria Leitura): toda leitura dele é negada."""

    def __init__(self) -> None:
        answers = {k: v for k, v in mysql_session([]).answers.items() if k != "Uptime"}
        super().__init__(answers, version=parse_mysql_version("8.0.42"))
        self.sql_seen: list[str] = []

    def fetch_all(self, sql: str, params: tuple[Any, ...] = ()) -> list[tuple[Any, ...]]:
        self.sql_seen.append(sql)
        if "performance_schema." in sql:
            raise DbAccessError(ErrorKind.PERMISSION_DENIED, "SELECT command denied")
        return super().fetch_all(sql, params)


def test_mysql_without_performance_schema_still_lists_tables_and_indexes() -> None:
    """O Inventário é da categoria Leitura; sem performance_schema fica só parcial."""
    session = _NoPerfSchemaSession()
    inventory = read_inventory(session)
    assert [t["name"] for t in inventory["tables"]] == ["orders"]
    assert len(inventory["indexes"]) == 2
    assert inventory["stats_since"] is None
    # a segunda tentativa não toca no performance_schema
    retries = [s for s in session.sql_seen if "WHERE FALSE" in s]
    assert retries
    assert all("performance_schema.table_io" not in s for s in retries)
