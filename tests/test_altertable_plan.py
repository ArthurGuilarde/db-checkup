"""Plano da alteração de tabela: tipos, comandos, risco e bloqueios, sem banco."""

from __future__ import annotations

from typing import Any

import pytest

from dbcheckup.altertable import build_plan, parse_changes, table_design
from dbcheckup.altertable.model import (
    ColumnInfo,
    DesignError,
    IndexInfo,
    TableInfo,
    TargetType,
    msg,
)
from dbcheckup.altertable.mysql_column import column_definitions, parse_definition
from dbcheckup.altertable.types import (
    UnsafeTextError,
    conversion_risk,
    parse_default,
    parse_type,
)

DDL = """CREATE TABLE `t` (
  `id` int NOT NULL AUTO_INCREMENT,
  `nome` varchar(20) CHARACTER SET utf8mb4 COLLATE utf8mb4_bin \
NOT NULL DEFAULT 'a''b' COMMENT 'x, y',
  `quando` datetime DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP,
  `ponto` point NOT NULL /*!80003 SRID 4326 */,
  `n` int DEFAULT NULL /*!80023 INVISIBLE */,
  PRIMARY KEY (`id`)
) ENGINE=InnoDB"""


def mysql_info(**over: Any) -> TableInfo:
    definitions = column_definitions(DDL)

    def column(name: str, kind: str, nullable: bool, default: str | None = None) -> ColumnInfo:
        return ColumnInfo(name, kind, nullable, default, definition=definitions[name])

    columns = [
        column("id", "int", False),
        column("nome", "varchar(20)", False, "'a''b'"),
        column("quando", "datetime", True, "CURRENT_TIMESTAMP"),
        column("ponto", "point", False),
        column("n", "int", True),
    ]
    columns[0].is_primary = columns[0].auto_increment = True
    base: dict[str, Any] = {
        "engine": "mysql",
        "version": "8.0.46",
        "major": 8,
        "schema": "loja",
        "table": "t",
        "rows_estimate": 10,
        "bytes": 16384,
        "columns": columns,
        "indexes": [
            IndexInfo("PRIMARY", ["id"], True, True),
            IndexInfo("i_n", ["n"], False, False),
        ],
    }
    return TableInfo(**{**base, **over})


def pg_info(columns: list[ColumnInfo], targets: dict[str, TargetType] | None = None) -> TableInfo:
    return TableInfo(
        "postgresql", "16.0", 16, "public", "t", 10, 8192, columns, [], targets=targets or {}
    )


def plan(info: TableInfo, columns: Any = (), indexes: Any = (), wait: int = 5) -> Any:
    data = {"columns": list(columns), "indexes": list(indexes), "lock_wait_s": wait}
    return build_plan(info, parse_changes(data))


def index(name: str, *columns: str, **extra: Any) -> dict[str, Any]:
    return {"name": name, "columns": [{"name": c, "desc": False} for c in columns], **extra}


def codes(items: list[Any]) -> list[str]:
    return [i["code"] for i in items]


@pytest.mark.parametrize(
    "text",
    [
        "int; DROP TABLE x",
        "int -- x",
        "int /* x */",
        "int # x",
        "varchar(10",
        "varchar(10))",
        "int, DROP COLUMN b",
        "int USING 1",
        "int NOT NULL",
        "int DEFAULT 1",
        "varchar(10) CHARACTER SET latin1",
        "int AUTO_INCREMENT",
        "int FIRST",
        "serial",
        "enum('a\\')",
        "varchar('10')",
        "",
    ],
)
@pytest.mark.parametrize("engine", ["mysql", "postgresql"])
def test_type_text_cannot_smuggle_sql(engine: str, text: str) -> None:
    """ponto e vírgula, comentário ou parênteses sem par são recusados."""
    with pytest.raises(UnsafeTextError):
        parse_type(engine, text)  # type: ignore[arg-type]


