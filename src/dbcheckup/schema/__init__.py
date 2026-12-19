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
    Edge,
    Relation,
    SchemaIndex,
    SchemaNames,
    SchemaNode,
    SchemaTable,
    SchemaView,
    read_neighbors,
    read_schema,
    read_schema_names,
)
from dbcheckup.schema.selection import TableSelection

__all__ = [
    "MAX_SCHEMA_TABLES",
    "Column",
    "Edge",
    "ErPositions",
    "Positions",
    "Relation",
    "SchemaIndex",
    "SchemaNames",
    "SchemaNode",
    "SchemaTable",
    "SchemaView",
    "TableSelection",
    "read_neighbors",
    "read_schema",
    "read_schema_names",
]
