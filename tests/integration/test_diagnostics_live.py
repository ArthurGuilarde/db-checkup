"""Diagnóstico contra o ambiente de teste: regras embutidas acham a tabela sem PK."""

import dataclasses

from dbcheckup.dbaccess import ConnectionParams, open_session
from dbcheckup.diagnostics import run_rules
from dbcheckup.rules import load_catalog
from testenv.settings import SampleDatabase


def _params(db: SampleDatabase, **change: object) -> ConnectionParams:
    params = ConnectionParams(
        engine="postgresql" if db.engine == "postgresql" else "mysql",
        host=db.host,
        port=db.port,
        username=db.user,
        password=db.password,
        database=db.database,
    )
    return dataclasses.replace(params, **change)  # type: ignore[arg-type]


def test_builtin_rules_find_table_without_primary_key(any_db: SampleDatabase) -> None:
    session = open_session(_params(any_db))
    try:
        catalog = load_catalog()
        selection = catalog.select(session.server_version)
        assert selection["status"] == "exact"
        assert selection["target"] is not None
        # As regras de auditoria listam tabelas sem trigger; este teste é da regra de PK
        rules = [
            r for r in catalog.rules_for(any_db.engine, selection["target"]) if r["area"] != "audit"
        ]
        result = run_rules(session, rules, language="pt")
    finally:
        session.close()
    assert result["errors"] == []
    schema = "public" if any_db.engine == "postgresql" else "shop"
    objects = [f["object"] for f in result["findings"]]
    assert f"{schema}.audit_log" in objects
    assert f"{schema}.orders" not in objects


def test_diagnostic_session_is_read_only(any_db: SampleDatabase) -> None:
    sql = (
        "SELECT current_setting('transaction_read_only')"
        if any_db.engine == "postgresql"
        else "SELECT @@transaction_read_only"
    )
    session = open_session(_params(any_db))
    try:
        assert session.read_only
        assert str(session.fetch_all(sql)[0][0]) in ("on", "1")
    finally:
        session.close()
