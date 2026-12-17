"""Logs de acesso contra o ambiente de teste.

O teste liga o log com um usuário administrador (direto pelo driver, fora do app), confere o que o
app lê e desliga de novo. O app em si só lê, sempre em sessão somente leitura.
"""

from __future__ import annotations

import time
from collections.abc import Iterator
from contextlib import contextmanager
from typing import Any

import psycopg
import pymysql
import pytest

from dbcheckup.accesslog import read_access_log
from dbcheckup.dbaccess import ConnectionParams, Session, open_session
from dbcheckup.diagnostics import run_rules
from dbcheckup.rules import load_catalog
from testenv.settings import SampleDatabase


def _session(db: SampleDatabase, user: str | None = None) -> Session:
    return open_session(
        ConnectionParams(
            engine="postgresql" if db.engine == "postgresql" else "mysql",
            host=db.host,
            port=db.port,
            username=user or db.user,
            password=db.password,
            database=db.database,
        )
    )


def _log_rules(session: Session) -> list[dict[str, Any]]:
    catalog = load_catalog()
    selection = catalog.select(session.server_version)
    assert selection["target"] is not None
    rules = catalog.rules_for(session.server_version.engine, selection["target"])
    return [r for r in rules if r["area"] == "logs"]


@contextmanager
def _pg_admin(db: SampleDatabase) -> Iterator[psycopg.Connection[Any]]:
    conn = psycopg.connect(
        host=db.host,
        port=db.port,
        user=db.user,
        password=db.password,
        dbname=db.database,
        autocommit=True,
    )
    try:
        yield conn
    finally:
        conn.close()


@contextmanager
def _pg_log_connections(db: SampleDatabase) -> Iterator[None]:
    with _pg_admin(db) as admin:
        admin.execute("ALTER SYSTEM SET log_connections = on")
        admin.execute("SELECT pg_reload_conf()")
        time.sleep(0.5)
        try:
            yield
        finally:
            admin.execute("ALTER SYSTEM RESET log_connections")
            admin.execute("SELECT pg_reload_conf()")


@contextmanager
def _pg_log_destination(db: SampleDatabase, destination: str) -> Iterator[None]:
    """Troca o formato do log no ar: o servidor abre o arquivo novo ao recarregar."""
    with _pg_admin(db) as admin:
        admin.execute(f"ALTER SYSTEM SET log_destination = '{destination}'")
        admin.execute("SELECT pg_reload_conf()")
        time.sleep(1.0)
        try:
            yield
        finally:
            admin.execute("ALTER SYSTEM RESET log_destination")
            admin.execute("SELECT pg_reload_conf()")
            time.sleep(0.5)


@contextmanager
def _mysql_general_log(db: SampleDatabase) -> Iterator[None]:
    admin = pymysql.connect(host=db.host, port=db.port, user="root", password=db.password)
    try:
        with admin.cursor() as cursor:
            cursor.execute("SET GLOBAL log_output = 'TABLE'")
            cursor.execute("SET GLOBAL general_log = 'ON'")
        yield
    finally:
        with admin.cursor() as cursor:
            cursor.execute("SET GLOBAL general_log = 'OFF'")
            cursor.execute("SET GLOBAL log_output = 'FILE'")
            cursor.execute("TRUNCATE TABLE mysql.general_log")
        admin.close()


def test_log_off_is_detected_and_explained(any_db: SampleDatabase) -> None:
    session = _session(any_db)
    try:
        log = read_access_log(session)
        result = run_rules(session, _log_rules(session), language="pt")
    finally:
        session.close()
    assert (log["enabled"], log["readable"], log["reason"]) == (False, False, "logging_off")
    assert result["errors"] == []
    assert [f["rule_id"].split(".", 1)[1] for f in result["findings"]] in (
        ["logs.connections_not_logged"],
        ["logs.access_not_logged"],
    )


