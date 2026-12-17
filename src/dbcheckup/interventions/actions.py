"""Preferências do histórico de ações e a exportação em Markdown."""

from __future__ import annotations

from collections.abc import Sequence

from dbcheckup.interventions.log import LogEntry
from dbcheckup.settings import SettingsStore

LIMIT_KEY = "actions_log.limit"
KEEP_DAYS_KEY = "actions_log.keep_days"
DEFAULT_LIMIT = 30
DEFAULT_KEEP_DAYS = 90
LIMIT_RANGE = (10, 500)
KEEP_DAYS_RANGE = (7, 3650)


def _clamped(value: object, default: int, bounds: tuple[int, int]) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        return default
    return value if bounds[0] <= value <= bounds[1] else default


class ActionsPrefs:
    """Quantas ações a tela mostra e por quantos dias elas ficam guardadas."""

    def __init__(self, settings: SettingsStore) -> None:
        self.settings = settings

    def limit(self) -> int:
        return _clamped(self.settings.get(LIMIT_KEY), DEFAULT_LIMIT, LIMIT_RANGE)

    def keep_days(self) -> int:
        return _clamped(self.settings.get(KEEP_DAYS_KEY), DEFAULT_KEEP_DAYS, KEEP_DAYS_RANGE)

    def set(self, limit: int | None = None, keep_days: int | None = None) -> None:
        for name, value, bounds in (
            ("quantidade mostrada", limit, LIMIT_RANGE),
            ("dias guardados", keep_days, KEEP_DAYS_RANGE),
        ):
            if value is None:
                continue
            if (
                isinstance(value, bool)
                or not isinstance(value, int)
                or not (bounds[0] <= value <= bounds[1])
            ):
                raise ValueError(f"{name} precisa ser um inteiro de {bounds[0]} a {bounds[1]}")
        if limit is not None:
            self.settings.set(LIMIT_KEY, limit)
        if keep_days is not None:
            self.settings.set(KEEP_DAYS_KEY, keep_days)


_TEXTS = {
    "pt": {
        "title": "Histórico de ações",
        "empty": "Nenhuma ação registrada.",
        "kinds": {
            "intervention": "Intervenção",
            "finding": "Executar de achado",
            "grid_edit": "Edição na grade",
            "editor_write": "Escrita no editor SQL",
            "safe_mode": "Modo seguro",
            "setting": "Configuração",
        },
        "ok": "ok",
        "error": "erro",
        "all": "todas as conexões",
        "no_connection": "(sem conexão)",
        "count": "{n} ações, da mais nova para a mais antiga",
    },
    "en": {
        "title": "Action history",
        "empty": "No actions recorded.",
        "kinds": {
            "intervention": "Intervention",
            "finding": "Run from a finding",
            "grid_edit": "Grid edit",
            "editor_write": "SQL editor write",
            "safe_mode": "Safe mode",
            "setting": "Setting",
        },
        "ok": "ok",
        "error": "error",
        "all": "all connections",
        "no_connection": "(no connection)",
        "count": "{n} actions, newest first",
    },
}


def export_markdown(entries: Sequence[LogEntry], language: str = "pt") -> str:
    """Lista das ações em Markdown, na ordem recebida (mais novas primeiro)."""
    text = _TEXTS.get(language, _TEXTS["pt"])
    kinds = text["kinds"]
    assert isinstance(kinds, dict)
    lines = [f"# {text['title']}", ""]
    if not entries:
        return "\n".join([*lines, str(text["empty"]), ""])
    lines += [str(text["count"]).format(n=len(entries)), ""]
    for entry in entries:
        name = entry["connection_name"] or str(text["no_connection"])
        status = str(text["ok" if entry["status"] == "ok" else "error"])
        duration = "" if entry["duration_ms"] is None else f" · {entry['duration_ms']} ms"
        lines += [
            f"## {entry['executed_at']} · {name} · {kinds.get(entry['kind'], entry['kind'])}",
            "",
            f"**{status}**{duration}",
            "",
            "```sql",
            entry["sql"],
            "```",
            "",
        ]
        if entry["result"]:
            lines += [entry["result"], ""]
    return "\n".join(lines)
