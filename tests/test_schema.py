"""Esquema do banco com sessão simulada, e o comando da ponte."""
# ruff: noqa: E501 - linhas de dados de catálogo simulado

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
from dbcheckup.schema import MAX_SCHEMA_TABLES, read_schema
from dbcheckup.schema.reader import NotReadOnlyError


class Scripted:
    def __init__(
        self,
        answers: dict[str, list[tuple[Any, ...]] | Exception],
        version: ServerVersion,
        *,
        read_only: bool = True,
    ) -> None:
        self.answers = answers
        self._version = version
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


PG_TABLES = [("public", "customers", 1), ("public", "orders", 2), ("public", "profiles", 3)]
PG_COLUMNS = [
    ("public", "customers", "id", "bigint", False, None, "a", ""),
    ("public", "customers", "name", "text", False, None, "", ""),
    ("public", "orders", "id", "bigint", False, "nextval('orders_id_seq'::regclass)", "", ""),
    ("public", "orders", "customer_id", "bigint", True, None, "", ""),
    ("public", "orders", "total", "numeric", False, "(1 + 1)", "", "s"),
    ("public", "profiles", "customer_id", "bigint", False, None, "", ""),
]
PG_CONSTRAINTS = [
    ("customers_pkey", "p", "public", "customers", ["id"], None, None, None, "PRIMARY KEY (id)", "a", "a"),
    ("orders_pkey", "p", "public", "orders", ["id"], None, None, None, "PRIMARY KEY (id)", "a", "a"),
    (
        "orders_customer_fkey", "f", "public", "orders", ["customer_id"],
        "public", "customers", ["id"], "FOREIGN KEY (customer_id) REFERENCES customers(id)", "c", "a",
    ),
    (
        "profiles_customer_fkey", "f", "public", "profiles", ["customer_id"],
        "public", "customers", ["id"], "FOREIGN KEY (customer_id) REFERENCES customers(id)", "a", "a",
    ),
]  # fmt: skip
PG_INDEXES = [
    ("public", "customers", "customers_pkey", "id", True, True, "CREATE UNIQUE INDEX customers_pkey ON public.customers USING btree (id);", True),
    ("public", "orders", "ix_orders_customer", "customer_id", False, False, "CREATE INDEX ix_orders_customer ON public.orders USING btree (customer_id);", False),
    ("public", "profiles", "uq_profiles_customer", "customer_id", False, True, "CREATE UNIQUE INDEX uq_profiles_customer ON public.profiles USING btree (customer_id);", False),
]  # fmt: skip


def pg_session(**change: Any) -> Scripted:
    answers: dict[str, list[tuple[Any, ...]] | Exception] = {
        "SELECT n.nspname, c.relname, c.oid": PG_TABLES,
        "format_type": PG_COLUMNS,
        "pg_get_constraintdef(k.oid)": PG_CONSTRAINTS,
        "i.indisprimary": PG_INDEXES,
    }
    answers.update(change)
    return Scripted(answers, parse_postgres_version(170012))


def test_postgres_schema_tables_columns_and_keys() -> None:
    schema = read_schema(pg_session())
    tables = {t["name"]: t for t in schema["tables"]}
    assert schema["engine"] == "postgresql"
    assert tables["orders"]["primary_key"] == ["id"]
    cols = {c["name"]: c for c in tables["orders"]["columns"]}
    assert cols["id"]["is_primary"]
    assert not cols["id"]["is_foreign"]
    assert cols["customer_id"]["is_foreign"]
    assert cols["customer_id"]["nullable"]
    assert [i["name"] for i in tables["orders"]["indexes"]] == ["ix_orders_customer"]


def test_postgres_relation_cardinality() -> None:
    relations = {r["name"]: r for r in read_schema(pg_session())["relations"]}
    orders = relations["orders_customer_fkey"]
    # coluna que aceita nulo: o pedido pode não ter cliente; um cliente tem muitos pedidos
    assert orders["parent_optional"] is True
    assert orders["child_many"] is True
    assert orders["on_delete"] == "CASCADE"
    profiles = relations["profiles_customer_fkey"]
    # coluna obrigatória e única: um perfil para um cliente
    assert profiles["parent_optional"] is False
    assert profiles["child_many"] is False
    assert profiles["on_delete"] == "NO ACTION"


