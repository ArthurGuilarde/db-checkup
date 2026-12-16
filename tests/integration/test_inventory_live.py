"""Inventário de tabelas e índices contra o banco de exemplo."""

from __future__ import annotations

from dbcheckup.dbaccess import ConnectionParams, open_session
from dbcheckup.inventory import read_inventory
from testenv.settings import SampleDatabase


def test_inventory_lists_sample_tables_and_indexes(any_db: SampleDatabase) -> None:
    session = open_session(
        ConnectionParams(
            engine="postgresql" if any_db.engine == "postgresql" else "mysql",
            host=any_db.host,
            port=any_db.port,
            username=any_db.user,
            password=any_db.password,
            database=any_db.database,
        )
    )
    try:
        inventory = read_inventory(session)
    finally:
        session.close()
    tables = {t["name"]: t for t in inventory["tables"]}
    assert {"orders", "customers", "order_items", "audit_log"} <= set(tables)
    assert tables["audit_log"]["has_primary_key"] is False
    assert tables["orders"]["has_primary_key"] is True
    assert tables["orders"]["total_bytes"] > 0
    assert tables["orders"]["index_count"] >= 5
    indexes = {i["name"]: i for i in inventory["indexes"]}
    status = indexes["idx_orders_status_created"]
    assert status["columns"] == "status, created_at"
    assert status["table"] == "orders"
    assert not status["is_unique"]
    # o ambiente de teste dá permissão em mysql.innodb_index_stats: tamanho de todo índice
    assert inventory["index_sizes_available"] is True
    assert all(i["bytes"] is not None and i["bytes"] > 0 for i in inventory["indexes"])
    assert inventory["stats_since"]
    assert inventory["truncated"] is False
