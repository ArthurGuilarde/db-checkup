"""Preferências do usuário, guardadas na tabela `preferences` do banco local.

Cada preferência é uma chave com valor em JSON. Antes do banco local, o idioma ficava em
`settings.json` na mesma pasta: na primeira leitura ele é importado para o banco e o arquivo vira
`settings.json.migrated` (fica como cópia, nada se perde).
"""

from __future__ import annotations

import contextlib
import json
from pathlib import Path
from typing import Any

from dbcheckup.paths import CONFIG_DIR_ENV, config_dir
from dbcheckup.storage import Database, get_database

__all__ = [
    "CONFIG_DIR_ENV",
    "LEGACY_FILE_NAME",
    "SUPPORTED_LANGUAGES",
    "SettingsStore",
    "config_dir",
]

SUPPORTED_LANGUAGES = ("pt", "en")
LEGACY_FILE_NAME = "settings.json"


class SettingsStore:
    def __init__(self, directory: Path | None = None) -> None:
        self._directory = directory

    @property
    def db(self) -> Database:
        db = get_database(self._directory)
        self._import_legacy_file(db)
        return db

    def get(self, key: str, default: Any = None) -> Any:
        rows = self.db.query("SELECT value FROM preferences WHERE key = ?", (key,))
        if not rows:
            return default
        try:
            return json.loads(rows[0]["value"])
        except json.JSONDecodeError:
            return default

    def set(self, key: str, value: Any) -> None:
        with self.db.transaction() as conn:
            conn.execute(
                "INSERT INTO preferences (key, value) VALUES (?, ?) "
                "ON CONFLICT (key) DO UPDATE SET value = excluded.value, "
                "updated_at = strftime('%Y-%m-%dT%H:%M:%SZ', 'now')",
                (key, json.dumps(value, ensure_ascii=False)),
            )

    def get_language(self) -> str | None:
        language = self.get("language")
        return language if language in SUPPORTED_LANGUAGES else None

    def set_language(self, language: str) -> None:
        if language not in SUPPORTED_LANGUAGES:
            raise ValueError(f"idioma não suportado: {language}")
        self.set("language", language)

    def _import_legacy_file(self, db: Database) -> None:
        legacy = db.path.parent / LEGACY_FILE_NAME
        if not legacy.exists():
            return
        try:
            data = json.loads(legacy.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError, UnicodeDecodeError):
            data = None
        language = data.get("language") if isinstance(data, dict) else None
        if language in SUPPORTED_LANGUAGES:
            with db.transaction() as conn:
                conn.execute(
                    "INSERT OR IGNORE INTO preferences (key, value) VALUES ('language', ?)",
                    (json.dumps(language),),
                )
        with contextlib.suppress(OSError):
            legacy.replace(legacy.with_name(LEGACY_FILE_NAME + ".migrated"))
