"""Valores dos limites no banco local: global (preferências) e por conexão.

Ordem de resolução: sobrescrita da conexão, valor global, padrão do catálogo.
"""

from __future__ import annotations

import math
import re
from collections.abc import Iterable
from typing import Literal, TypedDict

from dbcheckup.limits.catalog import ParamDef
from dbcheckup.settings import SettingsStore
from dbcheckup.storage import Database

Source = Literal["connection", "global", "default"]
PREF_PREFIX = "limit."
PARAM_ID_RE = re.compile(r"^[a-z][a-z0-9_]*$")


class Effective(TypedDict):
    value: float
    source: Source


class LimitError(ValueError):
    """Valor ou limite inválido (mensagem para o usuário)."""


def check_value(param: ParamDef, value: object) -> float:
    if isinstance(value, bool) or not isinstance(value, int | float):
        raise LimitError(f"“{param['label']['pt']}” precisa de um número.")
    number = float(value)
    if not math.isfinite(number):
        raise LimitError(f"“{param['label']['pt']}” precisa de um número.")
    if not param["min"] <= number <= param["max"]:
        low, high = f"{param['min']:g}", f"{param['max']:g}"
        raise LimitError(f"“{param['label']['pt']}” aceita de {low} a {high} {param['unit']}.")
    return number


class LimitsStore:
    def __init__(self, db: Database, settings: SettingsStore) -> None:
        self._db = db
        self._settings = settings

    # --- leitura ---------------------------------------------------------------------------

    def global_values(self) -> dict[str, float]:
        rows = self._db.query(
            "SELECT key, value FROM preferences WHERE key LIKE ?", (PREF_PREFIX + "%",)
        )
        out: dict[str, float] = {}
        for row in rows:
            value = self._settings.get(row["key"])
            if isinstance(value, int | float) and not isinstance(value, bool):
                out[row["key"][len(PREF_PREFIX) :]] = float(value)
        return out

    def connection_values(self, connection_id: int) -> dict[str, float]:
        rows = self._db.query(
            "SELECT param_id, value FROM connection_limits WHERE connection_id = ?",
            (connection_id,),
        )
        return {r["param_id"]: float(r["value"]) for r in rows}

    def effective(
        self, params: Iterable[ParamDef], connection_id: int | None = None
    ) -> dict[str, Effective]:
        """Valor efetivo de cada limite e de onde ele vem."""
        glob = self.global_values()
        conn = self.connection_values(connection_id) if connection_id is not None else {}
        out: dict[str, Effective] = {}
        for p in params:
            if p["id"] in conn:
                out[p["id"]] = {"value": conn[p["id"]], "source": "connection"}
            elif p["id"] in glob:
                out[p["id"]] = {"value": glob[p["id"]], "source": "global"}
            else:
                out[p["id"]] = {"value": float(p["default"]), "source": "default"}
        return out

    # --- escrita ---------------------------------------------------------------------------

    def set_global(self, param: ParamDef, value: object) -> float:
        number = check_value(param, value)
        self._settings.set(PREF_PREFIX + param["id"], number)
        return number

    def clear_global(self, param_id: str) -> None:
        self._check_id(param_id)
        with self._db.transaction() as conn:
            conn.execute("DELETE FROM preferences WHERE key = ?", (PREF_PREFIX + param_id,))

    def set_connection(self, connection_id: int, param: ParamDef, value: object) -> float:
        number = check_value(param, value)
        with self._db.transaction() as conn:
            conn.execute(
                "INSERT INTO connection_limits (connection_id, param_id, value) VALUES (?, ?, ?) "
                "ON CONFLICT (connection_id, param_id) DO UPDATE SET value = excluded.value",
                (connection_id, param["id"], number),
            )
        return number

    def clear_connection(self, connection_id: int, param_id: str) -> None:
        self._check_id(param_id)
        with self._db.transaction() as conn:
            conn.execute(
                "DELETE FROM connection_limits WHERE connection_id = ? AND param_id = ?",
                (connection_id, param_id),
            )

    @staticmethod
    def _check_id(param_id: str) -> None:
        if not PARAM_ID_RE.match(param_id):
            raise LimitError(f"Limite inválido: {param_id}")