def test_postgres_ddl_is_built_from_catalog() -> None:
    tables = {t["name"]: t for t in read_schema(pg_session())["tables"]}
    assert tables["customers"]["ddl"] == (
        'CREATE TABLE "public"."customers" (\n'
        '    "id" bigint GENERATED ALWAYS AS IDENTITY NOT NULL,\n'
        '    "name" text NOT NULL,\n'
        '    CONSTRAINT "customers_pkey" PRIMARY KEY (id)\n'
        ");"
    )
    ddl = tables["orders"]["ddl"]
    assert "DEFAULT nextval('orders_id_seq'::regclass) NOT NULL" in ddl
    assert '"total" numeric GENERATED ALWAYS AS ((1 + 1)) STORED NOT NULL' in ddl
    assert "CREATE INDEX ix_orders_customer ON public.orders" in ddl
    # índice que sustenta constraint não vira CREATE INDEX à parte
    assert "CREATE UNIQUE INDEX customers_pkey" not in tables["customers"]["ddl"]


def test_postgres_array_columns_may_arrive_as_text() -> None:
    constraints = [
        (
            *PG_CONSTRAINTS[2][:4],
            "{customer_id}",
            *PG_CONSTRAINTS[2][5:7],
            "{id}",
            *PG_CONSTRAINTS[2][8:],
        )
    ]
    schema = read_schema(pg_session(**{"pg_get_constraintdef(k.oid)": constraints}))
    assert schema["relations"][0]["child_columns"] == ["customer_id"]
    assert schema["relations"][0]["parent_columns"] == ["id"]


def test_relations_to_tables_outside_the_list_are_dropped() -> None:
    schema = read_schema(pg_session(**{"SELECT n.nspname, c.relname, c.oid": PG_TABLES[1:]}))
    assert schema["relations"] == [
        r for r in schema["relations"] if r["parent_table"] != "customers"
    ]


def test_large_databases_are_cut_and_flagged() -> None:
    many = [("public", f"t{i:05}", i) for i in range(MAX_SCHEMA_TABLES + 1)]
    schema = read_schema(pg_session(**{"SELECT n.nspname, c.relname, c.oid": many}))
    assert schema["truncated"] is True
    assert len(schema["tables"]) == MAX_SCHEMA_TABLES


def test_refuses_session_that_can_write() -> None:
    session = Scripted({}, parse_postgres_version(170012), read_only=False)
    with pytest.raises(NotReadOnlyError):
        read_schema(session)


MY_COLUMNS = [
    ("shop", "customers", "id", "bigint", False, None),
    ("shop", "orders", "id", "bigint", False, None),
    ("shop", "orders", "customer_id", "bigint", False, None),
    ("shop", "orders", "status", "varchar(20)", False, "new"),
]
MY_INDEXES = [
    ("shop", "customers", "PRIMARY", "id", 1, 1),
    ("shop", "orders", "PRIMARY", "id", 1, 1),
    ("shop", "orders", "ix_customer", "customer_id", 0, 0),
]


def mysql_session(**change: Any) -> Scripted:
    answers: dict[str, list[tuple[Any, ...]] | Exception] = {
        "SELECT t.table_schema, t.table_name\n": [("shop", "customers"), ("shop", "orders")],
        "c.column_type": MY_COLUMNS,
        "referential_constraints": [
            ("fk_orders_customer", "shop", "orders", "customer_id", "shop", "customers", "id", "RESTRICT", "NO ACTION")
        ],
        "s.expression": [
            ("shop", "customers", "PRIMARY", "id", None, None, "A", 0, "BTREE", "YES"),
            ("shop", "orders", "PRIMARY", "id", None, None, "A", 0, "BTREE", "YES"),
            ("shop", "orders", "ix_customer", "customer_id", None, None, "A", 1, "BTREE", "YES"),
        ],
        "GROUP_CONCAT": MY_INDEXES,
        "SHOW CREATE TABLE `shop`.`customers`": [("customers", "CREATE TABLE `customers` (\n  `id` bigint\n)")],
        "SHOW CREATE TABLE `shop`.`orders`": [("orders", "CREATE TABLE `orders` (\n  `id` bigint\n)")],
    }  # fmt: skip
    answers.update(change)
    return Scripted(answers, parse_mysql_version("8.4.13"))


