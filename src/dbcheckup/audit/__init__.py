"""Prontidão de auditoria: situação das cinco perguntas e o que falta."""

from __future__ import annotations

from dbcheckup.audit.readiness import (
    QUESTIONS,
    TABLES_RULE_SUFFIX,
    CriticalTables,
    QuestionState,
    evaluate,
)
from dbcheckup.audit.report import build_readiness_report

__all__ = [
    "QUESTIONS",
    "TABLES_RULE_SUFFIX",
    "CriticalTables",
    "QuestionState",
    "build_readiness_report",
    "evaluate",
]
