"""Alterar tabela e amostra em MySQL e PostgreSQL reais.

Cada classe de mudança roda de verdade: o servidor tem de aceitar o ALGORITHM/LOCK declarado
(MySQL), a reescrita prevista tem de bater com `pg_relation_filenode` (PostgreSQL) e o que a
coluna já tinha tem de sobreviver. Tudo dentro do banco/schema `altera`, criado e apagado aqui.
"""

from __future__ import annotations

from collections.abc import Iterator
from dataclasses import dataclass
from typing import Any

import psycopg
import pymysql
import pytest

from dbcheckup.bridge.api import BridgeApi
from dbcheckup.dbaccess import ConnectionParams, Session, open_session
from testenv.settings import SampleDatabase

SCHEMA = "altera"


@dataclass
class Env:
    api: BridgeApi
    cid: int
    admin: Session
    db: SampleDatabase

    def sql(self, *statements: str) -> None:
        for statement in statements:
            self.admin.fetch_all(statement)

    def scalar(self, statement: str) -> Any:
        return self.admin.fetch_all(statement)[0][0]

    def hold(self, table: str) -> Any:
        """Outra aplicação com a tabela aberta numa transação (o app não conta as próprias)."""
        db = self.db
        login: dict[str, Any] = {"host": db.host, "port": db.port, "user": db.user}
        if db.engine == "mysql":
            connection: Any = pymysql.connect(**login, password=db.password)
        else:
            connection = psycopg.connect(**login, password=db.password, dbname=db.database)
        cursor = connection.cursor()
        if db.engine == "mysql":
            cursor.execute("BEGIN")
        cursor.execute(f"SELECT * FROM {SCHEMA}.{table}")
        cursor.fetchall()
        return connection

    def call(self, command: str, table: str, **params: Any) -> Any:
        res = self.api.call(command, {"id": self.cid, "schema": SCHEMA, "table": table, **params})
        assert res["ok"] is True, res
        return res["result"]

    def error(self, command: str, table: str, **params: Any) -> str:
        res = self.api.call(command, {"id": self.cid, "schema": SCHEMA, "table": table, **params})
        assert res["ok"] is False, res
        return str(res["error"]["code"])

    def plan(
        self, table: str, columns: list[dict[str, Any]], indexes: Any = (), wait: int = 5
    ) -> Any:
        changes = {"columns": columns, "indexes": list(indexes), "lock_wait_s": wait}
        return self.call("table.design_plan", table, changes=changes)

    def run(
        self, table: str, columns: list[dict[str, Any]], indexes: Any = (), wait: int = 5
    ) -> tuple[Any, Any]:
        changes = {"columns": columns, "indexes": list(indexes), "lock_wait_s": wait}
        plan = self.plan(table, columns, indexes, wait)
        assert plan["problems"] == [], plan
        done = self.call(
            "table.design_run",
            table,
            changes=changes,
            statements=[s["sql"] for s in plan["statements"]],
            confirmed=True,
            typed_name=table,
        )
        return plan, done

    def apply(self, table: str, columns: list[dict[str, Any]], indexes: Any = ()) -> Any:
        plan, done = self.run(table, columns, indexes)
        assert done["status"] == "ok", (plan, done)
        return next((s for s in plan["statements"] if s["kind"] == "alter"), None)


def _params(db: SampleDatabase) -> ConnectionParams:
    return ConnectionParams(
        db.engine,  # type: ignore[arg-type]
        db.host,
        db.port,
        db.user,
        db.password,
        db.database,
        read_only=False,
    )