def test_mysql_schema_and_ddl_from_show_create_table() -> None:
    schema = read_schema(mysql_session())
    tables = {t["name"]: t for t in schema["tables"]}
    assert schema["engine"] == "mysql"
    assert tables["orders"]["primary_key"] == ["id"]
    assert tables["orders"]["ddl"].endswith(");")
    assert tables["orders"]["columns"][2]["default"] == "new"
    assert tables["orders"]["indexes"][1]["definition"].startswith("CREATE INDEX `ix_customer`")
    relation = schema["relations"][0]
    assert relation["name"] == "fk_orders_customer"
    assert relation["child_many"] is True
    assert relation["parent_optional"] is False
    assert relation["on_delete"] == "RESTRICT"


def test_mysql_unique_foreign_key_is_one_to_one() -> None:
    indexes = [*MY_INDEXES[:2], ("shop", "orders", "uq_customer", "customer_id", 0, 1)]
    relation = read_schema(mysql_session(GROUP_CONCAT=indexes))["relations"][0]
    assert relation["child_many"] is False


FORM = {
    "name": "PG",
    "engine": "postgresql",
    "host": "localhost",
    "port": 5432,
    "username": "u",
    "database": "shop",
}


def test_bridge_returns_schema(monkeypatch: pytest.MonkeyPatch) -> None:
    session = pg_session()
    opened: list[Any] = []

    def fake_open(params: Any) -> Scripted:
        opened.append(params)
        return session

    monkeypatch.setattr("dbcheckup.bridge.commands.open_session", fake_open)
    api = BridgeApi()
    cid = api.call("connections.create", {"connection": FORM, "password": "p"})["result"]["id"]
    res = api.call("schema.read", {"id": cid})
    assert res["ok"] is True, res
    assert opened[0].read_only is True
    assert session.closed
    assert res["result"]["schema"]["relations"][0]["child_table"] == "orders"
    assert res["result"]["read_at"].endswith("+00:00")


def test_bridge_explains_schema_errors(monkeypatch: pytest.MonkeyPatch) -> None:
    session = pg_session(**{"format_type": DbAccessError(ErrorKind.TIMEOUT, "57014")})
    monkeypatch.setattr("dbcheckup.bridge.commands.open_session", lambda _: session)
    api = BridgeApi()
    cid = api.call("connections.create", {"connection": FORM})["result"]["id"]
    assert api.call("schema.read", {"id": cid})["error"]["code"] == "password_required"
    res = api.call("schema.read", {"id": cid, "password": "x"})
    assert res["error"]["code"] == "timeout"
    assert session.closed


def test_positions_are_saved_per_connection_and_forgotten_with_it() -> None:
    api = BridgeApi()
    a = api.call("connections.create", {"connection": FORM, "password": "p"})["result"]["id"]
    b = api.call("connections.create", {"connection": {**FORM, "name": "B"}, "password": "p"})[
        "result"
    ]["id"]
    assert api.call("er.get_positions", {"id": a})["result"]["positions"] == {}
    saved = api.call("er.save_positions", {"id": a, "positions": {"public.orders": [10, 20.5]}})
    assert saved["result"]["positions"] == {"public.orders": [10.0, 20.5]}
    api.call("er.save_positions", {"id": b, "positions": {"public.orders": [1, 2]}})
    # outro processo (o app aberto de novo) lê as mesmas posições
    assert BridgeApi().call("er.get_positions", {"id": a})["result"]["positions"] == {
        "public.orders": [10.0, 20.5]
    }
    api.call("connections.delete", {"id": a})
    assert api.call("er.get_positions", {"id": a})["result"]["positions"] == {}
    assert api.call("er.get_positions", {"id": b})["result"]["positions"] == {
        "public.orders": [1.0, 2.0]
    }


@pytest.mark.parametrize(
    "positions",
    [
        {"t": [1]},
        {"t": ["a", "b"]},
        {"t": [float("inf"), 0]},
        {"t": [True, 0]},
        {"t": [10_000_000, 0]},
        {"": [0, 0]},
        {"t": "x"},
    ],
)
def test_invalid_positions_are_refused(positions: dict[str, Any]) -> None:
    api = BridgeApi()
    cid = api.call("connections.create", {"connection": FORM, "password": "p"})["result"]["id"]
    res = api.call("er.save_positions", {"id": cid, "positions": positions})
    assert res["error"]["code"] == "invalid_params"
    assert api.call("er.get_positions", {"id": cid})["result"]["positions"] == {}
