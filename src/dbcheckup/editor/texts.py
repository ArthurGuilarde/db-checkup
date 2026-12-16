"""Texto do editor SQL de cada conexão, guardado entre aberturas do app (preferências locais)."""

from __future__ import annotations

from dbcheckup.settings import SettingsStore

MAX_TEXT_CHARS = 1_000_000
_PREFIX = "editor.text."


class EditorTexts:
    def __init__(self, settings: SettingsStore) -> None:
        self.settings = settings

    def get(self, connection_id: int) -> str:
        value = self.settings.get(f"{_PREFIX}{int(connection_id)}", "")
        return value if isinstance(value, str) else ""

    def save(self, connection_id: int, text: str) -> None:
        if len(text) > MAX_TEXT_CHARS:
            raise ValueError(f"texto do editor passa de {MAX_TEXT_CHARS} caracteres")
        self.settings.set(f"{_PREFIX}{int(connection_id)}", text)

    def delete(self, connection_id: int) -> None:
        self.settings.set(f"{_PREFIX}{int(connection_id)}", "")


ROW_LIMIT_CHOICES = (100, 500, 1000, 5000, 10_000)
_MAX_ROWS_KEY = "editor.max_rows"


class EditorPrefs:
    """Limite de linhas da grade do editor, um para o app todo."""

    def __init__(self, settings: SettingsStore, default: int) -> None:
        self.settings = settings
        self.default = default

    def max_rows(self) -> int:
        value = self.settings.get(_MAX_ROWS_KEY, self.default)
        return value if isinstance(value, int) and value in ROW_LIMIT_CHOICES else self.default

    def set_max_rows(self, value: int) -> int:
        if value not in ROW_LIMIT_CHOICES:
            raise ValueError(f"limite de linhas precisa ser um de {ROW_LIMIT_CHOICES}")
        self.settings.set(_MAX_ROWS_KEY, value)
        return value
