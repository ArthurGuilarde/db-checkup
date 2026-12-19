"""Janela nativa do DB-Checkup (pywebview), que abre a interface compilada pelo Vite (ADR-005).

A interface é um único `index.html` local (JS, CSS e fontes embutidos), aberto direto do disco:
sem servidor de rede e sem internet.
"""

from __future__ import annotations

import sys
from dataclasses import dataclass
from pathlib import Path
from types import ModuleType
from typing import Any

from dbcheckup import APP_NAME
from dbcheckup.bridge import BridgeApi

BACKGROUND_COLOR = "#0f172a"  # mesmo fundo do tema escuro, evita o clarão branco ao abrir


@dataclass(frozen=True)
class WindowConfig:
    title: str = APP_NAME
    width: int = 1280
    height: int = 800
    min_size: tuple[int, int] = (960, 600)
    background_color: str = BACKGROUND_COLOR


APP_USER_MODEL_ID = "DBCheckup.App"


def set_taskbar_identity(platform: str | None = None, windll: Any = None) -> bool:
    """No Windows, dá ao app a própria identidade na barra de tarefas.

    Sem isso a barra agrupa a janela sob o Python e pode mostrar o ícone dele; com o identificador
    próprio ela usa o ícone do executável. Fora do Windows não faz nada. Devolve se aplicou.
    """
    if (platform or sys.platform) != "win32":
        return False
    try:
        if windll is None:
            import ctypes  # noqa: PLC0415 - só existe no Windows

            windll = ctypes.windll  # type: ignore[attr-defined]
        windll.shell32.SetCurrentProcessExplicitAppUserModelID(APP_USER_MODEL_ID)
    except (AttributeError, OSError):
        return False
    return True


class UiNotBuiltError(FileNotFoundError):
    """A interface ainda não foi compilada (falta `npm run build` em ui/)."""


def web_dir() -> Path:
    """Pasta da interface compilada, no código-fonte ou dentro do executável (PyInstaller)."""
    bundle_root = getattr(sys, "_MEIPASS", None)
    if bundle_root is not None:
        return Path(bundle_root) / "dbcheckup" / "web"
    return Path(__file__).resolve().parent / "web"


def index_file(base: Path | None = None) -> Path:
    index = (base or web_dir()) / "index.html"
    if not index.is_file():
        raise UiNotBuiltError(
            f"Interface não encontrada em {index}. Rode `npm ci && npm run build` dentro de ui/."
        )
    return index


def _load_webview() -> ModuleType:
    import webview  # noqa: PLC0415 - importado só ao abrir a janela

    return webview


def open_window(
    config: WindowConfig | None = None,
    *,
    index: Path | None = None,
    webview_module: Any = None,
    js_api: Any = None,
    debug: bool = False,
) -> None:
    """Cria a janela e entra no laço de eventos do pywebview (bloqueia até a janela fechar)."""
    config = config or WindowConfig()
    page = index or index_file()
    wv = webview_module or _load_webview()
    set_taskbar_identity()
    if js_api is None:
        js_api = BridgeApi()
    wv.create_window(
        config.title,
        # Com --debug a interface liga o medidor de interações lentas (console).
        url=page.as_uri() + ("?debug=1" if debug else ""),
        width=config.width,
        height=config.height,
        min_size=config.min_size,
        background_color=config.background_color,
        js_api=js_api,
    )
    wv.start(debug=debug, http_server=False, private_mode=False)
