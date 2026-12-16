"""Esquema do banco para o diagrama ER: tabelas, colunas, chaves e DDL.

O esquema só descreve o banco; não julga. Cada chave estrangeira traz a cardinalidade para o pé de
galinha: lado pai sempre "um" (obrigatório ou opcional) e lado filho "muitos" ou "um".

    from dbcheckup.schema import read_schema
    schema = read_schema(session)   # sessão somente leitura
    schema["relations"][0]["child_many"]
"""

from __future__ import annotations

from dbcheckup.schema.positions import ErPositions, Positions
from dbcheckup.schema.reader import (
    MAX_SCHEMA_TABLES,
    Column,
    Relation,
    SchemaIndex,
    SchemaTable,
    SchemaView,
    read_schema,
)

__all__ = [
    "MAX_SCHEMA_TABLES",
    "Column",
    "ErPositions",
    "Positions",
    "Relation",
    "SchemaIndex",
    "SchemaTable",
    "SchemaView",
    "read_schema",
]
