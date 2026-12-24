"""Alterar tabela pelo Diagrama ER.

A tela manda mudanças estruturadas, nunca SQL. `reader` lê a tabela, `plan` monta os comandos com
o risco de cada um, `check` confere os dados e as transações abertas e `execute` roda o plano.
"""

from __future__ import annotations

from dbcheckup.altertable.check import CHECK_TIMEOUT_MS, check_design
from dbcheckup.altertable.execute import LeftoverIndex, Outcome, RunStep, execute, leftover_index
from dbcheckup.altertable.model import (
    Changes,
    DesignCheck,
    DesignError,
    DesignPlan,
    Msg,
    Statement,
    TableInfo,
    msg,
    parse_changes,
)
from dbcheckup.altertable.plan import build_plan
from dbcheckup.altertable.reader import TableDesign, read_table, table_design

__all__ = [
    "CHECK_TIMEOUT_MS",
    "Changes",
    "DesignCheck",
    "DesignError",
    "DesignPlan",
    "LeftoverIndex",
    "Msg",
    "Outcome",
    "RunStep",
    "Statement",
    "TableDesign",
    "TableInfo",
    "build_plan",
    "check_design",
    "execute",
    "leftover_index",
    "msg",
    "parse_changes",
    "read_table",
    "table_design",
]
