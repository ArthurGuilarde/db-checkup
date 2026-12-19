"""Regras de prontidão de auditoria contra o ambiente de teste."""

import dataclasses

from dbcheckup.dbaccess import ConnectionParams, open_session
from dbcheckup.diagnostics import run_rules
from dbcheckup.rules import load_catalog
from testenv.settings import SampleDatabase


def test_audit_rules_run_without_error(any_db: SampleDatabase) -> None:
    """As cinco regras rodam no banco real; sem auditoria instalada, avisa."""
    params = ConnectionParams(
        engine="postgresql" if any_db.engine == "postgresql" else "mysql",
        host=any_db.host,
        port=any_db.port,
        username=any_db.user,
        password=any_db.password,
        database=any_db.database,
    )
    session = open_session(dataclasses.replace(params))
    try:
        catalog = load_catalog()
        selection = catalog.select(session.server_version)
        assert selection["target"] is not None
        rules = [
            r for r in catalog.rules_for(any_db.engine, selection["target"]) if r["area"] == "audit"
        ]
        result = run_rules(session, rules, language="pt")
    finally:
        session.close()
    assert len(rules) == 5
    assert result["errors"] == []
    objects = [f["object"] for f in result["findings"]]
    schema = "public" if any_db.engine == "postgresql" else "shop"
    assert f"{schema}.audit_log" in objects  # sem trigger no ambiente de teste
