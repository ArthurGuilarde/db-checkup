"""Roda localmente todas as verificações que a CI rodaria (o GitHub Actions do repo não roda).

Uso (na raiz do repositório):
    uv run python scripts/check.py           # Python + interface
    uv run python scripts/check.py --python  # só Python
    uv run python scripts/check.py --ui      # só interface
"""

from __future__ import annotations

import shutil
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent

PYTHON = [
    ["ruff", "check", "."],
    ["ruff", "format", "--check", "."],
    ["mypy"],
    ["pytest", "-q"],
]
UI = [["ci"], ["run", "lint"], ["run", "typecheck"], ["test"], ["run", "build"]]


def run(cmd: list[str], cwd: Path) -> bool:
    print(f"\n$ {' '.join(cmd)}", flush=True)
    return subprocess.run(cmd, cwd=cwd, check=False).returncode == 0


def main() -> int:
    args = set(sys.argv[1:])
    do_python = "--ui" not in args or "--python" in args
    do_ui = "--python" not in args or "--ui" in args
    failed: list[str] = []
    if do_python:
        for cmd in PYTHON:
            if not run([sys.executable, "-m", *cmd], ROOT):
                failed.append(" ".join(cmd))
    if do_ui:
        npm = shutil.which("npm")
        if npm is None:
            failed.append("npm não encontrado (instale o Node 22)")
        else:
            for cmd in UI:
                if not run([npm, *cmd], ROOT / "ui"):
                    failed.append("npm " + " ".join(cmd))
    print("\n" + ("Tudo verde." if not failed else "Falhou: " + "; ".join(failed)))
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
