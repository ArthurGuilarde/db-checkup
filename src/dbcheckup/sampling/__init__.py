"""Histórico de clientes por amostragem.

Enquanto uma conexão está ligada no app, uma thread lê os clientes conectados
(`dbcheckup.clients.read_clients`) a cada intervalo e grava no banco local. As amostras
mais velhas que o tempo de guarda são apagadas a cada rodada. Nada é coletado com o app fechado.

Decisão de projeto: intervalo de 30 s e guarda de 7 dias, os dois configuráveis
(preferências `sampling.interval_seconds` e `sampling.retention_days`).

    manager = sampler_manager()
    manager.start(connection_id, opener)   # opener() abre uma sessão somente leitura
    manager.stop(connection_id)            # Desconectar, editar ou apagar a conexão
    manager.stop_all()                     # o app fechou
"""

from __future__ import annotations

from dbcheckup.sampling.sampler import (
    Sampler,
    SamplerManager,
    SamplerStatus,
    sampler_manager,
)
from dbcheckup.sampling.store import (
    DEFAULT_INTERVAL_SECONDS,
    DEFAULT_MAX_ROWS,
    DEFAULT_RETENTION_DAYS,
    INTERVAL_RANGE,
    MAX_ROWS_RANGE,
    RETENTION_RANGE,
    ClientHistory,
    ClientKey,
    HistoryBucket,
    HistoryStats,
    MaintenanceResult,
    SampleStore,
    SamplingSettings,
    SeenClient,
    SessionSample,
    client_host,
    get_settings,
    set_settings,
)

__all__ = [
    "DEFAULT_INTERVAL_SECONDS",
    "DEFAULT_MAX_ROWS",
    "DEFAULT_RETENTION_DAYS",
    "INTERVAL_RANGE",
    "MAX_ROWS_RANGE",
    "RETENTION_RANGE",
    "ClientHistory",
    "ClientKey",
    "HistoryBucket",
    "HistoryStats",
    "MaintenanceResult",
    "SampleStore",
    "Sampler",
    "SamplerManager",
    "SamplerStatus",
    "SamplingSettings",
    "SeenClient",
    "SessionSample",
    "client_host",
    "get_settings",
    "sampler_manager",
    "set_settings",
]
