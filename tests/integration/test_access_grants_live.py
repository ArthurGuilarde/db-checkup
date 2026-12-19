"""Leitura de permissões contra o ambiente de teste, com grupos aninhados.

Tudo que o teste cria tem o prefixo `grants_` e é apagado no fim (outros testes usam os mesmos
servidores ao mesmo tempo).
"""

from __future__ import annotations

from collections.abc import Iterator
from typing import Any

import psycopg
import pymysql
import pytest

from dbcheckup.access.grants import AccessGrantsError, GrantsResult, read_grants
from dbcheckup.dbaccess import ConnectionParams, Session, open_session
from dbcheckup.server.reader import NotReadOnlyError
from testenv.settings import SampleDatabase

PG_INHERIT_OPTION_MAJOR = 16


def _session(db: SampleDatabase, *, read_only: bool = True) -> Session:
    return open_session(
        ConnectionParams(
            engine="postgresql" if db.engine == "postgresql" else "mysql",
            host=db.host,
            port=db.port,
            username=db.user,
            password=db.password,
            database=db.database,
            read_only=read_only,
        )
    )


def _objects(result: GrantsResult) -> dict[tuple[str, str], Any]:
    return {(o["kind"], o["name"]): o for o in result["objects"]}


def _privilege(obj: Any, name: str) -> Any:
    return next(p for p in obj["privileges"] if p["privilege"] == name)


# --- PostgreSQL ------------------------------------------------------------------------------

PG_ROLES = ["grants_user", "grants_noinh", "grants_mid", "grants_top"]


def _pg_cleanup(cur: psycopg.Cursor[Any]) -> None:
    cur.execute("ALTER DEFAULT PRIVILEGES IN SCHEMA grants_s REVOKE ALL ON TABLES FROM PUBLIC")
    cur.execute("DROP SCHEMA IF EXISTS grants_s CASCADE")
    for role in PG_ROLES:
        cur.execute(f"DROP OWNED BY {role}")
        cur.execute(f"DROP ROLE IF EXISTS {role}")


@pytest.fixture
def pg_groups(pg_db: SampleDatabase) -> Iterator[SampleDatabase]:
    """Top <- mid <- user; noinh é membro de top sem herdar. Tabelas t1 e t2 no schema grants_s."""
    conn = psycopg.connect(
        host=pg_db.host,
        port=pg_db.port,
        user=pg_db.user,
        password=pg_db.password,
        dbname=pg_db.database,
        autocommit=True,
    )
    cur = conn.cursor()
    try:
        cur.execute("DROP SCHEMA IF EXISTS grants_s CASCADE")
        for role in PG_ROLES:
            cur.execute(f"DROP ROLE IF EXISTS {role}")
        cur.execute("CREATE ROLE grants_top NOLOGIN")
        cur.execute("CREATE ROLE grants_mid NOLOGIN")
        cur.execute("CREATE ROLE grants_user LOGIN")
        cur.execute("CREATE ROLE grants_noinh LOGIN")
        cur.execute("GRANT grants_top TO grants_mid")
        cur.execute("GRANT grants_mid TO grants_user")
        if pg_db_major(cur) >= PG_INHERIT_OPTION_MAJOR:
            cur.execute("GRANT grants_top TO grants_noinh WITH INHERIT FALSE")
        else:
            cur.execute("ALTER ROLE grants_noinh NOINHERIT")
            cur.execute("GRANT grants_top TO grants_noinh")
        cur.execute("CREATE SCHEMA grants_s")
        cur.execute("CREATE TABLE grants_s.t1 (id serial PRIMARY KEY)")
        cur.execute("CREATE TABLE grants_s.t2 (id int)")
        cur.execute("GRANT USAGE ON SCHEMA grants_s TO grants_top")
        cur.execute("GRANT SELECT ON ALL TABLES IN SCHEMA grants_s TO grants_top")
        cur.execute("GRANT INSERT ON grants_s.t1 TO grants_mid")
        cur.execute("GRANT UPDATE ON grants_s.t1 TO grants_user")
        cur.execute("GRANT USAGE ON SEQUENCE grants_s.t1_id_seq TO grants_mid")
        cur.execute(
            f"ALTER DEFAULT PRIVILEGES FOR ROLE {pg_db.user} IN SCHEMA grants_s "
            "GRANT SELECT ON TABLES TO grants_top"
        )
        yield pg_db
    finally:
        _pg_cleanup(cur)
        conn.close()


def pg_db_major(cur: psycopg.Cursor[Any]) -> int:
    cur.execute("SHOW server_version_num")
    row = cur.fetchone()
    assert row is not None
    return int(row[0]) // 10000