def _environment(db: SampleDatabase) -> Iterator[Env]:
    api = BridgeApi()
    form = {
        "name": "altera",
        "engine": db.engine,
        "host": db.host,
        "port": db.port,
        "username": db.user,
        "database": db.database,
    }
    cid = int(
        api.call("connections.create", {"connection": form, "save_password": False})["result"]["id"]
    )
    assert api.call("connections.open", {"id": cid, "password": db.password})["ok"] is True
    unsafe = {"id": cid, "enabled": False, "confirmed": True}
    assert api.call("connections.set_safe_mode", unsafe)["ok"] is True
    admin = open_session(_params(db))
    kind = "DATABASE" if db.engine == "mysql" else "SCHEMA"
    cascade = "" if db.engine == "mysql" else " CASCADE"
    drop = f"DROP {kind} IF EXISTS {SCHEMA}{cascade}"
    admin.fetch_all(drop)
    admin.fetch_all(f"CREATE {kind} {SCHEMA}")
    try:
        yield Env(api, cid, admin, db)
    finally:
        admin.fetch_all(drop)
        admin.close()
        api.call("connections.close", {"id": cid})


@pytest.fixture
def my(mysql_db: SampleDatabase) -> Iterator[Env]:
    yield from _environment(mysql_db)


@pytest.fixture
def pg(pg_db: SampleDatabase) -> Iterator[Env]:
    yield from _environment(pg_db)


# --- MySQL ----------------------------------------------------------------------------------------


def _lines(env: Env, table: str) -> dict[str, str]:
    """As linhas de coluna do SHOW CREATE TABLE, por nome."""
    ddl = str(env.admin.fetch_all(f"SHOW CREATE TABLE {SCHEMA}.{table}")[0][1])
    out = {}
    for line in ddl.split("\n"):
        if line.startswith("  `"):
            out[line.split("`")[1]] = line.strip().rstrip(",")
    return out


def _changed(before: dict[str, str], after: dict[str, str]) -> set[str]:
    return {name for name in before if before[name] != after[name]}


def _rich_table(env: Env) -> None:
    env.sql(
        f"CREATE TABLE {SCHEMA}.t ("
        "id int NOT NULL AUTO_INCREMENT PRIMARY KEY,"
        "v varchar(20) CHARACTER SET utf8mb4 COLLATE utf8mb4_bin NOT NULL DEFAULT 'a''b' "
        "COMMENT 'com ''aspas''',"
        "d datetime DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP COMMENT 'quando',"
        "e datetime(3) DEFAULT (now(3) + interval 1 day),"
        "x decimal(10,2) DEFAULT 1.5,"
        "iv int DEFAULT 3 INVISIBLE,"
        "ch char(3) CHARACTER SET latin1 DEFAULT 'z',"
        "j json DEFAULT (json_array()),"
        "n int NULL)",
        f"INSERT INTO {SCHEMA}.t (v, n) VALUES ('um', 1), ('dois', 2)",
    )


def test_mysql_read_structure(my: Env) -> None:
    """estrutura completa, com o padrão como expressão pronta."""
    _rich_table(my)
    design = my.call("table.design_read", "t")
    columns = {c["name"]: c for c in design["columns"]}
    assert columns["v"]["default"] == "'a''b'"
    assert columns["v"]["comment"] == "com 'aspas'"
    assert columns["x"]["default"] == "1.50"
    assert columns["d"]["default"] == "CURRENT_TIMESTAMP"
    assert columns["id"]["is_primary"]
    assert columns["id"]["auto_increment"]
    assert columns["n"]["default"] is None
    assert design["blocked"] is None
    assert design["rows_estimate"] is not None
    assert [i["name"] for i in design["indexes"]] == ["PRIMARY"]


def test_mysql_default_only_is_instant_and_keeps_attributes(my: Env) -> None:
    """só o padrão muda: ALGORITHM=INSTANT, o resto fica."""
    _rich_table(my)
    before = _lines(my, "t")
    alter = my.apply(
        "t",
        [
            {"name": "v", "default": "'novo'"},
            {"name": "d", "default": None},
            {"name": "x", "default": "7"},
            {"name": "n", "default": "1 + 1"},
        ],
    )
    assert "ALGORITHM=INSTANT" in alter["sql"]
    assert alter["lock"] == "none"
    after = _lines(my, "t")
    assert _changed(before, after) == {"v", "d", "x", "n"}
    assert after["v"] == before["v"].replace("DEFAULT 'a''b'", "DEFAULT 'novo'")
    assert after["d"] == before["d"].replace("DEFAULT CURRENT_TIMESTAMP ON", "DEFAULT NULL ON")
    assert "(1 + 1)" in after["n"]
    # CURRENT_TIMESTAMP só existe no MODIFY, também instantâneo
    alter = my.apply("t", [{"name": "d", "default": "CURRENT_TIMESTAMP"}])
    assert "MODIFY" in alter["sql"]
    assert "ALGORITHM=INSTANT" in alter["sql"]
    assert _lines(my, "t")["d"] == before["d"]


