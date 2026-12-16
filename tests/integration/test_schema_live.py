"""Esquema do banco contra o banco de exemplo."""

from __future__ import annotations

from dbcheckup.dbaccess import ConnectionParams, open_session
from dbcheckup.schema import SchemaView, read_schema
from testenv.settings import SampleDatabase


def _read(db: SampleDatabase) -> SchemaView:
    session = open_session(
        ConnectionParams(
            engine="postgresql" if db.engine == "postgresql" else "mysql",
            host=db.host,
            port=db.port,
            username=db.user,
            password=db.password,
            database=db.database,
        )
    )
    try:
        return read_schema(session)
    finally:
        session.close()


def test_schema_has_tables_columns_and_keys(any_db: SampleDatabase) -> None:
    schema = _read(any_db)
    tables = {t["name"]: t for t in schema["tables"]}
    assert {"orders", "customers", "order_items", "audit_log", "categories"} <= set(tables)
    orders = tables["orders"]
    columns = {c["name"]: c for c in orders["columns"]}
    assert orders["primary_key"] == ["id"]
    assert columns["id"]["is_primary"] is True
    assert columns["customer_id"]["is_foreign"] is True
    assert columns["customer_id"]["nullable"] is False
    assert columns["status"]["default"] is not None
    assert tables["audit_log"]["primary_key"] == []
    assert tables["order_items"]["primary_key"] == ["order_id", "product_id"]
    assert {i["name"] for i in orders["indexes"]} >= {"idx_orders_status_created"}


def test_schema_relations_carry_cardinality(any_db: SampleDatabase) -> None:
    schema = _read(any_db)
    by_pair = {(r["child_table"], r["parent_table"]): r for r in schema["relations"]}
    assert {
        ("orders", "customers"),
        ("order_items", "orders"),
        ("order_items", "products"),
        ("products", "categories"),
        ("categories", "categories"),
    } <= set(by_pair)
    orders_customer = by_pair[("orders", "customers")]
    assert orders_customer["child_columns"] == ["customer_id"]
    assert orders_customer["parent_columns"] == ["id"]
    assert orders_customer["child_many"] is True  # um cliente tem muitos pedidos
    assert orders_customer["parent_optional"] is False  # customer_id NOT NULL
    assert by_pair[("categories", "categories")]["parent_optional"] is True  # parent_id aceita nulo
    assert by_pair[("order_items", "orders")]["on_delete"] == "CASCADE"


def test_schema_ddl_is_faithful(any_db: SampleDatabase) -> None:
    schema = _read(any_db)
    orders = next(t for t in schema["tables"] if t["name"] == "orders")
    assert orders["ddl"].startswith("CREATE TABLE")
    assert "customer_id" in orders["ddl"]
    assert "idx_orders_status_created" in orders["ddl"]
