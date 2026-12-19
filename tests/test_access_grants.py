"""Leitura de permissões: cadeia de grupos, filtros, limite e comando da ponte."""

from __future__ import annotations

from typing import Any

import pytest

from dbcheckup.access.grants import (
    AccessGrantsError,
    clamp_limit,
    membership_chain,
    my_priv_name,
    quote_literal,
    read_grants,
)
from dbcheckup.bridge.api import BridgeApi
from dbcheckup.dbaccess import (
    DbAccessError,
    ErrorKind,
    QueryResult,
    ServerVersion,
    parse_mysql_version,
    parse_postgres_version,
)
from dbcheckup.server import NotReadOnlyError

# --- cadeia de grupos ------------------------------------------------------------------------


def test_chain_follows_nested_groups_with_path() -> None:
    """A origem diz a cadeia de grupos, do mais próximo ao mais distante."""
    chain = membership_chain(
        [("ana", "vendas", True), ("vendas", "leitura", True), ("leitura", "base", True)], "ana"
    )
    assert [(m["group"], m["path"], m["inherits"]) for m in chain] == [
        ("vendas", ["ana", "vendas"], True),
        ("leitura", ["ana", "vendas", "leitura"], True),
        ("base", ["ana", "vendas", "leitura", "base"], True),
    ]


def test_chain_noinherit_breaks_everything_below_it() -> None:
    """NOINHERIT no meio tira a herança de quem está acima dele."""
    chain = membership_chain([("ana", "a", True), ("a", "b", False), ("b", "c", True)], "ana")
    assert {m["group"]: m["inherits"] for m in chain} == {"a": True, "b": False, "c": False}


def test_chain_prefers_inheriting_path_and_survives_cycles() -> None:
    edges = [("ana", "x", False), ("ana", "y", True), ("x", "z", True), ("y", "z", True)]
    edges += [("z", "ana", True)]  # ciclo (o MySQL aceita)
    chain = {m["group"]: m for m in membership_chain(edges, "ana")}
    assert chain["z"]["inherits"] is True
    assert chain["z"]["path"] == ["ana", "y", "z"]
    assert "ana" not in chain


def test_helpers() -> None:
    assert my_priv_name("Create_tmp_table_priv") == "CREATE TEMPORARY TABLES"
    assert my_priv_name("Select_priv") == "SELECT"
    assert my_priv_name("Repl_slave_priv") == "REPLICATION SLAVE"
    assert quote_literal("o'neil\\") == "'o''neil\\\\'"
    assert clamp_limit(None) == 500
    assert clamp_limit(0) == 1
    assert clamp_limit(10**6) == 2000


# --- sessão simulada ---------------------------------------------------------------------------


class Fake:
    def __init__(self, engine: str, *, read_only: bool = True) -> None:
        self.engine = engine
        self.read_only = read_only
        self.closed = False
        self.sql: list[str] = []
        self.params: list[tuple[Any, ...]] = []
        self.version: ServerVersion = (
            parse_postgres_version(160004)
            if engine == "postgresql"
            else parse_mysql_version("8.0.42")
        )

    @property
    def server_version(self) -> ServerVersion:
        return self.version

    def close(self) -> None:
        pass

    def query(self, sql: str, params: tuple[Any, ...] = ()) -> QueryResult:
        result = self._query(sql, params)
        wanted = set(zip(params[::2], params[1::2], strict=False))
        if not wanted:
            return result
        user, host = result.columns.index("user"), result.columns.index("host")
        rows = [r for r in result.rows if (r[user], r[host]) in wanted]
        return QueryResult(result.columns, rows)

    def _query(self, sql: str, params: tuple[Any, ...]) -> QueryResult:
        self.sql.append(sql)
        self.params.append(params)
        if "FROM mysql.user WHERE (" in sql:
            return QueryResult(
                ["user", "host", "select_priv", "grant_priv", "process_priv"],
                [("ana", "%", "N", "N", "Y"), ("ro", "%", "Y", "Y", "N")],
            )
        if "mysql.global_grants" in sql:
            return QueryResult(["user", "host", "priv", "with_grant_option"], [])
        if "FROM mysql.db" in sql:
            return QueryResult(
                ["host", "db", "user", "select_priv", "insert_priv", "grant_priv"],
                [("%", "shop", "ro", "Y", "N", "N"), ("%", "app\\_%", "ana", "N", "Y", "Y")],
            )
        if "FROM mysql.tables_priv" in sql:
            return QueryResult(
                ["user", "host", "db", "table_name", "table_priv", "column_priv"],
                [("ana", "%", "shop", "orders", "Update,Grant", "")],
            )
        if "FROM mysql.columns_priv" in sql:
            return QueryResult(
                ["user", "host", "db", "table_name", "column_name", "column_priv"],
                [("ana", "%", "shop", "orders", "total", "Select")],
            )
        raise AssertionError(sql)

    def fetch_all(self, sql: str, params: tuple[Any, ...] = ()) -> list[tuple[Any, ...]]:
        if sql.startswith("SELECT `User`, `Host`, account_locked"):
            return [("ana", "%", "N")]
        if "mysql.role_edges" in sql:
            return [("ro", "%", "ana", "%")]
        if "mysql.default_roles" in sql:
            return []
        if "activate_all_roles_on_login" in sql:
            return [(0,)]
        if sql.startswith("SHOW GRANTS"):
            self.sql.append(sql)
            return [("GRANT USAGE ON *.* TO `ana`@`%`",)]
        return self.query(sql, params).rows


