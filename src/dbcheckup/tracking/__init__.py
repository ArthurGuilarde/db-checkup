"""Acompanhar consulta: guarda cada execução das versões de uma consulta marcada e
compara a versão anterior com a atual.

    store = TrackingStore(get_database())
    store.create(connection_id, "Carga CartaoICP", current, previous=baseline)
    Sampler(..., tracker=TrackingCollector(connection_id, store))   # coleta junto da amostragem

Só contagens, tempos e texto normalizado ficam no SQLite local, nunca valores. Só há
execuções do período em que o app ficou aberto.
"""

from __future__ import annotations

from dbcheckup.tracking.collector import CollectorStatus, TrackingCollector
from dbcheckup.tracking.detail import (
    CSV_HEADERS,
    MIN_SAMPLE,
    PERIOD_HOURS,
    Comparison,
    TrackingDetail,
    VersionDetail,
    VersionStats,
    build_detail,
    compare_versions,
    executions_csv,
    version_stats,
)
from dbcheckup.tracking.history import executions_from_samples
from dbcheckup.tracking.sources import (
    JoinSuggestion,
    PreviousCandidate,
    SessionDigest,
    SourceStatus,
    probe_sources,
    session_digest,
    suggest_join,
    suggest_previous,
)
from dbcheckup.tracking.store import (
    Execution,
    NewExecution,
    Suggestion,
    Tracking,
    TrackingError,
    TrackingStore,
    Version,
    VersionInput,
)
from dbcheckup.tracking.textnorm import normalize, same_statement, strip_values, write_target

__all__ = [
    "CSV_HEADERS",
    "MIN_SAMPLE",
    "PERIOD_HOURS",
    "CollectorStatus",
    "Comparison",
    "Execution",
    "JoinSuggestion",
    "NewExecution",
    "PreviousCandidate",
    "SessionDigest",
    "SourceStatus",
    "Suggestion",
    "Tracking",
    "TrackingCollector",
    "TrackingDetail",
    "TrackingError",
    "TrackingStore",
    "Version",
    "VersionDetail",
    "VersionInput",
    "VersionStats",
    "build_detail",
    "compare_versions",
    "executions_csv",
    "executions_from_samples",
    "normalize",
    "probe_sources",
    "same_statement",
    "session_digest",
    "strip_values",
    "suggest_join",
    "suggest_previous",
    "version_stats",
    "write_target",
]