def test_mysql_varchar_growth_and_the_255_bytes_limit(my: Env) -> None:
    """crescer sem passar de 255 bytes não copia; passar copia."""
    _rich_table(my)
    before = _lines(my, "t")
    alter = my.apply("t", [{"name": "v", "type": "varchar(63)"}])
    assert "ALGORITHM=INPLACE, LOCK=NONE" in alter["sql"]
    assert (alter["lock"], alter["rewrite"]) == ("none", "none")
    after = _lines(my, "t")
    assert after["v"] == before["v"].replace("varchar(20)", "varchar(63)")
    assert _changed(before, after) == {"v"}
    alter = my.apply("t", [{"name": "v", "type": "varchar(64)"}])
    assert "ALGORITHM=COPY, LOCK=SHARED" in alter["sql"]
    assert (alter["lock"], alter["rewrite"]) == ("writes", "copy")
    assert _lines(my, "t")["v"] == before["v"].replace("varchar(20)", "varchar(64)")
    # do outro lado do limite volta a ser sem cópia
    alter = my.apply("t", [{"name": "v", "type": "varchar(100)"}])
    assert "ALGORITHM=INPLACE, LOCK=NONE" in alter["sql"]


def test_mysql_nullability_rebuilds_without_blocking(my: Env) -> None:
    """NULL e NOT NULL reconstroem sem travar e repetem a definição."""
    _rich_table(my)
    before = _lines(my, "t")
    names = ("d", "e", "x", "iv", "ch", "j", "n")
    alter = my.apply(
        "t",
        [{"name": name, "nullable": False} for name in names] + [{"name": "v", "nullable": True}],
    )
    assert "ALGORITHM=INPLACE, LOCK=NONE" in alter["sql"]
    assert alter["rewrite"] == "rebuild"
    after = _lines(my, "t")
    assert after["v"] == before["v"].replace(" NOT NULL", "")
    for name in ("d", "e", "x", "iv", "ch", "j"):
        kind = before[name].split(" DEFAULT ")[0]
        assert after[name] == before[name].replace(f"{kind} DEFAULT ", f"{kind} NOT NULL DEFAULT ")
    assert after["n"] == "`n` int NOT NULL"
    my.apply("t", [{"name": name, "nullable": True} for name in names])
    back = _lines(my, "t")
    for name in ("d", "e", "x", "iv", "ch", "j"):
        assert back[name].replace(" NULL DEFAULT ", " DEFAULT ") == before[name]


def test_mysql_modify_repeats_the_rarer_attributes(my: Env) -> None:
    """SRID, BIT, VARBINARY, ZEROFILL, ENUM e comentário de várias linhas."""
    my.sql(
        f"CREATE TABLE {SCHEMA}.r (id int PRIMARY KEY, p point SRID 4326, b bit(3) DEFAULT b'101', "
        "vb varbinary(4) DEFAULT 0x41, z int(5) unsigned zerofill DEFAULT 7, "
        "en enum('a','b''c') DEFAULT 'a' COMMENT 'uma\\nduas', "
        "ts timestamp(2) NOT NULL DEFAULT CURRENT_TIMESTAMP(2) ON UPDATE CURRENT_TIMESTAMP(2))"
    )
    names = ("p", "b", "vb", "z", "en", "ts")
    before = _lines(my, "r")
    changes = [{"name": n, "nullable": n == "ts"} for n in names]
    my.apply("r", changes)
    after = _lines(my, "r")
    assert "NOT NULL" in after["p"]
    assert "SRID 4326" in after["p"]
    for name in ("b", "vb", "z", "en"):
        kind = before[name].split(" DEFAULT ")[0]
        assert after[name] == before[name].replace(f"{kind} DEFAULT ", f"{kind} NOT NULL DEFAULT ")
    assert after["ts"] == before["ts"].replace("NOT NULL", "NULL")
    my.apply("r", [{"name": "z", "type": "bigint unsigned zerofill"}])
    assert "DEFAULT" in _lines(my, "r")["z"]
    assert "zerofill" in _lines(my, "r")["z"]


