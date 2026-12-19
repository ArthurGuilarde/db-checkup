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
from dbcheckup.schema import MAX_SCHEMA_TABLES, read_neighbors, read_schema, read_schema_names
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


# --- Árvore leve de nomes e seleção -----------------------------------------------------

NAMES_ROWS = [("public", "customers"), ("public", "orders"), ("sales", "invoices")]


def test_postgres_names_are_light_and_grouped_by_schema() -> None:
    """Só nomes, agrupados por schema, numa consulta sem colunas nem DDL."""
    session = Scripted(
        {
            "SELECT current_database()": [("shop",)],
            "ORDER BY n.nspname, c.relname\nLIMIT": NAMES_ROWS,
        },
        parse_postgres_version(170012),
    )
    names = read_schema_names(session)
    assert names["engine"] == "postgresql"
    assert names["database"] == "shop"
    assert names["schemas"] == [
        {"name": "public", "tables": ["customers", "orders"]},
        {"name": "sales", "tables": ["invoices"]},
    ]
    assert names["truncated"] is False


def test_mysql_names_group_by_database() -> None:
    """No MySQL: os schemas são os bancos."""
    session = Scripted(
        {"information_schema.tables": [("shop", "orders"), ("shop", "items")]},
        parse_mysql_version("8.0.40"),
    )
    names = read_schema_names(session)
    assert names["schemas"] == [{"name": "shop", "tables": ["orders", "items"]}]


def test_names_refuse_session_that_can_write() -> None:
    session = Scripted({}, parse_postgres_version(170012), read_only=False)
    with pytest.raises(NotReadOnlyError):
        read_schema_names(session)


def test_bridge_returns_names(monkeypatch: pytest.MonkeyPatch) -> None:
    session = Scripted(
        {"SELECT current_database()": [("shop",)], "ORDER BY n.nspname, c.relname": NAMES_ROWS},
        parse_postgres_version(170012),
    )
    monkeypatch.setattr("dbcheckup.bridge.commands.open_session", lambda _: session)
    api = BridgeApi()
    cid = api.call("connections.create", {"connection": FORM, "password": "p"})["result"]["id"]
    res = api.call("schema.names", {"id": cid})
    assert res["ok"] is True, res
    assert res["result"]["names"]["schemas"][1]["tables"] == ["invoices"]
    assert session.closed


def test_selection_is_saved_per_connection_and_forgotten_with_it() -> None:
    """A seleção fica lembrada por conexão."""
    api = BridgeApi()
    a = api.call("connections.create", {"connection": FORM, "password": "p"})["result"]["id"]
    b = api.call("connections.create", {"connection": {**FORM, "name": "B"}, "password": "p"})[
        "result"
    ]["id"]
    assert api.call("er.get_selection", {"id": a})["result"]["tables"] == []
    saved = api.call(
        "er.save_selection",
        {"id": a, "tables": ["public.orders", "public.orders", "sales.invoices"]},
    )
    assert saved["result"]["tables"] == ["public.orders", "sales.invoices"]
    api.call("er.save_selection", {"id": b, "tables": ["public.x"]})
    assert BridgeApi().call("er.get_selection", {"id": a})["result"]["tables"] == [
        "public.orders",
        "sales.invoices",
    ]
    api.call("connections.delete", {"id": a})
    assert api.call("er.get_selection", {"id": a})["result"]["tables"] == []
    assert api.call("er.get_selection", {"id": b})["result"]["tables"] == ["public.x"]


@pytest.mark.parametrize("tables", [[1], [""], [None], "public.orders"])
def test_invalid_selection_is_refused(tables: Any) -> None:
    api = BridgeApi()
    cid = api.call("connections.create", {"connection": FORM, "password": "p"})["result"]["id"]
    res = api.call("er.save_selection", {"id": cid, "tables": tables})
    assert res["error"]["code"] == "invalid_params"


# --- ler só as tabelas marcadas e avisar o que passou do limite -----------------------


def test_without_selection_reads_everything() -> None:
    schema = read_schema(pg_session())
    assert schema["total_tables"] == len(PG_TABLES)
    assert schema["omitted"] == 0
    assert schema["truncated"] is False


def test_with_selection_reads_only_the_marked_tables() -> None:
    schema = read_schema(pg_session(), {"public.customers"})
    assert [f"{t['schema']}.{t['name']}" for t in schema["tables"]] == ["public.customers"]
    assert schema["total_tables"] == 1
    assert schema["relations"] == []


