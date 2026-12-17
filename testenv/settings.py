"""Endereços e credenciais do ambiente de teste (iguais ao compose.yaml).

Só servem para o ambiente de teste local. `DBCHECKUP_TESTENV_HOST` troca o host
(por exemplo, quando o Docker roda noutra máquina).
"""

from __future__ import annotations

import os
import socket
from dataclasses import dataclass

HOST_ENV = "DBCHECKUP_TESTENV_HOST"
# trocam a porta para rodar a suíte contra outra versão
POSTGRES_PORT_ENV = "DBCHECKUP_TESTENV_POSTGRES_PORT"
MYSQL_PORT_ENV = "DBCHECKUP_TESTENV_MYSQL_PORT"


@dataclass(frozen=True)
class SampleDatabase:
    engine: str
    host: str
    port: int
    user: str
    password: str
    database: str

    def is_up(self, timeout: float = 0.5) -> bool:
        """True quando a porta responde. Não garante que os dados já entraram."""
        try:
            with socket.create_connection((self.host, self.port), timeout=timeout):
                return True
        except OSError:
            return False


def _host() -> str:
    return os.environ.get(HOST_ENV, "127.0.0.1")


def postgres() -> SampleDatabase:
    return SampleDatabase(
        "postgresql",
        _host(),
        int(os.environ.get(POSTGRES_PORT_ENV, "55432")),
        "dbcheckup",
        "dbcheckup",
        "shop",
    )


def mysql() -> SampleDatabase:
    return SampleDatabase(
        "mysql",
        _host(),
        int(os.environ.get(MYSQL_PORT_ENV, "53306")),
        "dbcheckup",
        "dbcheckup",
        "shop",
    )


def mysql80() -> SampleDatabase:
    """MySQL 8.0 do perfil `extra` do compose (porta 53307)."""
    return SampleDatabase("mysql", _host(), 53307, "dbcheckup", "dbcheckup", "shop")
