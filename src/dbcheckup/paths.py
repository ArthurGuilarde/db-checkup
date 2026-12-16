"""Pasta de dados do usuário, onde ficam as preferências e o banco local.

- Windows: %APPDATA%\\DB-Checkup
- Linux:   $XDG_CONFIG_HOME/dbcheckup (padrão ~/.config/dbcheckup)
A variável DBCHECKUP_CONFIG_DIR troca a pasta (testes, uso portátil).
"""

from __future__ import annotations

import os
import sys
from pathlib import Path

CONFIG_DIR_ENV = "DBCHECKUP_CONFIG_DIR"


def config_dir() -> Path:
    override = os.environ.get(CONFIG_DIR_ENV)
    if override:
        return Path(override)
    if sys.platform == "win32":
        base = os.environ.get("APPDATA") or str(Path.home() / "AppData" / "Roaming")
        return Path(base) / "DB-Checkup"
    base = os.environ.get("XDG_CONFIG_HOME") or str(Path.home() / ".config")
    return Path(base) / "dbcheckup"
