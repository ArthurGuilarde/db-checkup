"""Texto normalizado das consultas: comparar o que roda com o que o servidor guardou.

Nada daqui guarda valores: os números e textos entre aspas viram `?`. A comparação é
**aproximada**: o mesmo texto passa pelos dois lados (o texto de uma sessão e o texto normalizado do
servidor) e só então é comparado.
"""

from __future__ import annotations

import re

_COMMENT = re.compile(r"/\*.*?\*/|--[^\n]*", re.DOTALL)
_STRING = re.compile(r"'(?:[^'\\]|\\.|'')*'")
_PARAM = re.compile(r"\$\d+")
_NUMBER = re.compile(r"(?<![\w.])-?\d+(?:\.\d+)?(?:[eE][+-]?\d+)?(?!\w)")
_SPACES = re.compile(r"\s+")
_DOT = re.compile(r"\s*\.\s*")
_AROUND = re.compile(r"\s*([(),.;=<>])\s*")
_LIST = re.compile(r"\(\?(?:,\?)+\)")
_GROUPS = re.compile(r"(\(\.\.\.\))(?:,\(\.\.\.\))+")
_WRITE = re.compile(
    r"^\s*(?:insert\s+(?:ignore\s+)?into|replace\s+into|update(?:\s+only)?|delete\s+from"
    r"|merge\s+into)\s+([`\"\w.$]+)",
    re.IGNORECASE,
)
#: abaixo disto um texto cortado não distingue uma consulta de outra
MIN_PREFIX = 30
#: quanto do fim de um texto cortado se descarta (pode ter parado no meio de uma palavra)
TAIL_DROP = 20


def strip_values(sql: str) -> str:
    """O texto com números e textos entre aspas trocados por `?` (formato e caixa preservados)."""
    text = _STRING.sub("?", sql)
    text = _PARAM.sub("?", text)
    return _NUMBER.sub("?", text)


def normalize(sql: str) -> str:
    """Forma comparável: sem comentários, valores, aspas de nome, caixa e espaços."""
    text = _COMMENT.sub(" ", sql)
    text = strip_values(text).replace("`", "").replace('"', "")
    text = _SPACES.sub(" ", text).strip().lower()
    text = _AROUND.sub(r"\1", text)
    text = _LIST.sub("(...)", text)
    text = _GROUPS.sub(r"\1", text)
    return text.rstrip(";")


def same_statement(a: str, b: str, *, a_truncated: bool = False, b_truncated: bool = False) -> bool:
    """Os dois textos normalizados são a mesma consulta (um deles pode vir cortado)."""
    if a == b:
        return True
    for short, long, cut in ((a, b, a_truncated), (b, a, b_truncated)):
        if cut and len(short) >= MIN_PREFIX + TAIL_DROP and long.startswith(short[:-TAIL_DROP]):
            return True
    return False


def write_target(sql: str) -> tuple[str, str] | None:
    """A tabela que a consulta grava, (schema, tabela) em minúsculas; None se só lê."""
    # o MySQL escreve `banco` . `tabela` com espaços ao redor do ponto
    found = _WRITE.match(_DOT.sub(".", _COMMENT.sub(" ", sql)))
    if found is None:
        return None
    parts = [p for p in found.group(1).replace("`", "").replace('"', "").split(".") if p]
    if not parts:
        return None
    return (parts[-2] if len(parts) > 1 else "").lower(), parts[-1].lower()


def same_target(a: tuple[str, str] | None, b: tuple[str, str] | None) -> bool:
    if a is None or b is None or a[1] != b[1]:
        return False
    return not a[0] or not b[0] or a[0] == b[0]
