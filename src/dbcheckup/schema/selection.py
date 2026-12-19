"""Tabelas marcadas na árvore de seleção, guardadas por conexão.

A chave de cada tabela é `schema.tabela`, a mesma do diagrama. Ficam nas preferências do banco
local; apagar a conexão apaga a seleção dela. Lista vazia = nada marcado.
"""

from __future__ import annotations

from typing import Any

from dbcheckup.settings import SettingsStore

_PREFIX = "er.selection."
MAX_SELECTED = 20000


class TableSelection:
    def __init__(self, settings: SettingsStore) -> None:
        self.settings = settings

    def _key(self, connection_id: int) -> str:
        return f"{_PREFIX}{int(connection_id)}"

    def get(self, connection_id: int) -> list[str]:
        value = self.settings.get(self._key(connection_id), [])
        if not isinstance(value, list):
            return []
        return [name for name in value if isinstance(name, str) and name]

    def save(self, connection_id: int, tables: list[Any]) -> list[str]:
        """Grava a seleção sem repetidos; levanta ValueError se algo estiver fora do formato."""
        if len(tables) > MAX_SELECTED:
            raise ValueError(f"mais de {MAX_SELECTED} tabelas")
        clean: list[str] = []
        seen: set[str] = set()
        for name in tables:
            if not isinstance(name, str) or not name:
                raise ValueError(f"tabela inválida: {name!r}")
            if name not in seen:
                seen.add(name)
                clean.append(name)
        self.settings.set(self._key(connection_id), clean)
        return clean

    def delete(self, connection_id: int) -> None:
        self.settings.set(self._key(connection_id), [])