@pytest.mark.parametrize(
    ("engine", "typed", "same"),
    [
        ("mysql", "INTEGER", "int(11)"),
        ("mysql", "bool", "tinyint"),
        ("mysql", "numeric(8)", "decimal(8,0)"),
        ("mysql", "enum('a','b''c')", "ENUM('a','b''c')"),
        ("postgresql", "varchar(20)", "character varying(20)"),
        ("postgresql", "timestamptz(3)", "timestamp(3) with time zone"),
        ("postgresql", "int4[]", "integer[]"),
    ],
)
def test_type_aliases(engine: str, typed: str, same: str) -> None:
    """apelidos não contam como mudança."""
    assert parse_type(engine, typed) == parse_type(engine, same)  # type: ignore[arg-type]


@pytest.mark.parametrize(
    "text",
    [
        "1; drop table x",
        "1 -- x",
        "(1",
        "1, DROP COLUMN b",
        "0 NOT NULL",
        "'a' COMMENT 'x'",
        "'\\'",
    ],
)
@pytest.mark.parametrize("engine", ["mysql", "postgresql"])
def test_default_text_cannot_smuggle_sql(engine: str, text: str) -> None:
    """o padrão passa pelo mesmo crivo."""
    with pytest.raises(UnsafeTextError):
        parse_default(engine, text)  # type: ignore[arg-type]


@pytest.mark.parametrize(
    "text", ["'a;b -- c'", "now()", "concat('a', 'b')", "-1", "'x'::character varying", "NULL"]
)
def test_default_text_allows_expressions(text: str) -> None:
    """o que está entre aspas ou parênteses é só valor."""
    assert parse_default("postgresql", text) == text


@pytest.mark.parametrize(
    ("old", "new", "risks"),
    [
        ("decimal(10,3)", "decimal(10,2)", {"lossy_round"}),
        ("datetime", "date", {"lossy_cut"}),
        ("datetime(6)", "datetime", {"lossy_round"}),
        ("double", "float", {"lossy_round"}),
        ("varchar(20)", "varchar(10)", {"may_not_fit"}),
        ("bigint", "int", {"may_not_fit"}),
        ("int", "bigint", set()),
        ("int", "int unsigned", {"may_not_fit"}),
        ("decimal(10,2)", "decimal(10,2) unsigned", {"may_not_fit"}),
        ("int", "varchar(20)", set()),
        ("enum('a','b')", "enum('a','b','c')", set()),
    ],
)
def test_conversion_risk(old: str, new: str, risks: set[str]) -> None:
    """o que arredonda, o que corta e o que pode não caber."""
    assert conversion_risk("mysql", parse_type("mysql", old), parse_type("mysql", new)) == risks


def test_mysql_column_definition_is_split_as_the_server_wrote_it() -> None:
    """o MODIFY parte da linha do SHOW CREATE TABLE."""
    found = parse_definition(
        "varchar(5) CHARACTER SET latin1 COLLATE latin1_bin NOT NULL DEFAULT 'a b,' "
        "COMMENT 'com ) e ''aspas''',"
    )
    assert (found.type, found.charset, found.collation) == ("varchar(5)", "latin1", "latin1_bin")
    assert found.not_null
    assert found.default == "'a b,'"
    assert found.comment == "COMMENT 'com ) e ''aspas'''"
    assert column_definitions(DDL)["ponto"].extra == ["/*!80003 SRID 4326 */"]
    assert column_definitions(DDL)["n"].extra == ["/*!80023 INVISIBLE */"]


def test_mysql_one_alter_repeats_everything_and_takes_the_worst_risk() -> None:
    """um ALTER só, MODIFY completo, ALGORITHM/LOCK do pior."""
    result = plan(
        mysql_info(),
        [{"name": "nome", "nullable": True}, {"name": "quando", "type": "datetime(3)"}],
        [index("i_q", "quando")],
    )
    session, alter, create = result["statements"]
    assert session["sql"] == "SET SESSION lock_wait_timeout = 5"
    assert alter["sql"] == (
        "ALTER TABLE `loja`.`t`\n"
        "  MODIFY COLUMN `nome` varchar(20) CHARACTER SET utf8mb4 COLLATE utf8mb4_bin NULL "
        "DEFAULT 'a''b' COMMENT 'x, y',\n"
        "  MODIFY COLUMN `quando` datetime(3) NULL DEFAULT CURRENT_TIMESTAMP(3) "
        "ON UPDATE CURRENT_TIMESTAMP(3),\n"
        "  ALGORITHM=COPY, LOCK=SHARED"
    )
    assert (alter["lock"], alter["rewrite"], alter["subject"]) == ("writes", "copy", "nome, quando")
    assert codes(alter["notes"]) == ["copies_table", "rebuilds_indexes"]
    assert (
        create["sql"] == "CREATE INDEX `i_q` ON `loja`.`t` (`quando`) ALGORITHM=INPLACE LOCK=NONE"
    )
    assert result["needs_name"] is True
    assert result["lossy"] is False