def test_postgres_log_on_shows_recent_accesses(pg_db: SampleDatabase) -> None:
    with _pg_log_connections(pg_db):
        # uma conexão nova, com nome de programa, para aparecer no log
        probe = psycopg.connect(
            host=pg_db.host,
            port=pg_db.port,
            user=pg_db.user,
            password=pg_db.password,
            dbname=pg_db.database,
            application_name="dbcheckup-access-probe",
        )
        probe.close()
        time.sleep(0.5)
        session = _session(pg_db)
        try:
            log = read_access_log(session)
            result = run_rules(session, _log_rules(session), language="pt")
        finally:
            session.close()
    assert (log["enabled"], log["readable"], log["reason"]) == (True, True, None)
    assert log["source"]
    assert log["source"].startswith("log/")
    probe_entries = [e for e in log["entries"] if e["application"] == "dbcheckup-access-probe"]
    assert probe_entries
    assert probe_entries[0]["event"] == "connect"
    assert probe_entries[0]["user"] == pg_db.user
    assert probe_entries[0]["database"] == pg_db.database
    assert probe_entries[0]["client"]
    assert result["findings"] == []


def test_postgres_user_without_file_access_is_told_why(pg_db: SampleDatabase) -> None:
    with _pg_log_connections(pg_db):
        session = _session(pg_db, user="dbcheckup_monitor")
        try:
            log = read_access_log(session)
        finally:
            session.close()
    assert (log["enabled"], log["readable"], log["reason"]) == (True, False, "permission_denied")


def test_mysql_general_log_table_shows_recent_accesses(mysql_db: SampleDatabase) -> None:
    with _mysql_general_log(mysql_db):
        probe = pymysql.connect(
            host=mysql_db.host,
            port=mysql_db.port,
            user=mysql_db.user,
            password=mysql_db.password,
            database=mysql_db.database,
        )
        probe.close()
        session = _session(mysql_db)
        try:
            log = read_access_log(session)
            result = run_rules(session, _log_rules(session), language="pt")
        finally:
            session.close()
    assert (log["enabled"], log["readable"], log["source"]) == (True, True, "mysql.general_log")
    connects = [e for e in log["entries"] if e["event"] == "connect" and e["database"] == "shop"]
    assert connects
    assert connects[0]["user"] == mysql_db.user
    assert result["findings"] == []


@pytest.mark.parametrize("output", ["FILE"])
def test_mysql_general_log_to_file_is_explained(mysql_db: SampleDatabase, output: str) -> None:
    admin = pymysql.connect(
        host=mysql_db.host, port=mysql_db.port, user="root", password=mysql_db.password
    )
    try:
        with admin.cursor() as cursor:
            cursor.execute(f"SET GLOBAL log_output = '{output}'")
            cursor.execute("SET GLOBAL general_log = 'ON'")
        session = _session(mysql_db)
        try:
            log = read_access_log(session)
        finally:
            session.close()
    finally:
        with admin.cursor() as cursor:
            cursor.execute("SET GLOBAL general_log = 'OFF'")
        admin.close()
    assert (log["enabled"], log["readable"], log["reason"]) == (True, False, "log_to_file")


@pytest.mark.parametrize("fmt", ["csvlog", "jsonlog", "csvlog,stderr", "stderr,jsonlog"])
def test_postgres_reads_csvlog_and_jsonlog_live(pg_db: SampleDatabase, fmt: str) -> None:
    """O mesmo acesso aparece em qualquer formato, e o app diz qual escolheu."""
    with _pg_log_connections(pg_db), _pg_log_destination(pg_db, fmt):
        probe = psycopg.connect(
            host=pg_db.host,
            port=pg_db.port,
            user=pg_db.user,
            password=pg_db.password,
            dbname=pg_db.database,
            application_name=f"dbcheckup-fmt-probe, {fmt}",
        )
        probe.close()
        time.sleep(1.0)
        session = _session(pg_db)
        try:
            log = read_access_log(session)
        finally:
            session.close()
    expected = "jsonlog" if "jsonlog" in fmt else "csvlog" if "csvlog" in fmt else "stderr"
    assert log["destinations"] == fmt.split(",")
    assert (log["readable"], log["reason"], log["format"]) == (True, None, expected)
    probes = [e for e in log["entries"] if e["application"].startswith("dbcheckup-fmt-probe")]
    assert probes, log["entries"][:5]
    assert probes[-1]["event"] == "connect"
    assert (probes[-1]["user"], probes[-1]["database"]) == (pg_db.user, pg_db.database)
    assert probes[-1]["client"]