def test_mysql_type_change_copies_and_creates_indexes(my: Env) -> None:
    """um só ALTER e depois um CREATE INDEX por índice, com ALGORITHM e LOCK."""
    _rich_table(my)
    before = _lines(my, "t")
    plan, done = my.run(
        "t",
        [
            {"name": "n", "type": "bigint unsigned", "nullable": False, "default": "0"},
            {"name": "d", "type": "datetime(3)"},
            {"name": "x", "type": "decimal(12,3)"},
            {"name": "ch", "type": "varchar(10)"},
            {"name": "v", "type": "text", "default": None},
        ],
        [
            {"name": "i_n", "columns": [{"name": "n", "desc": True}, {"name": "x", "desc": False}]},
            {"name": "u_n", "columns": [{"name": "n", "desc": False}], "unique": True},
        ],
    )
    assert done["status"] == "ok", done
    assert [s["kind"] for s in plan["statements"]] == ["session", "alter", "index", "index"]
    assert plan["needs_name"] is True
    assert "ALGORITHM=INPLACE LOCK=NONE" in plan["statements"][2]["sql"]
    after = _lines(my, "t")
    assert after["n"] == "`n` bigint unsigned NOT NULL DEFAULT '0'"
    assert after["d"] == (
        "`d` datetime(3) DEFAULT CURRENT_TIMESTAMP(3) ON UPDATE CURRENT_TIMESTAMP(3) "
        "COMMENT 'quando'"
    )
    assert after["ch"].startswith("`ch` varchar(10) CHARACTER SET latin1")
    assert after["v"] == before["v"].replace("varchar(20)", "text").replace(" DEFAULT 'a''b'", "")
    assert done["entry"]["intervention_id"] == "table:design"
    assert done["entry"]["kind"] == "intervention"
    assert done["entry"]["status"] == "ok"
    assert len(done["steps"]) == len(plan["statements"])


def test_mysql_fulltext_and_spatial_tables(my: Env) -> None:
    """com FULLTEXT a reconstrução copia; com índice espacial trava gravações."""
    my.sql(
        f"CREATE TABLE {SCHEMA}.ft (id int PRIMARY KEY, a int, b int, t text, FULLTEXT(t))",
        f"CREATE TABLE {SCHEMA}.sp (id int PRIMARY KEY, a int, b int, "
        "p point NOT NULL SRID 4326, SPATIAL KEY(p))",
    )
    index = [{"name": "i_b", "columns": [{"name": "b", "desc": False}]}]
    plan, done = my.run("ft", [{"name": "a", "nullable": False}], index)
    assert done["status"] == "ok", done
    assert "ALGORITHM=COPY" in plan["statements"][1]["sql"]
    plan, done = my.run("sp", [{"name": "a", "nullable": False}], index)
    assert done["status"] == "ok", done
    assert "LOCK=SHARED" in plan["statements"][1]["sql"]
    assert plan["statements"][1]["lock"] == "writes"
    assert "SRID 4326" in _lines(my, "sp")["p"]


def test_mysql_foreign_key_type_is_locked(my: Env) -> None:
    """tipo de coluna de FK bloqueado dos dois lados; nulo continua permitido."""
    my.sql(
        f"CREATE TABLE {SCHEMA}.pai (id int PRIMARY KEY)",
        f"CREATE TABLE {SCHEMA}.filha (id int PRIMARY KEY, pai int NULL, "
        f"CONSTRAINT fk_pai FOREIGN KEY (pai) REFERENCES {SCHEMA}.pai(id))",
    )
    for table, column in (("pai", "id"), ("filha", "pai")):
        plan = my.plan(table, [{"name": column, "type": "bigint"}])
        assert [p["code"] for p in plan["problems"]] == ["fk_column"]
    alter = my.apply("filha", [{"name": "pai", "nullable": False}])
    assert "ALGORITHM=INPLACE, LOCK=NONE" in alter["sql"]