@pytest.mark.parametrize(
    ("change", "tail", "lock", "rewrite"),
    [
        ({"type": "varchar(63)"}, "ALGORITHM=INPLACE, LOCK=NONE", "none", "none"),
        ({"type": "varchar(64)"}, "ALGORITHM=COPY, LOCK=SHARED", "writes", "copy"),
        ({"type": "varchar(10)"}, "ALGORITHM=COPY, LOCK=SHARED", "writes", "copy"),
        ({"nullable": True}, "ALGORITHM=INPLACE, LOCK=NONE", "none", "rebuild"),
        ({"default": "'z'"}, "ALGORITHM=INSTANT", "none", "none"),
    ],
)
def test_mysql_risk_by_change(change: dict[str, Any], tail: str, lock: str, rewrite: str) -> None:
    """o SQL leva o ALGORITHM e o LOCK do risco mostrado."""
    alter = plan(mysql_info(), [{"name": "nome", **change}])["statements"][1]
    assert alter["sql"].endswith(tail)
    assert (alter["lock"], alter["rewrite"]) == (lock, rewrite)


def test_mysql_default_only_uses_alter_column() -> None:
    """só o padrão muda sem MODIFY; sem padrão, NULL continua aceitando omissão."""
    sql = plan(
        mysql_info(),
        [{"name": "nome", "default": None}, {"name": "n", "default": "1+1"}],
    )["statements"][1]["sql"]
    assert "ALTER COLUMN `nome` DROP DEFAULT" in sql
    assert "ALTER COLUMN `n` SET DEFAULT (1+1)" in sql
    assert "MODIFY" not in sql


def test_mysql_without_strict_mode_is_treated_as_lossy() -> None:
    """sem STRICT o MySQL corta calado; NOT NULL passa a copiar."""
    result = plan(mysql_info(strict=False), [{"name": "n", "nullable": False}])
    assert codes(result["warnings"]) == ["not_strict"]
    assert result["lossy"] is True
    assert result["needs_name"] is True
    assert result["statements"][1]["rewrite"] == "copy"


@pytest.mark.parametrize(
    ("columns", "indexes", "expected"),
    [
        ([{"name": "nada", "nullable": True}], [], "unknown_column"),
        ([{"name": "id", "nullable": True}], [], "primary_nullable"),
        ([{"name": "id", "default": "1"}], [], "invalid_default"),
        ([{"name": "n", "type": "frase"}], [], "invalid_type"),
        ([{"name": "n", "default": "'abc'"}], [], "invalid_default"),
        ([{"name": "n", "nullable": False, "default": "NULL"}], [], "default_required_not_null"),
        ([{"name": "quando", "type": "date"}], [], "invalid_type"),
        ([], [index("i_n", "n")], "index_exists"),
        ([], [index("I_N", "n")], "index_exists"),
        ([], [index("x")], "index_no_columns"),
        ([], [index("x", "nada")], "index_unknown_column"),
        ([], [index("PRIMARY", "n")], "index_name_invalid"),
        ([{"name": "nome", "type": "text", "default": None}], [index("x", "nome")],
         "index_text_needs_length"),
    ],
)  # fmt: skip
def test_refusals(columns: list[Any], indexes: list[Any], expected: str) -> None:
    """o que o banco recusaria é bloqueado, com o motivo."""
    result = plan(mysql_info(), columns, indexes)
    assert expected in codes(result["problems"]), result


