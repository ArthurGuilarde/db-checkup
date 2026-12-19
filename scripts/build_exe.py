"""Gera o executável portátil: build da interface + PyInstaller + verificação.

Uso (na raiz do repositório):
    uv run --group build python scripts/build_exe.py

Saída: dist/DB-Checkup.exe (Windows) ou dist/DB-Checkup (Linux), com tamanho e tempo de
abertura medidos pelo modo --self-check.
"""

from __future__ import annotations

import json
import shutil
import subprocess
import sys
import time
import tomllib
from importlib.metadata import PackageNotFoundError, version
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
UI = ROOT / "ui"
DIST = ROOT / "dist"
NAME = "DB-Checkup.exe" if sys.platform == "win32" else "DB-Checkup"


def run(cmd: list[str], cwd: Path) -> None:
    print("$", " ".join(cmd), flush=True)
    subprocess.run(cmd, cwd=cwd, check=True)


def expected_version() -> str:
    """Versão declarada no pyproject.toml: a única fonte da versão do app."""
    with (ROOT / "pyproject.toml").open("rb") as fh:
        return str(tomllib.load(fh)["project"]["version"])


def installed_version() -> str | None:
    try:
        return version("dbcheckup")
    except PackageNotFoundError:
        return None


def ensure_version(expected: str) -> None:
    """O .exe leva a versão dos metadados instalados (copy_metadata), não do pyproject.

    Se o ambiente foi instalado antes da troca de versão, o .exe sairia com a versão velha.
    """
    found = installed_version()
    if found != expected:
        sys.exit(
            f"Versão instalada do dbcheckup ({found}) difere do pyproject.toml ({expected}): "
            "rode `uv sync --group build` e gere de novo."
        )


def build_ui() -> None:
    npm = shutil.which("npm") or sys.exit("npm não encontrado: instale o Node 22.")
    run([npm, "ci"], UI)
    run([npm, "run", "build"], UI)


def build_exe() -> Path:
    run(
        [
            sys.executable,
            "-m",
            "PyInstaller",
            "--noconfirm",
            "--clean",
            "--distpath",
            str(DIST),
            "--workpath",
            str(ROOT / "build"),
            str(ROOT / "packaging" / "dbcheckup.spec"),
        ],
        ROOT,
    )
    return DIST / NAME


def check(exe: Path) -> dict[str, object]:
    start = time.perf_counter()
    done = subprocess.run([str(exe), "--self-check"], capture_output=True, text=True, check=False)
    elapsed = time.perf_counter() - start
    if done.returncode != 0:
        print(done.stdout, done.stderr, file=sys.stderr)
        sys.exit(f"--self-check falhou (código {done.returncode})")
    lines = done.stdout.strip().splitlines()
    report: dict[str, object] = json.loads(lines[-1]) if lines else {}
    report["size_mb"] = round(exe.stat().st_size / 1_048_576, 1)
    report["self_check_seconds"] = round(elapsed, 2)
    return report


def main() -> None:
    expected = expected_version()
    ensure_version(expected)
    if "--skip-ui" not in sys.argv:
        build_ui()
    exe = build_exe()
    report = check(exe)
    if report.get("version") != expected:
        sys.exit(f"O executável gerado diz versão {report.get('version')}, esperado {expected}.")
    print(json.dumps(report, ensure_ascii=False, indent=2))
    (DIST / "build-report.json").write_text(json.dumps(report, indent=2), encoding="utf-8")


if __name__ == "__main__":
    main()
