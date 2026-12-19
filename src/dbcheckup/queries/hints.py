"""Dicas da aba Consultas: o que quer dizer um tipo conhecido de consulta.

As dicas vêm do pacote de regras (`query_hints`, ADR-007): cada uma tem uma expressão que casa com o
texto normalizado da consulta e um texto curto em português e inglês. A primeira que casa vale. Sem
pacote ou sem dicas, a consulta fica sem dica, nunca com uma inventada.
"""

from __future__ import annotations

import re
from functools import cache
from typing import Any, TypedDict

from dbcheckup.rules.catalog import get_catalog

_LEADING_COMMENTS = re.compile(r"^(\s*(/\*.*?\*/|--[^\n]*(\n|$)))+", re.DOTALL)


class QueryHint(TypedDict):
    id: str
    title: dict[str, str]
    meaning: dict[str, str]


@cache
def _compiled(pattern: str) -> re.Pattern[str]:
    return re.compile(pattern, re.IGNORECASE | re.DOTALL)


def _strip(sql: str) -> str:
    """Tira os comentários do começo e os espaços: `/* ping */ SELECT 1` casa como `SELECT 1`."""
    return _LEADING_COMMENTS.sub("", sql).strip()


def hint_for(engine: str, sql: str, hints: list[dict[str, Any]] | None = None) -> QueryHint | None:
    """A dica do pacote ativo para esta consulta, ou None. `hints` troca a lista (testes)."""
    if hints is None:
        package = get_catalog().active
        hints = package.query_hints if package else []
    text = _strip(sql)
    for hint in hints:
        if "engines" in hint and engine not in hint["engines"]:
            continue
        if _compiled(hint["match"]).search(text):
            return {"id": hint["id"], "title": hint["title"], "meaning": hint["meaning"]}
    return None
