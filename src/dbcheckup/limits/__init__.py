"""Limites ajustáveis do diagnóstico: catálogo e valores global/por conexão."""

from __future__ import annotations

from dbcheckup.limits.catalog import (
    ACTIVE_DAYS,
    APP_PARAMS,
    COUNTERS_MIN_AGE_DAYS,
    EDITOR_TIMEOUT_S,
    FRAGMENTATION_MIN_MB,
    FRAGMENTATION_MIN_PCT,
    GROUPS,
    INACTIVITY_DAYS,
    SESSION_DURATION_MARGIN_PCT,
    STALE_STATS_DAYS,
    ParamDef,
    Texts,
    app_params,
    merge_params,
    rule_param_defs,
)
from dbcheckup.limits.store import Effective, LimitError, LimitsStore, Source, check_value

__all__ = [
    "ACTIVE_DAYS",
    "APP_PARAMS",
    "COUNTERS_MIN_AGE_DAYS",
    "EDITOR_TIMEOUT_S",
    "FRAGMENTATION_MIN_MB",
    "FRAGMENTATION_MIN_PCT",
    "GROUPS",
    "INACTIVITY_DAYS",
    "SESSION_DURATION_MARGIN_PCT",
    "STALE_STATS_DAYS",
    "Effective",
    "LimitError",
    "LimitsStore",
    "ParamDef",
    "Source",
    "Texts",
    "app_params",
    "check_value",
    "merge_params",
    "rule_param_defs",
]
