"""Relatório por aba: conteúdo, permissão negada e gravação do arquivo."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest

from dbcheckup.report import TABS, ReportInput, build_report, report_filename, save_report

CONNECTION = {
    "id": 1,
    "name": "Loja local",
    "engine": "postgresql",
    "host": "127.0.0.1",
    "port": 55432,
    "username": "dbcheckup",
    "database": "shop",
    "server_version": "17.12",
    "password_saved": True,
}

FINDING = {
    "rule_id": "postgresql.tables.no_primary_key",
    "area": "tables",
    "severity": "warning",
    "object": "public.audit_log",
    "technical_term": "PRIMARY KEY",
    "title": "Tabela sem chave primária",
    "explanation": "A tabela audit_log não tem chave primária.",
    "suggestion": "Declare uma chave primária.",
    "suggested_sql": "ALTER TABLE public.audit_log ADD PRIMARY KEY (id);",
    "suggested_sql_kind": "intervention",
    "docs": [{"url": "https://www.postgresql.org/docs/17/ddl-constraints.html", "title": "PG 17"}],
}

RESULT: dict[str, Any] = {
    "version": {"display": "PostgreSQL 17.12"},
    "rules": {"package_version": "1.0.0", "target": "17", "status": "exact"},
    "findings": [FINDING],
    "errors": [],
    "rules_run": 12,
    "inventory": {
        "tables": [
            {
                "schema": "public",
                "name": "orders",
                "estimated_rows": 20000,
                "total_bytes": 5_000_000,
                "index_bytes": 1_000_000,
                "index_count": 3,
                "has_primary_key": True,
            }
        ],
        "indexes": [
            {
                "schema": "public",
                "table": "orders",
                "name": "idx|status",
                "columns": "status",
                "is_unique": False,
                "bytes": 8192,
                "rows_read": 5,
            }
        ],
        "truncated": False,
    },
}


def make(tab: str, **change: Any) -> ReportInput:
    base: dict[str, Any] = {
        "tab": tab,
        "language": "pt",
        "generated_at": "2026-12-16T10:00:00+00:00",
        "connection": CONNECTION,
        "result": RESULT,
        "app_version": "DB-Checkup 0.1.0",
    }
    base.update(change)
    return ReportInput(**base)


def test_overview_report_has_header_findings_and_command() -> None:
    out = build_report(make("overview"))
    md = out["markdown"]
    assert md.startswith("# Relatório do DB-Checkup: Visão geral")
    assert "Loja local" in md
    assert "PostgreSQL 17.12" in md
    assert "1.0.0 (regras para 17; exact)" in md
    assert "1 achado(s) em 12 regra(s)" in md
    assert "public.audit_log" in md
    assert "```sql\nALTER TABLE public.audit_log ADD PRIMARY KEY (id);\n```" in md
    assert "Altera o banco" in md
    assert "https://www.postgresql.org/docs/17/ddl-constraints.html" in md


def test_report_never_has_a_password() -> None:
    conn = {**CONNECTION, "password": "segredo123", "password_saved": True}
    out = build_report(make("overview", connection=conn))
    assert "segredo123" not in out["markdown"]
    assert "segredo123" not in out["html"]


def test_tables_tab_lists_tables_and_escapes_pipes() -> None:
    out = build_report(make("tables-indexes"))
    assert "## Tabelas (1)" in out["markdown"]
    assert "idx\\|status" in out["markdown"]
    assert "4.8 MB" in out["markdown"]


def test_english_report() -> None:
    out = build_report(make("overview", language="en"))
    assert out["markdown"].startswith("# DB-Checkup report: Overview")
    assert "What is happening" in out["markdown"]


def test_denied_read_is_reported_instead_of_hidden() -> None:
    denied = {"code": "permission_denied", "message": "permission denied for view pg_stat_activity"}
    out = build_report(make("clients", result=None, read_error=denied))
    assert "O que não foi possível ler" in out["markdown"]
    assert "permission denied for view pg_stat_activity" in out["markdown"]
    assert "só o que o usuário da conexão conseguiu ler" in out["markdown"]


def test_rule_errors_are_listed_as_unread() -> None:
    result = {
        **RESULT,
        "findings": [],
        "errors": [
            {
                "rule_id": "x",
                "title": "Índices sem uso",
                "message": "m",
                "detail": "permission denied",
            }
        ],
    }
    out = build_report(make("overview", result=result))
    assert "Regra Índices sem uso: permission denied" in out["markdown"]
    assert "Nenhum achado." in out["markdown"]


def test_html_is_printable_and_escaped() -> None:
    finding = {**FINDING, "title": "<script>alert(1)</script>"}
    out = build_report(make("overview", result={**RESULT, "findings": [finding]}))
    assert out["html"].startswith("<!DOCTYPE html>")
    assert "@media print" in out["html"]
    assert "<script>alert" not in out["html"]
    assert "&lt;script&gt;" in out["html"]


def test_access_log_tab_unreadable_explains_why() -> None:
    result = {
        **RESULT,
        "access_log": {
            "enabled": True,
            "readable": False,
            "reason": "permission_denied",
            "settings": {},
        },
    }
    out = build_report(make("access-log", result=result))
    assert "não conseguiu ler o registro: permission_denied" in out["markdown"]


@pytest.mark.parametrize("tab", TABS)
def test_every_tab_builds(tab: str) -> None:
    result = {
        **RESULT,
        "clients": {"sessions": [], "truncated": False},
        "access_log": {
            "enabled": False,
            "readable": False,
            "reason": "logging_off",
            "settings": {},
        },
    }
    out = build_report(make(tab, result=result))
    assert out["filename"].endswith(".md")
    assert out["markdown"].endswith("\n")


def test_filename_is_safe() -> None:
    name = report_filename("Loja/../local ão", "overview", "2026-12-16T10:00:00+00:00")
    assert name == "dbcheckup-overview-loja-local-o-202612161000.md"


def test_save_writes_utf8_where_the_user_chose(tmp_path: Path) -> None:
    target = tmp_path / "pasta" / "r.md"
    path = save_report("# olá\n", "r.md", chooser=lambda name: str(target))
    assert path == str(target)
    assert target.read_text(encoding="utf-8") == "# olá\n"


def test_save_cancelled_writes_nothing(tmp_path: Path) -> None:
    assert save_report("x", "r.md", chooser=lambda name: None) is None


def test_save_strips_directories_from_the_suggested_name() -> None:
    seen: list[str] = []
    save_report("x", "../../etc/passwd", chooser=seen.append)
    assert seen == ["passwd"]


def test_markdown_is_visual_summary_toc_badges_and_collapsible() -> None:
    """Resumo, índice, tabela de achados, selos com emoji, SQL e <details>."""
    out = build_report(make("overview"))
    md = out["markdown"]
    assert "### Totais por severidade" in md
    assert "| 🔴 crítico | 0 |" in md
    assert "| 🟡 atenção | 1 |" in md
    assert "## Índice" in md
    assert "- [Achados (1)](#achados-1)" in md
    assert "| Severidade | Objeto | Achado |" in md
    assert "<details>\n<summary>" in md
    assert "</details>" in md
    assert "```sql\nALTER TABLE public.audit_log ADD PRIMARY KEY (id);\n```" in md
    # índice vem antes dos achados
    assert md.index("## Índice") < md.index("## Achados")


def test_long_tables_are_collapsed_and_html_keeps_everything_open() -> None:
    """Tabelas longas recolhíveis; no HTML (PDF) tudo aberto e com âncoras."""
    base = RESULT["inventory"]["tables"][0]
    tables = [{**base, "name": f"t{i}"} for i in range(40)]
    result = {**RESULT, "inventory": {**RESULT["inventory"], "tables": tables}}
    out = build_report(make("tables-indexes", result=result))
    assert "<summary>40 linhas</summary>" in out["markdown"]
    assert "<details open>" in out["html"]
    assert 'id="achados-1"' in out["html"]
    assert 'href="#achados-1"' in out["html"]


def test_report_without_findings_keeps_unread_section_and_no_password() -> None:
    """Mantém "O que não foi possível ler" e nunca traz senha."""
    denied = {"code": "permission_denied", "message": "permission denied"}
    conn = {**CONNECTION, "password": "segredo123"}
    out = build_report(make("clients", result=None, read_error=denied, connection=conn))
    assert "## O que não foi possível ler" in out["markdown"]
    assert "segredo123" not in out["markdown"] + out["html"]