def test_mysql_check_counts_and_open_transactions(my: Env) -> None:
    """o que não cabe, o que arredonda, nulos, repetidos e transações abertas."""
    my.sql(
        f"CREATE TABLE {SCHEMA}.c (id int PRIMARY KEY, s varchar(20), d decimal(10,3), "
        "w datetime, n int)",
        f"INSERT INTO {SCHEMA}.c VALUES (1,'abcdefgh',1.255,'2020-01-01 10:00:00',NULL),"
        "(2,'ab',2,'2020-01-01',5),(3,'ab',2,'2020-01-01',5)",
    )
    holder = my.hold("c")
    try:
        changes = {
            "columns": [
                {"name": "s", "type": "varchar(5)"},
                {"name": "d", "type": "decimal(10,2)"},
                {"name": "w", "type": "date"},
                {"name": "n", "nullable": False},
            ],
            "indexes": [{"name": "u", "unique": True, "columns": [{"name": "n", "desc": False}]}],
        }
        result = my.call("table.design_check", "c", changes=changes)
    finally:
        holder.close()
    found = {(i["msg"]["code"], i["msg"]["params"].get("column")) for i in result["items"]}
    assert ("does_not_fit", "s") in found
    assert ("would_round", "d") in found
    assert ("would_round", "w") in found
    assert ("has_nulls", "n") in found
    assert ("duplicates", None) in found
    assert ("open_transactions", None) in found
    assert len(result["sessions"]) == 1


def test_mysql_lock_timeout_changes_nothing(my: Env) -> None:
    """tabela ocupada: desiste no tempo escolhido e não muda nada."""
    _rich_table(my)
    before = _lines(my, "t")
    holder = my.hold("t")
    try:
        _, done = my.run("t", [{"name": "n", "type": "bigint"}], wait=1)
    finally:
        holder.close()
    assert done["status"] == "error", done
    assert done["failed_index"] == 1
    assert done["msg"] == {"code": "lock_timeout", "params": {"seconds": 1}}
    assert done["entry"]["status"] == "error"
    assert _lines(my, "t") == before


# --- PostgreSQL -----------------------------------------------------------------------------------


def _filenode(env: Env, table: str) -> int:
    return int(env.scalar(f"SELECT pg_relation_filenode('{SCHEMA}.{table}')"))


def _pg_table(env: Env) -> None:
    env.sql(
        f'CREATE TABLE {SCHEMA}.t (id serial PRIMARY KEY, v varchar(20) COLLATE "C" '
        "NOT NULL DEFAULT 'a''b', t text, num numeric(10,2) DEFAULT 1.5, i int DEFAULT 3, "
        "s text DEFAULT '5', w timestamp(3), chk int CHECK (chk > 0), n int)",
        f"COMMENT ON COLUMN {SCHEMA}.t.v IS 'com ''aspas'''",
        f"INSERT INTO {SCHEMA}.t (t, s, w, chk, n) VALUES ('1','2',now(),1,1), ('3','4',now(),2,2)",
    )


def _column(env: Env, table: str, column: str) -> tuple[Any, ...]:
    return tuple(
        env.admin.fetch_all(
            "SELECT format_type(a.atttypid, a.atttypmod), a.attnotnull, "
            "pg_get_expr(d.adbin, d.adrelid), col_description(a.attrelid, a.attnum), "
            "co.collname FROM pg_attribute a LEFT JOIN pg_attrdef d ON d.adrelid = a.attrelid "
            "AND d.adnum = a.attnum LEFT JOIN pg_collation co ON co.oid = a.attcollation "
            f"WHERE a.attrelid = '{SCHEMA}.{table}'::regclass AND a.attname = '{column}'"
        )[0]
    )