def test_postgres_nested_groups_show_origin(pg_groups: SampleDatabase) -> None:
    """Matriz com origem direta e herdada pela cadeia."""
    session = _session(pg_groups)
    try:
        result = read_grants(session, "grants_user", schema="grants_s")
    finally:
        session.close()
    assert result["engine"] == "postgresql"
    assert result["subject"]["kind"] == "user"
    assert [(m["group"], m["path"], m["inherits"]) for m in result["memberships"]] == [
        ("grants_mid", ["grants_user", "grants_mid"], True),
        ("grants_top", ["grants_user", "grants_mid", "grants_top"], True),
    ]
    objs = _objects(result)
    t1 = objs[("table", "t1")]
    select = _privilege(t1, "SELECT")
    assert select["effective"] is True
    assert [(s["origin"], s["via"]) for s in select["sources"]] == [
        ("inherited", ["grants_mid", "grants_top"])
    ]
    insert = _privilege(t1, "INSERT")
    assert [(s["origin"], s["via"]) for s in insert["sources"]] == [("inherited", ["grants_mid"])]
    update = _privilege(t1, "UPDATE")
    assert [(s["origin"], s["via"]) for s in update["sources"]] == [("direct", [])]
    assert all(p["privilege"] != "UPDATE" for p in objs[("table", "t2")]["privileges"])
    assert _privilege(objs[("schema", "grants_s")], "USAGE")["effective"] is True
    seq = objs[("sequence", "t1_id_seq")]
    assert _privilege(seq, "USAGE")["sources"][0]["via"] == ["grants_mid"]


def test_postgres_noinherit_membership_is_not_effective(pg_groups: SampleDatabase) -> None:
    """O papel que não herda vê a permissão do grupo, mas ela não vale."""
    session = _session(pg_groups)
    try:
        result = read_grants(session, "grants_noinh", schema="grants_s", table="t1")
    finally:
        session.close()
    assert result["memberships"][0]["inherits"] is False
    select = _privilege(_objects(result)[("table", "t1")], "SELECT")
    assert select["effective"] is False
    assert select["sources"][0]["origin"] == "inherited"
    assert select["sources"][0]["active"] is False


def test_postgres_group_subject_and_public(pg_groups: SampleDatabase) -> None:
    """Um grupo também é lido; PUBLIC aparece como origem própria."""
    session = _session(pg_groups)
    try:
        result = read_grants(session, "grants_mid")
    finally:
        session.close()
    assert result["subject"]["kind"] == "group"
    assert [m["group"] for m in result["memberships"]] == ["grants_top"]
    database = _objects(result)[("database", pg_groups.database)]
    connect = _privilege(database, "CONNECT")
    assert connect["effective"] is True
    assert "public" in {s["origin"] for s in connect["sources"]}


def test_postgres_default_privileges_by_schema_and_owner(pg_groups: SampleDatabase) -> None:
    """ALTER DEFAULT PRIVILEGES por schema e por papel dono."""
    session = _session(pg_groups)
    try:
        result = read_grants(session, "grants_user", schema="grants_s")
    finally:
        session.close()
    defaults = [d for d in result["default_privileges"] if d["schema"] == "grants_s"]
    assert len(defaults) == 1
    entry = defaults[0]
    assert (entry["owner"], entry["object_type"]) == (pg_groups.user, "table")
    assert entry["owner_origin"] == "other"
    grant = next(g for g in entry["grants"] if g["grantee"] == "grants_top")
    assert (grant["privilege"], grant["origin"], grant["via"]) == (
        "SELECT",
        "inherited",
        ["grants_mid", "grants_top"],
    )


def test_postgres_filters_and_pagination_with_omitted_count(pg_groups: SampleDatabase) -> None:
    """Filtra por banco, schema e tabela; limita e avisa quantos ficaram de fora."""
    session = _session(pg_groups)
    try:
        everything = read_grants(session, "grants_user", schema="grants_s")
        page = read_grants(session, "grants_user", schema="grants_s", limit=2)
        rest = read_grants(session, "grants_user", schema="grants_s", limit=2, offset=2)
        one = read_grants(session, "grants_user", schema="grants_s", table="t2")
        db_only = read_grants(session, "grants_user", database=pg_groups.database, limit=1)
        other = read_grants(session, "grants_user", database="postgres")
    finally:
        session.close()
    assert everything["total_objects"] == 4  # schema, t1, t2, sequência
    assert page["returned"] == 2
    assert page["omitted"] == 2
    assert "truncated" in page["warnings"]
    assert rest["omitted"] == 0
    assert "truncated" not in rest["warnings"]
    assert [o["name"] for o in one["objects"]] == ["t2"]
    assert db_only["objects"][0]["kind"] == "database"
    assert "other_database" in other["warnings"]
    assert all(o["kind"] == "database" for o in other["objects"])


def test_postgres_unknown_role_and_write_session_are_refused(pg_db: SampleDatabase) -> None:
    """Só leitura; papel inexistente vira erro claro."""
    session = _session(pg_db)
    try:
        with pytest.raises(AccessGrantsError) as exc:
            read_grants(session, "grants_nao_existe")
    finally:
        session.close()
    assert exc.value.code == "role_not_found"
    writable = _session(pg_db, read_only=False)
    try:
        with pytest.raises(NotReadOnlyError):
            read_grants(writable, pg_db.user)
    finally:
        writable.close()


# --- MySQL -----------------------------------------------------------------------------------

MY_DB = "grants_db"


