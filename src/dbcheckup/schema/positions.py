"""Posições das tabelas no diagrama ER, guardadas por conexão.

A chave de cada tabela é `schema.tabela` (como o diagrama a chama). Ficam nas preferências do
banco local; apagar a conexão apaga as posições dela.
"""

from __future__ import annotations

import math
from typing import Any

from dbcheckup.settings import SettingsStore

_PREFIX = "er.positions."
MAX_POSITIONS = 5000
MAX_COORDINATE = 1_000_000.0
_POINT_SIZE = 2

Positions = dict[str, tuple[float, float]]


class ErPositions:
    def __init__(self, settings: SettingsStore) -> None:
        self.settings = settings

    def _key(self, connection_id: int) -> str:
        return f"{_PREFIX}{int(connection_id)}"

    def get(self, connection_id: int) -> Positions:
        value = self.settings.get(self._key(connection_id), {})
        if not isinstance(value, dict):
            return {}
        result: Positions = {}
        for name, point in value.items():
            parsed = _point(point)
            if isinstance(name, str) and parsed is not None:
                result[name] = parsed
        return result

    def save(self, connection_id: int, positions: dict[str, Any]) -> Positions:
        """Grava as posições; levanta ValueError se algo estiver fora do formato."""
        if len(positions) > MAX_POSITIONS:
            raise ValueError(f"mais de {MAX_POSITIONS} posições")
        clean: Positions = {}
        for name, point in positions.items():
            parsed = _point(point)
            if not isinstance(name, str) or not name or parsed is None:
                raise ValueError(f"posição inválida para {name!r}")
            clean[name] = parsed
        self.settings.set(self._key(connection_id), {k: list(v) for k, v in clean.items()})
        return clean

    def delete(self, connection_id: int) -> None:
        self.settings.set(self._key(connection_id), {})


def _point(value: Any) -> tuple[float, float] | None:
    if not isinstance(value, (list, tuple)) or len(value) != _POINT_SIZE:
        return None
    x, y = value
    if isinstance(x, bool) or isinstance(y, bool):
        return None
    if not isinstance(x, (int, float)) or not isinstance(y, (int, float)):
        return None
    if not (math.isfinite(x) and math.isfinite(y)):
        return None
    if abs(x) > MAX_COORDINATE or abs(y) > MAX_COORDINATE:
        return None
    return (float(x), float(y))