def test_bridge_passes_the_selection(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("dbcheckup.bridge.commands.open_session", lambda params: pg_session())
    api = BridgeApi()
    cid = api.call("connections.create", {"connection": FORM, "password": "p"})["result"]["id"]
    res = api.call("schema.read", {"id": cid, "tables": ["public.customers"]})
    assert res["ok"] is True, res
    assert [t["name"] for t in res["result"]["schema"]["tables"]] == ["customers"]
    bad = api.call("schema.read", {"id": cid, "tables": "public.customers"})
    assert bad["ok"] is False


def test_and_ca4_above_the_limit_counts_what_was_left_out() -> None:
    extra = 37
    many = [("public", f"t{i:05}", i) for i in range(MAX_SCHEMA_TABLES + extra)]
    schema = read_schema(pg_session(**{"SELECT n.nspname, c.relname, c.oid": many}))
    assert schema["truncated"] is True
    assert len(schema["tables"]) == MAX_SCHEMA_TABLES
    assert schema["total_tables"] == MAX_SCHEMA_TABLES + extra
    assert schema["omitted"] == extra


def test_choosing_a_few_tables_fits_under_the_limit() -> None:
    many = [("public", f"t{i:05}", i) for i in range(MAX_SCHEMA_TABLES + 50)]
    schema = read_schema(
        pg_session(**{"SELECT n.nspname, c.relname, c.oid": many}),
        {"public.t00001", "public.t02040"},
    )
    assert schema["truncated"] is False
    assert schema["omitted"] == 0
    assert len(schema["tables"]) == 2


# --- vizinhos por FK, um salto por vez, e leitura filtrada no MySQL ---------------------


class Recording(Scripted):
    def __init__(self, *args: Any, **kwargs: Any) -> None:
        super().__init__(*args, **kwargs)
        self.calls: list[tuple[str, tuple[Any, ...]]] = []

    def fetch_all(self, sql: str, params: tuple[Any, ...] = ()) -> list[tuple[Any, ...]]:
        self.calls.append((sql, params))
        return super().fetch_all(sql, params)


def test_postgres_neighbors_both_directions_and_exact_pairs() -> None:

    rows = [
        ("orders_customer_fkey", "public", "orders", "public", "customers"),
        ("profiles_customer_fkey", "public", "profiles", "public", "customers"),
        # o filtro schemas x nomes é largo: este par não é das tabelas pedidas
        ("x_fkey", "sales", "orders", "sales", "other"),
    ]
    session = Recording({"k.contype = 'f'": rows}, parse_postgres_version(170012))
    edges = read_neighbors(session, {"public.customers", "sales.invoices"})
    assert [(e["child_table"], e["parent_table"]) for e in edges] == [
        ("orders", "customers"),
        ("profiles", "customers"),
    ]
    sql, params = session.calls[0]
    assert "ANY(%s)" in sql
    assert params == (
        ["public", "sales"],
        ["customers", "invoices"],
        ["public", "sales"],
        ["customers", "invoices"],
    )


def test_mysql_neighbors_use_referential_constraints() -> None:

    rows = [("FK_DM_CLIENTE", "BASE", "TB_CLIENTE_DM", "BASE", "TB_CLIENTE")]
    session = Recording({"referential_constraints r": rows}, parse_mysql_version("8.0.42"))
    edges = read_neighbors(session, {"BASE.TB_CLIENTE"})
    assert edges == [
        {
            "name": "FK_DM_CLIENTE",
            "child_schema": "BASE",
            "child_table": "TB_CLIENTE_DM",
            "parent_schema": "BASE",
            "parent_table": "TB_CLIENTE",
        }
    ]
    sql, params = session.calls[0]
    assert "{s}" not in sql
    assert "{n}" not in sql
    assert params == ("BASE", "TB_CLIENTE", "BASE", "TB_CLIENTE")


def test_neighbors_refuse_session_that_can_write() -> None:

    with pytest.raises(NotReadOnlyError):
        read_neighbors(Scripted({}, parse_mysql_version("8.0.42"), read_only=False), {"a.b"})


def test_mysql_marked_read_filters_information_schema() -> None:
    answers = mysql_session().answers
    session = Recording(answers, parse_mysql_version("8.4.13"))
    schema = read_schema(session, {"shop.orders"})
    assert [t["name"] for t in schema["tables"]] == ["orders"]
    filtered = [(sql, p) for sql, p in session.calls if "SHOW CREATE" not in sql]
    assert filtered
    assert all(p == ("shop", "orders") for _, p in filtered)
    assert all("table_schema IN (%s) AND" in sql for sql, _ in filtered)


def test_mysql_full_read_has_no_filter() -> None:
    session = Recording(mysql_session().answers, parse_mysql_version("8.4.13"))
    read_schema(session)
    assert all(p == () for _, p in session.calls)


def test_bridge_returns_edges(monkeypatch: pytest.MonkeyPatch) -> None:
    session = Recording(
        {"k.contype = 'f'": [("orders_customer_fkey", "public", "orders", "public", "customers")]},
        parse_postgres_version(170012),
    )
    monkeypatch.setattr("dbcheckup.bridge.commands.open_session", lambda params: session)
    api = BridgeApi()
    cid = api.call("connections.create", {"connection": FORM, "password": "p"})["result"]["id"]
    res = api.call("schema.neighbors", {"id": cid, "tables": ["public.customers"]})
    assert res["ok"] is True, res
    assert res["result"]["edges"][0]["child_table"] == "orders"
    bad = api.call("schema.neighbors", {"id": cid, "tables": "public.customers"})
    assert bad["ok"] is False