@pytest.fixture
def my_groups(mysql_db: SampleDatabase) -> Iterator[SampleDatabase]:
    """top <- mid <- user (mid é role padrão); user2 recebe mid sem ativá-la."""
    conn = pymysql.connect(
        host=mysql_db.host,
        port=mysql_db.port,
        user="root",
        password="dbcheckup",
        autocommit=True,
    )
    cur = conn.cursor()
    names = ["grants_user", "grants_user2", "grants_mid", "grants_top"]

    def drop() -> None:
        cur.execute(f"DROP DATABASE IF EXISTS {MY_DB}")
        for name in names:
            cur.execute(f"DROP USER IF EXISTS '{name}'@'%'")

    try:
        drop()
        cur.execute(f"CREATE DATABASE {MY_DB}")
        cur.execute(f"CREATE TABLE {MY_DB}.t1 (id int, nome varchar(10))")
        cur.execute("CREATE ROLE 'grants_top', 'grants_mid'")
        cur.execute("CREATE USER 'grants_user'@'%', 'grants_user2'@'%'")
        cur.execute("GRANT 'grants_top' TO 'grants_mid'")
        cur.execute("GRANT 'grants_mid' TO 'grants_user', 'grants_user2'")
        cur.execute("SET DEFAULT ROLE 'grants_mid' TO 'grants_user'")
        cur.execute(f"GRANT SELECT ON {MY_DB}.* TO 'grants_top'")
        cur.execute("GRANT PROCESS ON *.* TO 'grants_top'")
        cur.execute(f"GRANT INSERT ON {MY_DB}.t1 TO 'grants_mid'")
        cur.execute(f"GRANT UPDATE ON {MY_DB}.t1 TO 'grants_user'")
        cur.execute(f"GRANT SELECT (nome) ON {MY_DB}.t1 TO 'grants_user'")
        yield mysql_db
    finally:
        drop()
        conn.close()


def test_mysql_nested_roles_show_origin_and_active(my_groups: SampleDatabase) -> None:
    """Roles aninhadas, origem e role ativa."""
    session = _session(my_groups)
    try:
        result = read_grants(session, "grants_user", database=MY_DB)
    finally:
        session.close()
    assert result["engine"] == "mysql"
    assert result["subject"]["host"] == "%"
    assert [(m["group"], m["inherits"], m["default_role"]) for m in result["memberships"]] == [
        ("grants_mid@%", True, True),
        ("grants_top@%", True, True),
    ]
    objs = {(o["kind"], o["name"]): o for o in result["objects"]}
    table = objs[("table", "t1")]
    assert [(s["origin"], s["via"]) for s in _privilege(table, "UPDATE")["sources"]] == [
        ("direct", [])
    ]
    assert [(s["origin"], s["via"]) for s in _privilege(table, "INSERT")["sources"]] == [
        ("inherited", ["grants_mid@%"])
    ]
    # o SELECT do banco (guardado na role de cima) chega à tabela
    select = _privilege(table, "SELECT")
    assert select["effective"] is True
    assert select["sources"][0]["via"] == ["grants_mid@%", "grants_top@%"]
    assert select["sources"][0]["level"] == "database"
    assert [(c["column"], c["privilege"]) for c in table["columns"]] == [("nome", "SELECT")]
    assert _privilege(objs[("global", "*")], "PROCESS")["effective"] is True
    # SHOW GRANTS ... USING traz o que as roles (inclusive a aninhada) dão
    lines = result["grants_sql"]
    assert any("INSERT" in line and "`grants_db`.`t1`" in line for line in lines)
    assert any("GRANT SELECT" in line and "`grants_db`.*" in line for line in lines)


def test_mysql_role_not_activated_is_not_effective(my_groups: SampleDatabase) -> None:
    """Role que não é padrão fica inativa, e a permissão dela não vale."""
    session = _session(my_groups)
    try:
        result = read_grants(session, "grants_user2", database=MY_DB, table="t1")
    finally:
        session.close()
    assert result["memberships"][0]["inherits"] is False
    table = result["objects"][0]
    assert _privilege(table, "INSERT")["effective"] is False
    assert _privilege(table, "INSERT")["sources"][0]["active"] is False


def test_mysql_group_subject_filter_and_pagination(my_groups: SampleDatabase) -> None:
    """Grupo como alvo, filtro por banco e limite com aviso."""
    session = _session(my_groups)
    try:
        group = read_grants(session, "grants_mid", "%", database=MY_DB)
        page = read_grants(session, "grants_user", database=MY_DB, limit=1)
        other = read_grants(session, "grants_user", database="outro_banco")
        with pytest.raises(AccessGrantsError) as exc:
            read_grants(session, "grants_nao_existe")
    finally:
        session.close()
    assert group["subject"]["kind"] == "group"
    assert [m["group"] for m in group["memberships"]] == ["grants_top@%"]
    assert page["returned"] == 1
    assert page["omitted"] == page["total_objects"] - 1 >= 1
    assert "truncated" in page["warnings"]
    assert all(o["kind"] != "table" for o in other["objects"])
    assert exc.value.code == "account_not_found"
