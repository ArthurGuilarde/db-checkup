"""Diagnósticos: roda as regras do pacote (ADR-007) numa sessão somente leitura (ADR-008)."""

from __future__ import annotations

from dbcheckup.diagnostics.executor import (
    Finding,
    NotReadOnlyError,
    RuleError,
    RuleErrorCode,
    RunResult,
    run_rules,
)

__all__ = ["Finding", "NotReadOnlyError", "RuleError", "RuleErrorCode", "RunResult", "run_rules"]
