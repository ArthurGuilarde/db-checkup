"""ícone do app no executável, na janela e na barra de tarefas."""

import struct
from pathlib import Path
from types import SimpleNamespace
from typing import Any

from dbcheckup.window import APP_USER_MODEL_ID, set_taskbar_identity

ROOT = Path(__file__).resolve().parent.parent
ICON = ROOT / "packaging" / "icon" / "dbcheckup.ico"


def _ico_sizes(data: bytes) -> list[int]:
    reserved, kind, count = struct.unpack("<HHH", data[:6])
    assert (reserved, kind) == (0, 1)
    sizes = []
    for i in range(count):
        width = data[6 + 16 * i]
        sizes.append(256 if width == 0 else width)
    return sizes


def test_ico_tem_16_a_256_px_com_png_dentro() -> None:
    """O .ico cobre 16 a 256 px."""
    data = ICON.read_bytes()
    sizes = _ico_sizes(data)
    assert min(sizes) == 16
    assert max(sizes) == 256
    assert {16, 32, 48, 256} <= set(sizes)
    # cada imagem é um PNG (assinatura 89 50 4E 47)
    offset = struct.unpack("<I", data[6 + 12 : 6 + 16])[0]
    assert data[offset : offset + 4] == b"\x89PNG"


def test_spec_do_pyinstaller_poe_o_ico_no_executavel() -> None:
    """O empacotamento aponta o .ico (no Windows o exe é conferido no roteiro E2E)."""
    spec = (ROOT / "packaging" / "dbcheckup.spec").read_text(encoding="utf-8")
    assert "icon=str(ICON)" in spec
    assert 'ICON = ROOT / "packaging" / "icon" / "dbcheckup.ico"' in spec
    assert ICON.is_file()


def test_favicon_da_interface_e_o_mesmo_desenho() -> None:
    """Favicon na interface (SVG embutido, sem arquivo externo)."""
    html = (ROOT / "ui" / "index.html").read_text(encoding="utf-8")
    assert 'rel="icon"' in html
    assert "data:image/svg+xml;base64," in html


def test_identidade_na_barra_de_tarefas_so_no_windows() -> None:
    """No Windows o app tem identificador próprio; fora dele nada muda."""
    assert set_taskbar_identity(platform="linux") is False
    chamadas: list[str] = []

    def define(app_id: str) -> int:
        chamadas.append(app_id)
        return 0

    windll: Any = SimpleNamespace(
        shell32=SimpleNamespace(SetCurrentProcessExplicitAppUserModelID=define)
    )
    assert set_taskbar_identity(platform="win32", windll=windll) is True
    assert chamadas == [APP_USER_MODEL_ID]


def test_identidade_na_barra_de_tarefas_falha_sem_derrubar_o_app() -> None:
    def quebra(_: str) -> int:
        raise OSError("sem shell32")

    windll: Any = SimpleNamespace(
        shell32=SimpleNamespace(SetCurrentProcessExplicitAppUserModelID=quebra)
    )
    assert set_taskbar_identity(platform="win32", windll=windll) is False
