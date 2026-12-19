"""Onde gravar o relatório: o usuário escolhe no diálogo de salvar do sistema."""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path
from typing import Any

from dbcheckup.paths import config_dir

#: Escolhe o arquivo. Recebe o nome sugerido; devolve o caminho ou None se o usuário cancelou.
Chooser = Callable[[str], str | None]


def reports_dir() -> Path:
    """Pasta usada quando não há janela para mostrar o diálogo (testes, fora do app)."""
    return config_dir() / "reports"


def window_chooser(filename: str) -> str | None:  # pragma: no cover - precisa da janela real
    """Diálogo "Salvar como" do sistema pela janela do pywebview."""
    import webview  # noqa: PLC0415 - só existe com a janela aberta

    windows: list[Any] = list(webview.windows)
    if not windows:
        path = reports_dir() / filename
        return str(path)
    save_type = getattr(getattr(webview, "FileDialog", None), "SAVE", None) or webview.SAVE_DIALOG
    chosen = windows[0].create_file_dialog(save_type, save_filename=filename)
    if not chosen:
        return None
    return str(chosen if isinstance(chosen, str) else chosen[0])


def save_report(content: str, filename: str, chooser: Chooser | None = None) -> str | None:
    """Grava `content` (UTF-8) no caminho escolhido. None quando o usuário cancela."""
    safe = Path(filename).name or "relatorio.md"
    pick = chooser or window_chooser
    chosen = pick(safe)
    if chosen is None:
        return None
    path = Path(chosen)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(content, encoding="utf-8", newline="\n")
    return str(path)


def save_report_bytes(data: bytes, filename: str, chooser: Chooser | None = None) -> str | None:
    """Como `save_report`, para arquivos binários (xlsx). None quando o usuário cancela."""
    safe = Path(filename).name or "dados.bin"
    chosen = (chooser or window_chooser)(safe)
    if chosen is None:
        return None
    path = Path(chosen)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data)
    return str(path)