@pytest.mark.parametrize(
    ("change", "rewrite"),
    [
        ({"name": "v", "type": "varchar(40)"}, "none"),
        ({"name": "v", "type": "text"}, "none"),
        ({"name": "v", "type": "varchar"}, "none"),
        ({"name": "v", "type": "varchar(5)"}, "rebuild"),
        ({"name": "t", "type": "varchar"}, "none"),
        ({"name": "t", "type": "varchar(50)"}, "rebuild"),
        ({"name": "num", "type": "numeric(12,2)"}, "none"),
        ({"name": "num", "type": "numeric"}, "none"),
        ({"name": "num", "type": "numeric(12,3)"}, "rebuild"),
        ({"name": "i", "type": "bigint"}, "rebuild"),
        ({"name": "t", "type": "integer"}, "rebuild"),
        ({"name": "s", "type": "integer"}, "rebuild"),
        ({"name": "i", "type": "text"}, "rebuild"),
        ({"name": "w", "type": "timestamp(6)"}, "none"),
        ({"name": "w", "type": "timestamp(0)"}, "rebuild"),
        ({"name": "w", "type": "date"}, "rebuild"),
        ({"name": "chk", "type": "bigint"}, "rebuild"),
        ({"name": "n", "nullable": False}, "scan"),
        ({"name": "v", "nullable": True}, "none"),
        ({"name": "i", "default": "9"}, "none"),
        ({"name": "i", "default": None}, "none"),
    ],
)
def test_pg_rewrite_prediction(pg: Env, change: dict[str, Any], rewrite: str) -> None:
    """a reescrita prevista é a que acontece; o resto da coluna sobrevive."""
    _pg_table(pg)
    name = str(change["name"])
    before = _column(pg, "t", name)
    node = _filenode(pg, "t")
    alter = pg.apply("t", [change])
    assert alter["rewrite"] == rewrite, alter
    assert alter["lock"] == ("none" if rewrite == "none" else "all")
    assert (_filenode(pg, "t") != node) == (rewrite == "rebuild"), alter
    after = _column(pg, "t", name)
    assert after[3] == before[3]
    if name == "v":
        assert after[4] == "C"
    if "type" not in change:
        assert after[0] == before[0]
    if "nullable" not in change:
        assert after[1] == before[1]
    if "default" not in change:
        assert (after[2] is None) == (before[2] is None)


def test_pg_using_only_without_assignment_cast(pg: Env) -> None:
    """USING só onde não há conversão automática, nunca para texto."""
    _pg_table(pg)
    plan = pg.plan("t", [{"name": "s", "type": "integer"}])
    sql = plan["statements"][1]["sql"]
    assert 'USING "s"::integer' in sql
    assert "DROP DEFAULT" in sql
    assert "SET DEFAULT '5'" in sql
    for change in ({"name": "i", "type": "text"}, {"name": "v", "type": "varchar(3)"}):
        assert "USING" not in pg.plan("t", [change])["statements"][1]["sql"]
    pg.apply("t", [{"name": "s", "type": "integer"}])
    assert _column(pg, "t", "s")[2] == "5"


def test_pg_indexes_and_leftover(pg: Env) -> None:
    """CONCURRENTLY que falha deixa índice inválido e o app diz como apagar."""
    _pg_table(pg)
    plan, done = pg.run(
        "t",
        [{"name": "i", "type": "bigint"}],
        [
            {"name": "c_i", "columns": [{"name": "i", "desc": True}], "concurrently": True},
            {"name": "b_n", "columns": [{"name": "n", "desc": False}]},
        ],
    )
    assert done["status"] == "ok", done
    verbs = [s["sql"].split()[0] for s in plan["statements"]]
    assert verbs == ["SET", "ALTER", "CREATE", "SET", "CREATE"]
    assert plan["statements"][3]["sql"] == "SET lock_timeout = 0"
    index = {"name": "u_dup", "unique": True, "concurrently": True}
    index["columns"] = [{"name": "i", "desc": False}]
    _, done = pg.run("t", [], [index])
    assert done["status"] == "error", done
    assert done["leftover_index"] == {
        "name": "u_dup",
        "drop_sql": 'DROP INDEX CONCURRENTLY "altera"."u_dup"',
    }
    assert done["msg"]["code"] == "invalid_index_left"
    pg.sql(done["leftover_index"]["drop_sql"])


