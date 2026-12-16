"""Edição rápida na grade: tabela única, chave e comandos exatos."""

from __future__ import annotations

import pytest

from dbcheckup.editor.edit import (
    Changes,
    EditError,
    TableMeta,
    TableRef,
    build_statements,
    edit_info,
    parse_single_table,
    quote_value,
)

META: TableMeta = {
    "schema": "public",
    "table": "customers",
    "columns": [
        {"name": "id", "type": "integer", "readonly": False, "nullable": False},
        {"name": "name", "type": "text", "readonly": False, "nullable": True},
        {"name": "photo", "type": "bytea", "readonly": True, "nullable": True},
    ],
    "keys": [["id"]],
}


@pytest.mark.parametrize(
    ("sql", "engine", "expected"),
    [
        ("SELECT * FROM customers", "postgresql", TableRef(None, "customers")),
        (
            "select id, name from Customers c where c.id > 3 order by id limit 10;",
            "postgresql",
            TableRef(None, "customers"),
        ),
        ('SELECT * FROM "Shop"."Orders"', "postgresql", TableRef("Shop", "Orders")),
        ("SELECT * FROM `shop`.`Orders` -- x", "mysql", TableRef("shop", "Orders")),
        ("SELECT * FROM Orders", "mysql", TableRef(None, "Orders")),
        ("/* c */ SELECT * FROM t AS x", "postgresql", TableRef(None, "t")),
    ],
)
def test_single_table(sql: str, engine: str, expected: TableRef) -> None:
    assert parse_single_table(sql, engine) == expected  # type: ignore[arg-type]


@pytest.mark.parametrize(
    "sql",
    [
        "SELECT * FROM a JOIN b ON a.id = b.id",
        "SELECT * FROM a, b",
        "SELECT * FROM a UNION SELECT * FROM b",
        "SELECT DISTINCT name FROM a",
        "SELECT name, count(*) FROM a GROUP BY name",
        "SELECT * FROM (SELECT * FROM a) x",
        "SELECT * FROM a WHERE id IN (SELECT id FROM b)",
        "SELECT * FROM a FOR UPDATE",
        "SELECT 1",
        "WITH x AS (SELECT 1) SELECT * FROM x",
        "SELECT * FROM a; SELECT * FROM b",
        "UPDATE a SET x = 1",
        "SELECT * INTO b FROM a",
    ],
)
def test_not_single_table(sql: str) -> None:
    with pytest.raises(EditError) as error:
        parse_single_table(sql, "postgresql")
    assert error.value.code == "no_single_table"


def test_edit_info_needs_plain_columns_and_the_key() -> None:
    assert edit_info(META, ["id", "name"])["editable"] is True
    assert edit_info(META, ["id", "name"])["key"] == ["id"]
    assert edit_info(META, ["name"])["reason"] == "key_not_in_result"
    assert edit_info(META, ["id", "total"])["reason"] == "columns_not_plain"
    assert edit_info(META, ["id", "id"])["reason"] == "columns_not_plain"
    assert edit_info({**META, "keys": []}, ["id"])["reason"] == "no_key"


def test_quote_value() -> None:
    assert quote_value("postgresql", None) == "NULL"
    assert quote_value("postgresql", "o'brien") == "'o''brien'"
    assert quote_value("mysql", "a\\b'") == "'a\\\\b'''"
    assert quote_value("postgresql", 5) == "5"
    assert quote_value("postgresql", True) == "TRUE"
    with pytest.raises(EditError):
        quote_value("postgresql", "a\x00")
    with pytest.raises(EditError):
        quote_value("postgresql", float("nan"))


def test_exact_statements_in_order() -> None:
    changes: Changes = {
        "updates": [{"key": {"id": 2}, "set": {"name": "Zé's"}}],
        "inserts": [{"values": {"id": "9", "name": None}}, {"values": {}}],
        "deletes": [{"key": {"id": 1}}],
    }
    assert build_statements("postgresql", META, ["id"], changes) == [
        'DELETE FROM "public"."customers" WHERE "id" = 1',
        """UPDATE "public"."customers" SET "name" = 'Zé''s' WHERE "id" = 2""",
        """INSERT INTO "public"."customers" ("id", "name") VALUES ('9', NULL)""",
        'INSERT INTO "public"."customers" DEFAULT VALUES',
    ]
    mysql_meta: TableMeta = {**META, "schema": "shop"}
    assert build_statements(
        "mysql", mysql_meta, ["id"], {"updates": [], "inserts": [{"values": {}}], "deletes": []}
    ) == ["INSERT INTO `shop`.`customers` () VALUES ()"]


@pytest.mark.parametrize(
    ("changes", "code"),
    [
        ({"updates": [], "inserts": [], "deletes": []}, "no_changes"),
        (
            {"updates": [{"key": {"id": 1}, "set": {"x": 1}}], "inserts": [], "deletes": []},
            "invalid_column",
        ),
        (
            {"updates": [{"key": {"id": 1}, "set": {"photo": "x"}}], "inserts": [], "deletes": []},
            "readonly_column",
        ),
        (
            {
                "updates": [{"key": {"name": "a"}, "set": {"name": "b"}}],
                "inserts": [],
                "deletes": [],
            },
            "invalid_key",
        ),
        ({"updates": [], "inserts": [], "deletes": [{"key": {"id": None}}]}, "invalid_key"),
    ],
)
def test_invalid_changes(changes: Changes, code: str) -> None:
    with pytest.raises(EditError) as error:
        build_statements("postgresql", META, ["id"], changes)
    assert error.value.code == code


def test_the_key_must_be_a_key_of_the_table() -> None:
    changes: Changes = {"updates": [], "inserts": [], "deletes": [{"key": {"name": "a"}}]}
    with pytest.raises(EditError) as error:
        build_statements("postgresql", META, ["name"], changes)
    assert error.value.code == "invalid_key"
