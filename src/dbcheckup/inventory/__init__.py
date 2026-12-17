"""Inventário de tabelas e índices: o que existe, quanto pesa e quanto é usado.

O inventário só descreve o banco (nomes, tamanhos, contadores de uso) para a tela listar e
ordenar. O julgamento (o que é problema e o que fazer) continua nas regras do pacote (ADR-007);
a tela liga cada achado à linha da tabela ou do índice pelo nome.

    from dbcheckup.inventory import read_inventory
    inventory = read_inventory(session)   # sessão somente leitura
    inventory["tables"][0]["total_bytes"]
"""

from __future__ import annotations

from dbcheckup.inventory.mysql_usage import UsageSnapshots, apply_mysql_usage
from dbcheckup.inventory.reader import (
    MAX_INDEXES,
    MAX_TABLES,
    IndexInfo,
    Inventory,
    TableInfo,
    apply_usage,
    read_inventory,
)
from dbcheckup.inventory.usage import UsageStatus, classify_usage

__all__ = [
    "MAX_INDEXES",
    "MAX_TABLES",
    "IndexInfo",
    "Inventory",
    "TableInfo",
    "UsageSnapshots",
    "UsageStatus",
    "apply_mysql_usage",
    "apply_usage",
    "classify_usage",
    "read_inventory",
]