def test_pg_blocked_by_view_partition_and_generated(pg: Env) -> None:
    """view, partição, coluna gerada e chave primária nula bloqueiam."""
    pg.sql(
        f"CREATE TABLE {SCHEMA}.b (id int PRIMARY KEY, a int, "
        "g int GENERATED ALWAYS AS (id + 1) STORED)",
        f"CREATE VIEW {SCHEMA}.vb AS SELECT a FROM {SCHEMA}.b",
        f"CREATE TABLE {SCHEMA}.p (id int) PARTITION BY RANGE (id)",
    )
    plan = pg.plan("b", [{"name": "a", "type": "bigint"}])
    assert plan["problems"] == [{"code": "view_column", "params": {"views": "altera.vb"}}]
    for change, code in (
        ({"name": "g", "nullable": False}, "generated_column"),
        ({"name": "id", "nullable": True}, "primary_nullable"),
    ):
        assert pg.plan("b", [change])["problems"][0]["code"] == code
    assert pg.call("table.design_read", "p")["blocked"]["code"] == "partitioned_table"
    assert pg.plan("p", [{"name": "id", "type": "bigint"}])["statements"] == []


def test_pg_check_counts_and_open_transactions(pg: Env) -> None:
    """contagens e quem está com a tabela aberta."""
    pg.sql(
        f"CREATE TABLE {SCHEMA}.c (id int PRIMARY KEY, s varchar(20), d numeric(10,3), "
        "w timestamp, n int, q text)",
        f"INSERT INTO {SCHEMA}.c VALUES (1,'abcdefgh',1.255,'2020-01-01 10:00',NULL,'x'),"
        "(2,'ab',2,'2020-01-01',5,'7'),(3,'ab',2,'2020-01-01',5,'2020-13-45')",
    )
    holder = pg.hold("c")
    try:
        changes = {
            "columns": [
                {"name": "s", "type": "varchar(5)"},
                {"name": "d", "type": "numeric(10,2)"},
                {"name": "w", "type": "date"},
                {"name": "n", "nullable": False},
                {"name": "q", "type": "date"},
            ],
            "indexes": [{"name": "u", "unique": True, "columns": [{"name": "n", "desc": False}]}],
        }
        result = pg.call("table.design_check", "c", changes=changes)
    finally:
        holder.close()
    found = {(i["msg"]["code"], i["msg"]["params"].get("column")) for i in result["items"]}
    assert ("does_not_fit", "s") in found
    assert ("does_not_fit", "q") in found
    assert ("would_round", "d") in found
    assert ("would_round", "w") in found
    assert ("has_nulls", "n") in found
    assert ("duplicates", None) in found
    assert ("open_transactions", None) in found
    assert len(result["sessions"]) == 1


def test_pg_lock_timeout_and_guards(pg: Env) -> None:
    """desiste sem mudar nada; só roda o plano mostrado, confirmado e com o nome."""
    _pg_table(pg)
    holder = pg.hold("t")
    try:
        _, done = pg.run("t", [{"name": "i", "type": "bigint"}], wait=1)
    finally:
        holder.close()
    assert done["msg"] == {"code": "lock_timeout", "params": {"seconds": 1}}, done
    assert _column(pg, "t", "i")[0] == "integer"

    columns = [{"name": "i", "type": "bigint"}]
    changes = {"columns": columns, "indexes": []}
    sql = [s["sql"] for s in pg.plan("t", columns)["statements"]]
    common = {"changes": changes, "statements": sql, "confirmed": True, "typed_name": "t"}
    run = "table.design_run"
    assert pg.error(run, "t", **{**common, "confirmed": False}) == "confirmation_required"
    assert pg.error(run, "t", **{**common, "statements": sql[1:]}) == "plan_changed"
    assert pg.error(run, "t", **{**common, "typed_name": "x"}) == "name_mismatch"
    pg.api.call("connections.set_safe_mode", {"id": pg.cid, "enabled": True})
    assert pg.error(run, "t", **common) == "safe_mode_on"


