"""A definição de uma coluna do MySQL, como o `SHOW CREATE TABLE` mostra.

`MODIFY` apaga o que não for repetido (NOT NULL, DEFAULT, COMMENT, charset, AUTO_INCREMENT, ON
UPDATE, SRID, INVISIBLE). Em vez de remontar isso do `information_schema`, o app separa a linha
que o próprio servidor escreveu e repete cada pedaço como veio.
"""

from __future__ import annotations

from dataclasses import dataclass, field


@dataclass
class ColumnDefinition:
    type: str
    charset: str | None = None
    collation: str | None = None
    not_null: bool = False
    #: o texto depois de DEFAULT, como o servidor escreveu (None sem a cláusula)
    default: str | None = None
    auto_increment: bool = False
    on_update: str | None = None
    #: a cláusula `COMMENT '...'` inteira
    comment: str | None = None
    generated: bool = False
    #: o que sobra (SRID, INVISIBLE, COLUMN_FORMAT...), repetido como veio
    extra: list[str] = field(default_factory=list)


def _closing(text: str, start: int) -> int:
    """Fim (exclusivo) do texto entre aspas ou parênteses que começa em `start`."""
    opener = text[start]
    index = start + 1
    if opener == "(":
        depth = 1
        while index < len(text) and depth:
            char = text[index]
            if char in "'\"`":
                index = _closing(text, index)
                continue
            depth += {"(": 1, ")": -1}.get(char, 0)
            index += 1
        return index
    while index < len(text):
        if text[index] == "\\" and opener != "`":
            index += 2
        elif text[index] == opener:
            if text[index + 1 : index + 2] != opener:
                return index + 1
            index += 2
        else:
            index += 1
    return index


def split_words(text: str) -> list[str]:
    """Pedaços separados por espaço, sem quebrar textos, parênteses e comentários `/*! */`."""
    words: list[str] = []
    index = 0
    current = ""
    while index < len(text):
        char = text[index]
        if char in "'\"`(":
            end = _closing(text, index)
            current += text[index:end]
            index = end
        elif text.startswith("/*", index):
            found = text.find("*/", index + 2)
            end = len(text) if found < 0 else found + 2
            current += text[index:end]
            index = end
        elif char.isspace():
            if current:
                words.append(current)
            current = ""
            index += 1
        else:
            current += char
            index += 1
    if current:
        words.append(current)
    return words


def parse_definition(text: str) -> ColumnDefinition:
    """Separa o que vem depois do nome da coluna."""
    words = split_words(text.strip().removesuffix(","))
    upper = [w.upper() for w in words]
    kind = [words[0]]
    index = 1
    while index < len(words) and upper[index] in ("UNSIGNED", "ZEROFILL"):
        kind.append(words[index])
        index += 1
    out = ColumnDefinition(" ".join(kind))
    while index < len(words):
        word = upper[index]
        following = upper[index + 1] if index + 1 < len(words) else ""
        step = 2
        if word == "CHARACTER" and following == "SET":
            out.charset, step = words[index + 2], 3
        elif word == "COLLATE":
            out.collation = words[index + 1]
        elif word == "NOT" and following == "NULL":
            out.not_null = True
        elif word == "DEFAULT":
            out.default = words[index + 1]
        elif word == "ON" and following == "UPDATE":
            out.on_update, step = words[index + 2], 3
        elif word == "COMMENT":
            out.comment = f"COMMENT {words[index + 1]}"
        elif word == "NULL":
            step = 1
        elif word == "AUTO_INCREMENT":
            out.auto_increment, step = True, 1
        else:
            out.generated = out.generated or word in ("GENERATED", "AS")
            out.extra.append(words[index])
            step = 1
        index += step
    return out


def column_definitions(ddl: str) -> dict[str, ColumnDefinition]:
    """As colunas do `SHOW CREATE TABLE`, por nome (uma linha por coluna)."""
    out: dict[str, ColumnDefinition] = {}
    for line in ddl.split("\n")[1:]:
        text = line.strip()
        if not text or text[0] not in '`"':
            continue
        end = _closing(text, 0)
        quote = text[0]
        name = text[1 : end - 1].replace(quote * 2, quote)
        out[name] = parse_definition(text[end:])
    return out
