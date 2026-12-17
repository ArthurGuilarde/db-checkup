"""Gera packaging/icon/dbcheckup.ico (16 a 256 px) a partir de packaging/icon/dbcheckup.svg.

Ferramenta de desenvolvimento, só roda quando o ícone muda (o .ico fica no git).
Precisa do Node com Playwright (Chromium) para desenhar o SVG; defina NODE_PATH se o
Playwright for global; o empacotamento do ICO é feito aqui, sem outras dependências.

    python scripts/make_icon.py
"""

from __future__ import annotations

import struct
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
ICON_DIR = ROOT / "packaging" / "icon"
SIZES = (16, 24, 32, 48, 64, 128, 256)
MAX_ICO_SIDE = 256  # no formato ICO a largura 0 significa 256


NODE_RENDER = """
const { chromium } = require('playwright');
(async () => {
  const [svgPath, outDir, ...sizes] = process.argv.slice(1);
  const svg = require('fs').readFileSync(svgPath, 'utf8');
  const browser = await chromium.launch();
  for (const size of sizes.map(Number)) {
    const page = await browser.newPage({ viewport: { width: size, height: size } });
    const css = `html,body{margin:0;background:transparent}` +
      `svg{width:${size}px;height:${size}px;display:block}`;
    await page.setContent(`<style>${css}</style>${svg}`);
    await page.screenshot({ path: `${outDir}/${size}.png`, omitBackground: true });
    await page.close();
  }
  await browser.close();
})();
"""


def render_all(svg_path: Path, sizes: tuple[int, ...]) -> dict[int, bytes]:
    with tempfile.TemporaryDirectory() as tmp:
        cmd = ["node", "-e", NODE_RENDER, str(svg_path), tmp, *map(str, sizes)]
        subprocess.run(cmd, check=True)
        return {size: (Path(tmp) / f"{size}.png").read_bytes() for size in sizes}


def pack_ico(images: dict[int, bytes]) -> bytes:
    """ICO com uma imagem PNG por tamanho (aceito pelo Windows desde o Vista)."""
    header = struct.pack("<HHH", 0, 1, len(images))
    offset = 6 + 16 * len(images)
    entries = b""
    data = b""
    for size, png in images.items():
        dim = 0 if size >= MAX_ICO_SIDE else size
        entries += struct.pack("<BBBBHHII", dim, dim, 0, 0, 1, 32, len(png), offset + len(data))
        data += png
    return header + entries + data


def main() -> int:
    ico = pack_ico(render_all(ICON_DIR / "dbcheckup.svg", SIZES))
    (ICON_DIR / "dbcheckup.ico").write_bytes(ico)
    print(f"dbcheckup.ico gerado: {len(ico)} bytes, tamanhos {SIZES}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