# --- amostra ------------------------------------------------------------------------------


def test_mysql_sample(my: Env) -> None:
    """até 20 linhas, textos cortados e binário só com o tamanho."""
    my.sql(
        f"CREATE TABLE {SCHEMA}.s (id int PRIMARY KEY, t text, e varchar(5), b blob, "
        "j json, bi bit(3), z int)",
        f"INSERT INTO {SCHEMA}.s VALUES (1, REPEAT('é', 500), '', REPEAT('x', 1000), "
        "'{\"a\": 1}', b'101', NULL)",
        *[f"INSERT INTO {SCHEMA}.s (id) VALUES ({n})" for n in range(2, 30)],
    )
    sample = my.call("schema.sample", "s")
    assert sample["limit"] == 20
    assert len(sample["rows"]) == 20
    row = sample["rows"][0]
    assert row[1] == {"text": "é" * 200, "cut": True, "binary": False}
    assert row[2] == {"text": "", "cut": False, "binary": False}
    assert row[3] == {"text": "1000", "cut": False, "binary": True}
    assert row[5]["text"] == "5"
    assert row[6] is None
    my.sql(f"CREATE TABLE {SCHEMA}.vazia (id int)")
    assert my.call("schema.sample", "vazia")["rows"] == []
    assert my.error("schema.sample", "nao_existe") != "internal_error"


def test_pg_sample(pg: Env) -> None:
    """A amostra no PostgreSQL."""
    pg.sql(
        f"CREATE TABLE {SCHEMA}.s (id int, t text, b bytea, j jsonb, a int[])",
        f"INSERT INTO {SCHEMA}.s VALUES (1, repeat('é', 500), '\\x00ff'::bytea, "
        "'{\"a\": 1}', '{1,2}'), (2, '', NULL, NULL, NULL)",
    )
    sample = pg.call("schema.sample", "s")
    first, second = sample["rows"]
    assert first[1] == {"text": "é" * 200, "cut": True, "binary": False}
    assert first[2] == {"text": "2", "cut": False, "binary": True}
    assert first[4]["text"] == "{1,2}"
    assert second[1] == {"text": "", "cut": False, "binary": False}
    assert second[2] is None
    assert pg.error("schema.sample", "nao_existe") == "table_not_found"


@pytest.mark.parametrize(
    ("table", "column", "kind", "other"),
    [
        ("filha", "pai_id", "bigint", "pai"),
        ("pai", "id", "bigint", "filha"),
        ("filha", "cod", "varchar(20)", "pai"),
        ("pai", "cod", "varchar(20)", "filha"),
    ],
)
def test_pg_foreign_key_warns_about_the_other_table(
    pg: Env, table: str, column: str, kind: str, other: str
) -> None:
    """o aviso bate com a trava real do servidor na tabela do outro lado."""
    pg.sql(
        f"CREATE TABLE {SCHEMA}.pai (id int PRIMARY KEY, cod varchar(10) UNIQUE)",
        f"CREATE TABLE {SCHEMA}.filha (id int PRIMARY KEY, pai_id int REFERENCES {SCHEMA}.pai(id), "
        f"cod varchar(10) REFERENCES {SCHEMA}.pai(cod))",
    )
    change = [{"name": column, "type": kind}]
    alter = pg.plan(table, change)["statements"][1]
    note = {"code": "locks_related", "params": {"tables": f"{SCHEMA}.{other}"}}
    assert note in alter["notes"]
    assert alter["lock"] == "all"
    changes = {"columns": change, "indexes": [], "lock_wait_s": 1}
    holder = pg.hold(other)
    try:
        items = pg.call("table.design_check", table, changes=changes)["items"]
        found = [i["msg"] for i in items if i["msg"]["code"] == "open_transactions_related"]
        assert [m["params"]["tables"] for m in found] == [f"{SCHEMA}.{other}"]
        _, done = pg.run(table, change, wait=1)
        assert done["msg"]["code"] == "lock_timeout"
    finally:
        holder.rollback()
        holder.close()
    assert pg.apply(table, change)["lock"] == "all"