def test_requires_read_only_session_and_a_name() -> None:
    """Somente leitura."""
    with pytest.raises(NotReadOnlyError):
        read_grants(Fake("mysql", read_only=False), "ana")
    with pytest.raises(AccessGrantsError):
        read_grants(Fake("mysql"), "")


def test_mysql_effective_comes_from_active_roles_only() -> None:
    """Role que não é padrão fica inativa."""
    session = Fake("mysql")
    result = read_grants(session, "ana", "%")
    assert result["memberships"] == [
        {"group": "ro@%", "path": ["ana@%", "ro@%"], "inherits": False, "default_role": False}
    ]
    objs = {(o["kind"], o["database"], o["name"]): o for o in result["objects"]}
    shop = objs[("database", "shop", "shop")]
    select = next(p for p in shop["privileges"] if p["privilege"] == "SELECT")
    assert select["effective"] is False
    assert select["sources"][0]["origin"] == "inherited"
    # padrão de nome (`app\_%`): o filtro por banco acha pelo nome que ele cobre
    pattern = objs[("database", "app\\_%", "app\\_%")]
    assert next(p for p in pattern["privileges"] if p["privilege"] == "INSERT")["effective"]
    orders = objs[("table", "shop", "orders")]
    assert [c["column"] for c in orders["columns"]] == ["total"]
    update = next(p for p in orders["privileges"] if p["privilege"] == "UPDATE")
    assert update["sources"][0]["grantable"] is True
    assert any(s.startswith("SHOW GRANTS FOR 'ana'@'%'") and "USING" not in s for s in session.sql)
    by_db = read_grants(Fake("mysql"), "ana", "%", database="app_x")
    assert {o["database"] for o in by_db["objects"] if o["kind"] == "database"} == {"app\\_%"}


def test_mysql_pagination_reports_omitted() -> None:
    result = read_grants(Fake("mysql"), "ana", "%", limit=1)
    assert result["returned"] == 1
    assert result["omitted"] == result["total_objects"] - 1
    assert "truncated" in result["warnings"]
    rest = read_grants(Fake("mysql"), "ana", "%", limit=1, offset=1)
    assert rest["objects"][0] != result["objects"][0]


def test_mysql_without_access_to_mysql_schema_warns() -> None:
    class Denied(Fake):
        def query(self, sql: str, params: tuple[Any, ...] = ()) -> QueryResult:
            raise DbAccessError(ErrorKind.PERMISSION_DENIED, "negado")

    result = read_grants(Denied("mysql"), "ana", "%")
    assert "mysql_unreadable" in result["warnings"]
    assert result["objects"] == []
    assert result["grants_sql"]  # o SHOW GRANTS ainda responde


def test_mysql_57_has_no_roles() -> None:
    session = Fake("mysql")
    session.version = parse_mysql_version("5.7.44")
    result = read_grants(session, "ana", "%")
    assert "no_roles" in result["warnings"]
    assert result["memberships"] == []


# --- ponte -------------------------------------------------------------------------------------


def test_bridge_command_maps_errors_and_returns_matrix(monkeypatch: pytest.MonkeyPatch) -> None:
    """Comando `access.grants`."""
    session = Fake("mysql")
    monkeypatch.setattr("dbcheckup.bridge.commands.open_session", lambda _p: session)
    api = BridgeApi()
    form = {"name": "X", "engine": "mysql", "host": "h", "port": 1, "username": "u"}
    cid = int(api.call("connections.create", {"connection": form, "password": "p"})["result"]["id"])
    api.call("connections.open", {"id": cid, "password": "p"})
    res = api.call("access.grants", {"id": cid, "name": "ana", "host": "%", "limit": 2})
    assert res["ok"] is True, res
    assert res["result"]["subject"]["name"] == "ana"
    assert res["result"]["returned"] == 2
    monkeypatch.setattr(
        "dbcheckup.bridge.commands.read_grants",
        lambda *a, **k: (_ for _ in ()).throw(
            AccessGrantsError("account_not_found", "x", {"n": 1})
        ),
    )
    bad = api.call("access.grants", {"id": cid, "name": "zz"})
    assert bad["ok"] is False
    assert bad["error"]["code"] == "account_not_found"
