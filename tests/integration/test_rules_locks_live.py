"""Regras de bloqueios contra o banco de exemplo, provocando um bloqueio de verdade."""

from __future__ import annotations

import threading
import time
from collections.abc import Iterator
from typing import Any

import pymysql
import pytest

from dbcheckup.dbaccess import ConnectionParams, Session, open_session
from dbcheckup.diagnostics import Finding, RunResult, run_rules
from dbcheckup.rules import load_catalog
from testenv import scenarios
from testenv.settings import SampleDatabase


def _session(db: SampleDatabase) -> Session:
    return open_session(
        ConnectionParams(
            engine="postgresql" if db.engine == "postgresql" else "mysql",
            host=db.host,
            port=db.port,
            username=db.user,
            password=db.password,
            database=db.database,
        )
    )


def _lock_rules(session: Session) -> list[dict[str, Any]]:
    catalog = load_catalog()
    selection = catalog.select(session.server_version)
    assert selection["target"] is not None
    rules = catalog.rules_for(session.server_version.engine, selection["target"])
    return [r for r in rules if r["area"] == "locks"]


def _wait_for(session: Session, rule_suffix: str, timeout: float = 8.0) -> list[Finding]:
    """Roda as regras até aparecer um achado da regra (o bloqueio leva um instante)."""
    deadline = time.monotonic() + timeout
    result: RunResult | None = None
    while time.monotonic() < deadline:
        result = run_rules(session, _lock_rules(session), language="pt")
        assert result["errors"] == []
        found = [f for f in result["findings"] if f["rule_id"].endswith(rule_suffix)]
        if found:
            return found
        time.sleep(0.3)
    raise AssertionError(f"nenhum achado de {rule_suffix}: {result}")


@pytest.fixture
def session(any_db: SampleDatabase) -> Iterator[Session]:
    s = _session(any_db)
    try:
        yield s
    finally:
        s.close()


def test_no_locks_no_findings(session: Session) -> None:
    result = run_rules(session, _lock_rules(session), language="pt")
    assert result["errors"] == []
    assert result["rules_run"] >= 1
    assert result["findings"] == []


def test_row_lock_shows_who_blocks_whom_how_long_and_where(
    session: Session, any_db: SampleDatabase
) -> None:
    suffix = ".locks.blocked_sessions" if any_db.engine == "postgresql" else ".locks.row_lock_waits"
    with scenarios.lock(any_db, 30):
        findings = _wait_for(session, suffix)
    assert len(findings) == 1
    values = findings[0]["values"]
    assert values["blocked_app"] == "dbcheckup-scenario-waiter"
    assert values["blocking_app"] == "dbcheckup-scenario-blocker"
    assert values["blocked_pid"] != values["blocking_pid"]
    assert "UPDATE orders SET status = 'paid'" in values["blocked_query"]
    assert "UPDATE orders SET status = 'shipped'" in values["blocking_query"]
    schema = "public" if any_db.engine == "postgresql" else "shop"
    assert values["locked_object"].startswith(f"{schema}.orders")
    assert int(values["wait_seconds"]) >= 0
    assert findings[0]["severity"] == "warning"
    assert findings[0]["object"].startswith(f"{values['blocking_pid']} → {values['blocked_pid']}")
    # desfeito o cenário, o achado some
    assert run_rules(session, _lock_rules(session), language="pt")["findings"] == []


def test_mysql_metadata_lock_wait(mysql_db: SampleDatabase) -> None:
    def connect(name: str) -> Any:
        return pymysql.connect(
            host=mysql_db.host,
            port=mysql_db.port,
            user=mysql_db.user,
            password=mysql_db.password,
            database=mysql_db.database,
            autocommit=False,
            program_name=name,
        )

    holder, ddl = connect("dbcheckup-test-holder"), connect("dbcheckup-test-ddl")
    session = _session(mysql_db)
    thread: threading.Thread | None = None
    try:
        with holder.cursor() as cursor:  # transação aberta que tocou a tabela
            cursor.execute("SELECT * FROM audit_log LIMIT 1")
        with ddl.cursor() as cursor:
            cursor.execute("SET SESSION lock_wait_timeout = 20")

        def lock_tables() -> None:
            try:
                with ddl.cursor() as cursor:
                    cursor.execute("LOCK TABLES audit_log WRITE")
            except pymysql.MySQLError:
                pass

        thread = threading.Thread(target=lock_tables)
        thread.start()
        findings = _wait_for(session, ".locks.metadata_lock_waits")
    finally:
        holder.rollback()
        if thread:
            thread.join(timeout=10)
        with ddl.cursor() as cursor:
            cursor.execute("UNLOCK TABLES")
        holder.close()
        ddl.close()
        session.close()
    values = findings[0]["values"]
    assert values["locked_object"] == "shop.audit_log"
    assert values["blocked_app"] == "dbcheckup-test-ddl"
    assert values["blocking_app"] == "dbcheckup-test-holder"
    assert values["lock_kind"] == "metadata (MDL)"
    assert "LOCK TABLES audit_log WRITE" in values["blocked_query"]


