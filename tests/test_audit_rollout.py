"""Implantação guiada da auditoria: o plano, o que roda e o que vira passo a passo."""

from __future__ import annotations

from typing import Any

from dbcheckup.audit import rollout
from dbcheckup.bridge.api import BridgeApi
from dbcheckup.editor.classify import write_statements


def missing(rule_id: str, obj: str = "", kind: str = "finding") -> dict[str, Any]:
    return {
        "rule_id": rule_id,
        "kind": kind,
        "object": obj,
        "title": rule_id,
        "suggestion": "",
        "severity": "warning",
    }


def readiness(*items: dict[str, Any]) -> dict[str, Any]:
    return {"questions": [{"question": "what", "missing": list(items)}]}


def by_id(plan: Any) -> dict[str, dict[str, Any]]:
    return {i["id"]: i for i in plan["items"]}


PG_TABLES = "postgresql.audit.tables_without_trigger"
MY_TABLES = "mysql.audit.tables_without_trigger"


def test_postgres_plan_has_trail_table_function_and_one_trigger_per_critical_table() -> None:
    """SQL da tabela no padrão, da função e do trigger de cada tabela crítica."""
    plan = rollout.build_plan(
        "postgresql", readiness(missing(PG_TABLES, "public.orders"), missing(PG_TABLES, "x.y z"))
    )
    items = by_id(plan)
    assert list(items) == [
        "trail_table",
        "trail_function",
        "trigger:public.orders",
        "trigger:x.y z",
    ]
    assert plan["tables"] == ["public.orders", "x.y z"]
    table_sql = "\n".join(items["trail_table"]["statements"])
    for column in rollout.TRAIL_COLUMNS:
        assert column in table_sql
    assert all(i["kind"] == "apply" for i in items.values())
    assert 'ON "x"."y z"' in items["trigger:x.y z"]["statements"][0]
    assert "to_jsonb(OLD)" in items["trail_function"]["statements"][0]


def test_every_statement_of_an_apply_item_is_a_write_and_fits_the_run_limit() -> None:
    """Tudo que o app aplica passa pela intervenção confirmada (escrita, ≤ 10)."""
    plan = rollout.build_plan(
        "postgresql",
        readiness(
            missing(PG_TABLES, "public.orders"),
            missing("postgresql.audit.server_audit_missing", "pgaudit (not_configured)"),
        ),
    )
    for item in plan["items"]:
        assert item["kind"] == "apply"
        assert 0 < len(item["statements"]) <= 10
        assert write_statements(item["statements"]), item["id"]


def test_pgaudit_not_loaded_is_manual_but_not_configured_is_applied() -> None:
    """Pgaudit fora do preload exige reinício (passo a passo); depois, aplica."""
    loaded = rollout.build_plan(
        "postgresql",
        readiness(missing("postgresql.audit.server_audit_missing", "pgaudit (not_loaded)")),
    )
    item = by_id(loaded)["manual:pgaudit"]
    assert item["kind"] == "manual"
    assert item["statements"] == []
    assert len(item["steps"]) >= 3
    assert any("shared_preload_libraries" in s for s in item["steps"])
    configured = rollout.build_plan(
        "postgresql",
        readiness(missing("postgresql.audit.server_audit_missing", "pgaudit (not_configured)")),
    )
    apply = by_id(configured)["pgaudit"]
    assert apply["kind"] == "apply"
    assert apply["statements"][0] == "CREATE EXTENSION IF NOT EXISTS pgaudit"
    assert "pgaudit.log" in apply["statements"][1]


def test_server_side_gaps_are_step_by_step_never_statements() -> None:
    """Audit plugin, contas, nome da aplicação e fuso viram passo a passo."""
    plan = rollout.build_plan(
        "mysql",
        readiness(
            missing("mysql.audit.server_audit_missing", "audit_log (not_installed)"),
            missing("mysql.audit.shared_accounts", "app"),
            missing("mysql.audit.application_name_missing", "app @ 10.0.0.1"),
            missing("mysql.audit.clock_timezone", "time_zone = SYSTEM"),
        ),
    )
    assert [i["kind"] for i in plan["items"]] == ["manual"] * 4
    assert all(i["statements"] == [] and i["steps"] for i in plan["items"])
    assert "app" in by_id(plan)["manual:accounts"]["description"]


def test_mysql_triggers_need_the_columns_and_cover_the_three_actions() -> None:
    """Três triggers (INSERT, UPDATE, DELETE) com JSON antes/depois."""
    result = readiness(missing(MY_TABLES, "shop.orders"), missing(MY_TABLES, "shop.sem_colunas"))
    plan = rollout.build_plan("mysql", result, {"shop.orders": ["id", "total"]})
    items = by_id(plan)
    assert "trigger:shop.sem_colunas" not in items
    statements = items["trigger:shop.orders"]["statements"]
    assert len(statements) == 6
    creates = [s for s in statements if s.startswith("CREATE TRIGGER")]
    assert [("AFTER INSERT" in s, "AFTER UPDATE" in s, "AFTER DELETE" in s) for s in creates] == [
        (True, False, False),
        (False, True, False),
        (False, False, True),
    ]
    assert "JSON_OBJECT('id', NEW.`id`, 'total', NEW.`total`)" in creates[0]
    assert "OLD.`total`" in creates[2]
    assert all(len(rollout.mysql_trigger_name("t" * 80, a)) <= 64 for a in ("ins", "upd", "del"))
    assert write_statements(statements) == list(range(6))


def test_nothing_missing_gives_an_empty_plan() -> None:
    assert rollout.build_plan("postgresql", readiness())["items"] == []


def test_plan_texts_follow_the_language() -> None:
    result = readiness(missing(PG_TABLES, "public.orders"))
    pt = rollout.build_plan("postgresql", result, language="pt")["items"][0]["title"]
    en = rollout.build_plan("postgresql", result, language="en")["items"][0]["title"]
    assert pt != en


def test_rollout_plan_command_rejects_a_result_that_is_not_the_readiness() -> None:
    """O comando só aceita a resposta de audit.readiness."""
    api = BridgeApi()
    res = api.call("audit.rollout_plan", {"id": 1, "result": {"nope": 1}})
    assert res["ok"] is False
    assert res["error"]["code"] == "invalid_params"
