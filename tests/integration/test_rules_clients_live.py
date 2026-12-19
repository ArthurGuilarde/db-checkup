"""Clientes conectados contra o banco de exemplo: lista de sessões e regras da área
`clients`, com os cenários de transação parada e consulta longa do ambiente de teste.

Os limites das regras (30 s parada, 60 s de consulta) são longos para um teste: as regras rodam
também com os limites zerados, como nas regras de tamanho.
"""

from __future__ import annotations

import copy
import time
from collections.abc import Callable, Iterator
from typing import Any

import pytest

from dbcheckup.clients import ClientSession, read_clients
from dbcheckup.dbaccess import ConnectionParams, Session, open_session
from dbcheckup.diagnostics import Finding, run_rules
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


@pytest.fixture
def session(any_db: SampleDatabase) -> Iterator[Session]:
    s = _session(any_db)
    try:
        yield s
    finally:
        s.close()


def _rules(session: Session, *, zero: bool = False) -> list[dict[str, Any]]:
    catalog = load_catalog()
    selection = catalog.select(session.server_version)
    assert selection["target"] is not None
    rules = [
        r
        for r in catalog.rules_for(session.server_version.engine, selection["target"])
        if r["area"] == "clients"
    ]
    if not zero:
        return rules
    zeroed = []
    for rule in rules:
        copied = copy.deepcopy(rule)
        for condition in copied["finding"].get("conditions", []):
            if "param" in condition:
                # o limite da regra passa a valer 0 (padrão do parâmetro)
                for param in copied["params"]:
                    if param["id"] == condition["param"]:
                        param.update(default=0, min=0)
            else:
                condition["value"] = 0
        zeroed.append(copied)
    return zeroed


def _app(item: ClientSession) -> str:
    return item["application"]


def _wait(check: Callable[[], Any], timeout: float = 8.0) -> Any:
    deadline = time.monotonic() + timeout
    while True:
        value = check()
        if value or time.monotonic() > deadline:
            return value
        time.sleep(0.3)


def test_rules_run_clean_without_scenarios(session: Session) -> None:
    result = run_rules(session, _rules(session), language="pt")
    assert result["errors"] == []
    # PostgreSQL: 2 antigas (consulta longa, sessão parada) + 4 novas; MySQL ganha a de rollback
    # E a de transação grande
    assert result["rules_run"] == (8 if session.server_version.engine == "mysql" else 6)


def test_idle_in_transaction_is_listed_and_found(session: Session, any_db: SampleDatabase) -> None:
    with scenarios.idle_in_transaction(any_db, 30):

        def listed() -> list[ClientSession] | None:
            # o MySQL guarda a lista de transações em cache por ~100 ms (INNODB_TRX): a primeira
            # leitura pode ver a sessão ainda sem a transação. Espera-se a transação aparecer.
            found = [
                s for s in read_clients(session)["sessions"] if _app(s) == "dbcheckup-scenario-idle"
            ]
            return [s for s in found if s["state"] == "idle_in_transaction"] or None

        sessions = _wait(listed)
        time.sleep(1.1)
        result = run_rules(session, _rules(session, zero=True), language="pt")
    assert sessions is not None
    assert len(sessions) == 1
    assert sessions[0]["state"] == "idle_in_transaction"
    assert sessions[0]["xact_seconds"] is not None
    # parada: a lista mostra a última consulta nos dois bancos
    assert "update products" in sessions[0]["query"].lower()
    assert result["errors"] == []
    found: list[Finding] = [
        f
        for f in result["findings"]
        if f["rule_id"].endswith(".clients.idle_in_transaction")
        and f["values"]["app"] == "dbcheckup-scenario-idle"
    ]
    assert len(found) == 1
    assert found[0]["values"]["pid"] == str(sessions[0]["pid"])
    assert found[0]["values"]["user_name"] == any_db.user


def test_long_query_is_listed_and_found(session: Session, any_db: SampleDatabase) -> None:
    with scenarios.long_query(any_db, 30):

        def listed() -> list[ClientSession]:
            return [
                s
                for s in read_clients(session)["sessions"]
                if _app(s) == "dbcheckup-scenario-long" and s["state"] == "active"
            ]

        sessions = _wait(listed)
        time.sleep(1.1)
        result = run_rules(session, _rules(session, zero=True), language="pt")
    assert len(sessions) == 1
    assert "sleep" in sessions[0]["query"].lower()
    assert sessions[0]["query_seconds"] is not None
    found = [
        f
        for f in result["findings"]
        if f["rule_id"].endswith(".clients.long_queries")
        and f["values"]["app"] == "dbcheckup-scenario-long"
    ]
    assert len(found) == 1
    assert "sleep" in found[0]["values"]["query"].lower()


def test_own_session_is_not_listed(session: Session) -> None:
    own = session.fetch_all(
        "SELECT pg_backend_pid()"
        if session.server_version.engine == "postgresql"
        else "SELECT CONNECTION_ID()"
    )[0][0]
    assert all(s["pid"] != int(own) for s in read_clients(session)["sessions"])


def test_mysql_idle_time_counts_from_the_end_of_the_last_query(mysql_db: SampleDatabase) -> None:
    """Depois de uma consulta longa, a sessão parada conta desde o FIM dela.

    A consulta dura 4 s e a sessão fica 2 s parada: a duração parada fica perto de 2 s, nunca
    perto dos 6 s desde o início da consulta.
    """
    reader = _session(mysql_db)
    other = scenarios.open_session(mysql_db, "idle")
    try:
        other.execute("SELECT SLEEP(4)")
        time.sleep(2.2)
        mine = [s for s in read_clients(reader)["sessions"] if _app(s) == "dbcheckup-scenario-idle"]
    finally:
        other.close()
        reader.close()
    assert len(mine) == 1
    assert mine[0]["state"] == "idle"
    assert mine[0]["state_seconds"] is not None
    assert 1 <= mine[0]["state_seconds"] <= 4