def test_transaction_holding_locks_without_anyone_waiting(
    session: Session, any_db: SampleDatabase
) -> None:
    """A transação que trava linhas aparece mesmo sem ninguém esperando por ela."""
    holder = scenarios.open_session(any_db, "holder-many")
    try:
        holder.execute("UPDATE orders SET status = status")  # trava todas as linhas de orders
        deadline = time.monotonic() + 8
        found: list[Finding] = []
        limits = {"lock_holder_min_locks": 1, "lock_holder_min_rows": 1}
        while time.monotonic() < deadline and not found:
            result = run_rules(session, _lock_rules(session), language="pt", limits=limits)
            assert result["errors"] == []
            found = [
                f
                for f in result["findings"]
                if f["rule_id"].endswith(".transactions_holding_locks")
            ]
            time.sleep(0.3)
        assert found, "a transação segurando locks não apareceu"
        values = found[0]["values"]
        assert values["holder_app"] == "dbcheckup-scenario-holder-many"
        assert "UPDATE orders SET status = status" in values["holder_query"]
        assert values["waiters"] == "0"
        assert int(values["tables_locked"]) >= 1
        assert int(values["xact_seconds"]) >= 0
        if any_db.engine == "mysql":
            assert int(values["rows_locked"]) >= 1
            assert values["holder_state"] in ("RUNNING", "LOCK WAIT")
        else:
            assert int(values["locks_held"]) >= 1
    finally:
        holder.rollback()
        holder.close()


def test_transaction_holding_locks_counts_who_waits(
    session: Session, any_db: SampleDatabase
) -> None:
    """com a leitura nova, a transação que bloqueia mostra quantas esperam por ela."""
    limits = {"lock_holder_min_locks": 1, "lock_holder_min_rows": 1}
    with scenarios.lock(any_db, 30):
        deadline = time.monotonic() + 8
        holders: list[Finding] = []
        while time.monotonic() < deadline:
            result = run_rules(session, _lock_rules(session), language="pt", limits=limits)
            assert result["errors"] == []
            holders = [
                f
                for f in result["findings"]
                if f["rule_id"].endswith(".transactions_holding_locks")
                and f["values"]["holder_app"] == "dbcheckup-scenario-blocker"
            ]
            if holders and holders[0]["values"]["waiters"] == "1":
                break
            time.sleep(0.3)
    assert holders, "a transação que bloqueia não apareceu"
    assert holders[0]["values"]["waiters"] == "1"
    assert "UPDATE orders SET status = 'shipped'" in holders[0]["values"]["holder_query"]


def test_mysql_transaction_holding_locks_reads_lock_waits_once(mysql_db: SampleDatabase) -> None:
    """a tabela de esperas é lida uma vez só, não uma vez por transação aberta."""
    builtin = load_catalog().builtin
    assert builtin is not None
    rule = next(r for r in builtin.rules if r["id"] == "mysql.locks.transactions_holding_locks")
    conn = pymysql.connect(
        host=mysql_db.host,
        port=mysql_db.port,
        user=mysql_db.user,
        password=mysql_db.password,
        database=mysql_db.database,
    )
    try:
        with conn.cursor() as cursor:
            cursor.execute("EXPLAIN " + rule["query"]["sql"])
            plan = cursor.fetchall()
    finally:
        conn.close()
    lock_waits = [row for row in plan if row[2] == "dw"]
    assert len(lock_waits) == 1
    assert lock_waits[0][1] == "DERIVED"  # não DEPENDENT SUBQUERY