def test_locks_and_blocked_table() -> None:
    """FK (MySQL), view (PostgreSQL), gerada e tabela particionada."""
    info = mysql_info()
    info.columns[4].fk_constraint = "fk_x"
    assert codes(plan(info, [{"name": "n", "type": "bigint"}])["problems"]) == ["fk_column"]
    column = ColumnInfo("a", "integer", True, views=["public.v1", "public.v2"])
    pg = pg_info([column], {"a": TargetType(True, "N", True)})
    assert plan(pg, [{"name": "a", "type": "bigint"}])["problems"][0]["params"] == {
        "views": "public.v1, public.v2"
    }
    assert table_design(pg, True)["columns"][0]["type_locked"] is not None
    column.views, column.generated = [], True
    assert codes(plan(pg, [{"name": "a", "nullable": False}])["problems"]) == ["generated_column"]
    info.blocked = {"code": "partitioned_table", "params": {}}
    result = plan(info, [{"name": "n", "type": "bigint"}])
    assert result["statements"] == []
    assert codes(result["problems"]) == ["partitioned_table"]


def test_similar_and_replaced_index() -> None:
    """avisa índice parecido e índice que o novo substitui."""
    result = plan(mysql_info(), [], [index("a", "n"), index("b", "n", "id")])
    assert codes(result["warnings"]) == ["similar_index", "replaces_index"]
    assert result["needs_name"] is False


def test_pg_using_scan_and_concurrent_order() -> None:
    """USING sem conversão automática; CONCURRENTLY no fim, sem espera."""
    columns = [
        ColumnInfo("s", "text", True, "'5'::text"),
        ColumnInfo("v", "character varying(10)", True, collation='pg_catalog."C"'),
    ]
    info = pg_info(columns, {"s": TargetType(True, "N", False), "v": TargetType(True, "S", True)})
    result = plan(
        info,
        [{"name": "s", "type": "integer"}, {"name": "v", "type": "varchar(5)"}],
        [index("c", "s", concurrently=True), index("b", "v")],
        wait=9,
    )
    sqls = [s["sql"] for s in result["statements"]]
    assert sqls == [
        "SET lock_timeout = '9s'",
        'ALTER TABLE "public"."t"\n'
        '  ALTER COLUMN "s" DROP DEFAULT,\n'
        '  ALTER COLUMN "s" TYPE integer USING "s"::integer,\n'
        "  ALTER COLUMN \"s\" SET DEFAULT '5',\n"
        '  ALTER COLUMN "v" TYPE varchar(5) COLLATE pg_catalog."C"',
        'CREATE INDEX "b" ON "public"."t" ("v")',
        "SET lock_timeout = 0",
        'CREATE INDEX CONCURRENTLY "c" ON "public"."t" ("s")',
    ]
    assert [s["lock"] for s in result["statements"]] == ["none", "all", "writes", "none", "none"]
    assert codes(result["statements"][1]["notes"]) == [
        "rewrites_table",
        "uses_cast",
        "analyze_after",
    ]


def test_pg_foreign_key_type_locks_the_other_table_too() -> None:
    """trocar o tipo refaz a FK e trava a outra tabela, mesmo sem reescrever."""
    columns = [
        ColumnInfo("a", "integer", True, fk_tables=["public.pai"]),
        ColumnInfo("v", "character varying(10)", True, fk_tables=["public.cod", "public.pai"]),
    ]
    targets = {"a": TargetType(True, "N", True), "v": TargetType(True, "S", True)}
    info = pg_info(columns, targets)
    both = plan(info, [{"name": "a", "type": "bigint"}, {"name": "v", "type": "varchar(20)"}])
    assert msg("locks_related", tables="public.cod, public.pai") in both["statements"][1]["notes"]
    grow = plan(info, [{"name": "v", "type": "varchar(20)"}])
    assert (grow["statements"][1]["rewrite"], grow["statements"][1]["lock"]) == ("none", "all")
    assert grow["needs_name"] is True
    default = plan(info, [{"name": "a", "default": "1"}])
    assert codes(default["statements"][1]["notes"]) == ["metadata_only"]


@pytest.mark.parametrize(
    "changes",
    [
        None,
        {"columns": [{"nullable": True}]},
        {"columns": [{"name": "a", "type": 1}]},
        {"indexes": [index("x", "a", "a")]},
        {"lock_wait_s": 0},
        {"lock_wait_s": 3601},
    ],
)
def test_malformed_changes(changes: Any) -> None:
    """a tela só manda mudanças estruturadas."""
    with pytest.raises(DesignError):
        parse_changes(changes)
