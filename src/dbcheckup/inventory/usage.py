"""Uso recente de tabelas e índices: classifica em ativa, parada, inativa ou sem dados.

A classificação usa só três números: há quantos dias o objeto foi usado pela última vez, há quantos
dias as estatísticas do servidor começaram (zeradas ou servidor ligado) e os dois limites do
usuário: `active_days` (padrão 30) e `inactivity_days` (padrão 60).
"""

from __future__ import annotations

from typing import Literal

UsageStatus = Literal["active", "idle", "inactive", "insufficient", "unknown"]

DEFAULT_ACTIVE_DAYS = 30
DEFAULT_INACTIVITY_DAYS = 60


def classify_usage(
    last_used_days: int | None,
    since_days: int | None,
    *,
    active_days: float = DEFAULT_ACTIVE_DAYS,
    inactivity_days: float = DEFAULT_INACTIVITY_DAYS,
) -> UsageStatus:
    """Estado de uso de um objeto.

    - `active`: usado dentro de `active_days`;
    - `idle` (parada): último uso entre `active_days` e `inactivity_days`;
    - `inactive`: sem uso há mais que `inactivity_days` (ou nunca usado desde o início das
      estatísticas, quando elas cobrem pelo menos esse tempo);
    - `insufficient`: sem uso registrado, mas as estatísticas são mais novas que o limite, então
      ainda não dá para afirmar que está inativa;
    - `unknown`: o servidor não informa uso (PostgreSQL abaixo de 16).
    """
    if last_used_days is not None:
        if last_used_days <= active_days:
            return "active"
        return "idle" if last_used_days <= inactivity_days else "inactive"
    if since_days is None:
        return "unknown"
    return "inactive" if since_days >= inactivity_days else "insufficient"
