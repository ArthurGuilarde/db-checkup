"""Contexto dos contadores (ADR-007).

    from dbcheckup.context import read_context
    ctx = read_context(session, min_age_days=7)
    ctx["uptime_seconds"], ctx["counters_age_seconds"], ctx["features"], ctx["young"]

Mostra no topo do diagnóstico há quanto tempo o servidor está no ar e há quanto tempo os
contadores acumulam, e se os recursos que alimentam as regras estão ligados. Só lê, em sessão
somente leitura (ADR-008).
"""

from __future__ import annotations

from dbcheckup.context.reader import (
    COUNTER_RULES,
    CounterContext,
    Feature,
    NotReadOnlyError,
    read_context,
)

__all__ = ["COUNTER_RULES", "CounterContext", "Feature", "NotReadOnlyError", "read_context"]
