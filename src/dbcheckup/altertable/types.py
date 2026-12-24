"""Tipos e padrões digitados pelo usuário: tokenizador estrito e o que cada conversão perde.

O texto digitado entra no SQL, então só passa o que não consegue abrir outro comando nem outra
ação do `ALTER TABLE`: sem ponto e vírgula, comentário, barra invertida, parênteses sem par ou
vírgula fora de parênteses. No tipo, além disso, só entram as palavras que fazem parte de um nome
de tipo; no padrão, nenhuma palavra que comece outra cláusula da coluna.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

from dbcheckup.editor.edit import Engine

MAX_TYPE_CHARS = 400
MAX_DEFAULT_CHARS = 2000


class UnsafeTextError(ValueError):
    """Texto que o app não aceita pôr no SQL."""


@dataclass(frozen=True)
class Token:
    kind: str  # word, number, string, quoted, punct
    text: str
    start: int
    end: int
    depth: int = 0


_TOKEN = re.compile(
    r"(?P<space>\s+)"
    r"|(?P<string>(?:[bBxXnNeE]|_[a-z0-9]+)?'(?:[^']|'')*')"
    r'|(?P<quoted>"(?:[^"]|"")*"|`(?:[^`]|``)*`)'
    r"|(?P<number>0x[0-9a-fA-F]+|(?:\d+(?:\.\d*)?|\.\d+)(?:[eE][+-]?\d+)?)"
    r"|(?P<word>[^\W\d]\w*)"
    r"|(?P<punct>::|<>|!=|<=|>=|\|\||[-+*/%<>=!|&^~.,:()\[\]])"
)
_PAIRS = {")": "(", "]": "["}


def tokenize(text: str) -> list[Token]:
    """Tokens do texto, com a profundidade de parênteses; `UnsafeTextError` no que não pode."""
    if "\\" in text or "\x00" in text:
        raise UnsafeTextError("barra invertida ou caractere nulo")
    tokens: list[Token] = []
    stack: list[str] = []
    position = 0
    while position < len(text):
        match = _TOKEN.match(text, position)
        if match is None:
            raise UnsafeTextError(f"caractere não aceito: {text[position]!r}")
        kind, value = str(match.lastgroup), match.group()
        position = match.end()
        if kind == "space":
            continue
        if kind == "punct":
            previous = tokens[-1] if tokens else None
            glued = previous is not None and previous.end == match.start()
            if glued and previous is not None and previous.text + value[0] in ("--", "/*"):
                raise UnsafeTextError("comentário")
            if value in _PAIRS and (not stack or stack.pop() != _PAIRS[value]):
                raise UnsafeTextError("parênteses sem par")
        depth = len(stack)
        if value in ("(", "["):
            stack.append(value)
        tokens.append(Token(kind, value, match.start(), match.end(), depth))
    if stack:
        raise UnsafeTextError("parênteses sem par")
    return tokens


# --- tipos ----------------------------------------------------------------------------------------


@dataclass(frozen=True)
class SqlType:
    """Um tipo já normalizado (apelidos resolvidos) para comparar e classificar."""

    base: str
    args: tuple[str, ...] = ()
    unsigned: bool = False
    zerofill: bool = False
    array: int = 0

    @property
    def length(self) -> int | None:
        return int(self.args[0]) if self.args and self.args[0].isdigit() else None


_FOLLOW_WORDS = frozenset(
    [
        "precision",
        "varying",
        "unsigned",
        "signed",
        "zerofill",
        "without",
        "with",
        "time",
        "zone",
        "year",
        "month",
        "day",
        "hour",
        "minute",
        "second",
        "to",
        "varchar",
        "char",
        "character",
        "varbinary",
    ]
)
_BAD_FIRST = frozenset(("serial", "bigserial", "smallserial", "not", "null", "default"))

MYSQL_TYPES = frozenset(
    [
        "tinyint",
        "smallint",
        "mediumint",
        "int",
        "integer",
        "bigint",
        "decimal",
        "numeric",
        "dec",
        "fixed",
        "float",
        "double",
        "real",
        "bit",
        "bool",
        "boolean",
        "char",
        "varchar",
        "binary",
        "varbinary",
        "tinytext",
        "text",
        "mediumtext",
        "longtext",
        "tinyblob",
        "blob",
        "mediumblob",
        "longblob",
        "enum",
        "set",
        "date",
        "datetime",
        "timestamp",
        "time",
        "year",
        "json",
        "geometry",
        "point",
        "linestring",
        "polygon",
        "multipoint",
        "multilinestring",
        "multipolygon",
        "geometrycollection",
        "national",
        "long",
        "character",
    ]
)

_MYSQL_ALIASES = {
    "integer": "int",
    "bool": "tinyint",
    "boolean": "tinyint",
    "numeric": "decimal",
    "dec": "decimal",
    "fixed": "decimal",
    "real": "double",
    "double precision": "double",
    "character": "char",
    "character varying": "varchar",
    "char varying": "varchar",
    "national varchar": "varchar",
    "national char": "char",
    "national character": "char",
    "long": "mediumtext",
    "long varchar": "mediumtext",
    "long varbinary": "mediumblob",
}
_PG_ALIASES = {
    "int": "integer",
    "int4": "integer",
    "int8": "bigint",
    "int2": "smallint",
    "varchar": "character varying",
    "char varying": "character varying",
    "char": "character",
    "bpchar": "character",
    "decimal": "numeric",
    "float8": "double precision",
    "float4": "real",
    "bool": "boolean",
    "timestamp": "timestamp without time zone",
    "timestamptz": "timestamp with time zone",
    "time": "time without time zone",
    "timetz": "time with time zone",
    "varbit": "bit varying",
}


def _group(tokens: list[Token], first: str) -> tuple[str, ...]:
    """Os itens de `(...)` de um tipo: números e nomes; texto só em enum e set."""
    items: list[list[Token]] = [[]]
    for token in tokens:
        if token.text == ",":
            items.append([])
        else:
            items[-1].append(token)
    values = []
    for part in items:
        item, sign = part, ""
        if len(item) > 1 and item[0].text == "-":
            sign, item = "-", item[1:]
        if len(item) != 1 or item[0].kind not in ("number", "word", "string"):
            raise UnsafeTextError("conteúdo inválido entre parênteses")
        if (item[0].kind == "string") != (first in ("enum", "set")):
            raise UnsafeTextError("texto só em enum e set")
        if item[0].kind == "string" and not item[0].text.startswith("'"):
            raise UnsafeTextError("texto com prefixo")
        values.append(sign + item[0].text)
    return tuple(values)


def parse_type(engine: Engine, text: str) -> SqlType:  # noqa: PLR0912 - um passo por parte
    """O tipo digitado (ou lido do catálogo), normalizado; `UnsafeTextError` se não for um tipo."""
    if not text or len(text) > MAX_TYPE_CHARS:
        raise UnsafeTextError("tipo vazio ou grande demais")
    tokens = tokenize(text)
    if not tokens or tokens[0].kind not in ("word", "quoted"):
        raise UnsafeTextError("o tipo começa por um nome")
    if tokens[0].kind == "quoted" and (engine == "mysql" or not tokens[0].text.startswith('"')):
        raise UnsafeTextError("nome entre aspas")
    words = [tokens[0].text if tokens[0].kind == "quoted" else tokens[0].text.lower()]
    args: tuple[str, ...] = ()
    array = 0
    index = 1
    if engine == "postgresql" and [t.text for t in tokens[1:2]] == ["."] and tokens[2:]:
        if tokens[2].kind not in ("word", "quoted"):
            raise UnsafeTextError("nome de tipo inválido")
        words = [f"{words[0]}.{tokens[2].text}"]
        index = 3
    seen_group = False
    while index < len(tokens):
        token = tokens[index]
        if token.text == "(" and not seen_group and not array:
            end = next(i for i in range(index + 1, len(tokens)) if tokens[i].depth == token.depth)
            inner = tokens[index + 1 : end]
            if any(t.text in "([" for t in inner):
                raise UnsafeTextError("parênteses dentro de parênteses")
            args = _group(inner, words[0])
            seen_group = True
            index = end + 1
        elif engine == "postgresql" and token.text == "[":
            close = index + 1
            if tokens[close].kind == "number":
                close += 1
            if tokens[close].text != "]":
                raise UnsafeTextError("array inválido")
            array += 1
            index = close + 1
        elif token.kind == "word" and token.text.lower() in _FOLLOW_WORDS and not array:
            words.append(token.text.lower())
            index += 1
        else:
            raise UnsafeTextError(f"não faz parte de um tipo: {token.text}")
    return _normalize(engine, words, args, array)


def _normalize(engine: Engine, words: list[str], args: tuple[str, ...], array: int) -> SqlType:
    if words[0] in _BAD_FIRST:
        raise UnsafeTextError("tipo não aceito")
    flags = {w for w in words[1:] if w in ("unsigned", "signed", "zerofill")}
    name = " ".join(w for w in words if w not in ("unsigned", "signed", "zerofill"))
    if engine == "mysql":
        return _normalize_mysql(name, words[0], args, flags)
    base = _PG_ALIASES.get(name, name)
    if base == "float":
        low = bool(args) and args[0].isdigit() and int(args[0]) <= 24  # noqa: PLR2004
        base, args = ("real" if low else "double precision"), ()
    if base in ("character", "bit") and not args:
        args = ("1",)
    if base == "numeric" and len(args) == 1:
        args = (args[0], "0")
    return SqlType(base, args, array=array)


def _normalize_mysql(name: str, first: str, args: tuple[str, ...], flags: set[str]) -> SqlType:
    if first not in MYSQL_TYPES:
        raise UnsafeTextError("tipo desconhecido no MySQL")
    base = _MYSQL_ALIASES.get(name, name)
    if " " in base:
        raise UnsafeTextError("tipo desconhecido no MySQL")
    if base in ("varchar", "varbinary", "enum", "set") and not args:
        raise UnsafeTextError("o tipo precisa de tamanho ou valores")
    if first in ("bool", "boolean"):
        args = ("1",)
    if base in ("tinyint", "smallint", "mediumint", "int", "bigint", "year"):
        # a largura de exibição não muda o tipo (só tinyint(1) é lembrado como booleano)
        args = ()
    if base == "decimal":
        args = (args[0] if args else "10", args[1] if len(args) > 1 else "0")
    if base in ("char", "binary", "bit") and not args:
        args = ("1",)
    if base in ("datetime", "timestamp", "time") and args == ("0",):
        args = ()
    if base == "float" and len(args) == 1:
        base = "double" if args[0].isdigit() and int(args[0]) > 24 else "float"  # noqa: PLR2004
        args = ()
    return SqlType(base, args, "unsigned" in flags or "zerofill" in flags, "zerofill" in flags)


def type_sql(text: str) -> str:
    """O tipo como vai ao SQL: o que a pessoa digitou, sem espaços sobrando."""
    pieces: list[str] = []
    last = 0
    for token in tokenize(text):
        if pieces and token.start > last:
            pieces.append(" ")
        pieces.append(token.text)
        last = token.end
    return "".join(pieces)


# --- padrões --------------------------------------------------------------------------------------

_BAD_PG = frozenset(
    [
        "not",
        "collate",
        "using",
        "constraint",
        "references",
        "check",
        "primary",
        "unique",
        "generated",
        "default",
        "add",
        "drop",
        "alter",
        "rename",
        "comment",
    ]
)
_BAD_MYSQL = _BAD_PG | frozenset(
    [
        "auto_increment",
        "key",
        "on",
        "after",
        "first",
        "column_format",
        "storage",
        "srid",
        "visible",
        "invisible",
        "engine",
        "algorithm",
        "lock",
        "modify",
        "change",
        "character",
        "charset",
        "serial",
    ]
)


def parse_default(engine: Engine, text: str) -> str:
    """A expressão do padrão sem espaços nas pontas; recusa o que puder virar outra coisa."""
    value = text.strip()
    if not value or len(value) > MAX_DEFAULT_CHARS:
        raise UnsafeTextError("padrão vazio ou grande demais")
    tokens = tokenize(value)
    bad = _BAD_MYSQL if engine == "mysql" else _BAD_PG
    for token in tokens:
        if engine == "mysql" and token.text in ("[", "]", "::"):
            raise UnsafeTextError("sintaxe de outro banco")
        if token.depth:
            continue
        word = token.text.lower()
        if token.text == ",":
            raise UnsafeTextError("vírgula fora de parênteses")
        if token.kind == "word" and (word in bad or (word == "null" and len(tokens) > 1)):
            raise UnsafeTextError(f"palavra não aceita no padrão: {word}")
    return value


_NUMBER = re.compile(r"^[-+]?\s*(?:0x[0-9a-fA-F]+|(?:\d+(?:\.\d*)?|\.\d+)(?:[eE][+-]?\d+)?)$")
_STRING = re.compile(r"^(?:[bBxXnN]|_[a-z0-9]+)?'(?:[^']|'')*'$|^\"(?:[^\"]|\"\")*\"$")
_NOW = re.compile(
    r"^(?:(?:current_timestamp|localtimestamp|localtime)(?:\s*\(\s*\d?\s*\))?|now\s*\(\s*\d?\s*\))$",
    re.IGNORECASE,
)


def is_current_timestamp(value: str) -> bool:
    return bool(_NOW.match(value))


def is_literal(value: str) -> bool:
    return bool(
        _NUMBER.match(value) or _STRING.match(value) or value.lower() in ("null", "true", "false")
    )


def is_parenthesized(value: str) -> bool:
    """`(expr)` inteiro entre um único par de parênteses."""
    tokens = tokenize(value)
    return (
        len(tokens) > 1
        and tokens[0].text == "("
        and tokens[-1].text == ")"
        and all(t.depth > 0 for t in tokens[1:-1])
    )


def literal_fits(kind: SqlType, value: str) -> bool:
    """False só quando um literal claramente não serve ao tipo (o resto o banco decide)."""
    if value.lower() == "null" or not is_literal(value):
        return True
    text = value[1:-1].replace("''", "'") if value.startswith("'") else value
    family = family_of(kind)
    if family in ("int", "decimal", "float") and value.startswith("'"):
        return bool(_NUMBER.match(text.strip()))
    if family == "string" and value.startswith("'") and kind.length is not None:
        return len(text) <= kind.length
    return True


# --- famílias e perda na conversão ----------------------------------------------------------------

_INT_BITS = {"tinyint": 8, "smallint": 16, "mediumint": 24, "int": 32, "integer": 32, "bigint": 64}
_TEXT_BYTES = {"tinytext": 255, "text": 65535, "mediumtext": 16777215, "longtext": 4294967295}
_BLOB_BYTES = {
    "tinyblob": 255,
    "blob": 65535,
    "mediumblob": 16777215,
    "longblob": 4294967295,
}
STRING_BASES = frozenset(
    ["char", "varchar", "character", "character varying", "enum", "set", *_TEXT_BYTES]
)
_DATETIME = frozenset(
    ["datetime", "timestamp", "timestamp without time zone", "timestamp with time zone"]
)
_TIME = frozenset(["time", "time without time zone", "time with time zone"])


def family_of(kind: SqlType) -> str:
    base = kind.base
    if kind.array:
        return "array"
    for family, names in (
        ("int", _INT_BITS),
        ("decimal", ("decimal", "numeric")),
        ("float", ("float", "double", "real", "double precision")),
        ("string", STRING_BASES),
        ("binary", ("binary", "varbinary", "bytea", *_BLOB_BYTES)),
        ("datetime", _DATETIME),
        ("time", _TIME),
        ("bool", ("boolean",)),
    ):
        if base in names:
            return family
    return base


def int_range(kind: SqlType) -> tuple[int, int]:
    bits = _INT_BITS[kind.base]
    if kind.unsigned:
        return 0, 2**bits - 1
    return -(2 ** (bits - 1)), 2 ** (bits - 1) - 1


def decimal_shape(kind: SqlType) -> tuple[int, int] | None:
    """(precisão, escala); None para o numeric sem limite do PostgreSQL."""
    if len(kind.args) < 2:  # noqa: PLR2004
        return None
    return int(kind.args[0]), int(kind.args[1])


def fsp(engine: Engine, kind: SqlType) -> int:
    """Casas de fração de segundo (MySQL: 0 sem dizer; PostgreSQL: 6)."""
    if kind.length is not None:
        return kind.length
    return 0 if engine == "mysql" else 6


def string_limit(kind: SqlType) -> tuple[int | None, bool]:
    """(tamanho máximo, se é contado em bytes); None = sem limite."""
    if kind.base in _TEXT_BYTES:
        # `text` do PostgreSQL chega aqui sem limite
        return _TEXT_BYTES[kind.base], True
    if kind.base in ("enum", "set"):
        values = [len(a[1:-1].replace("''", "'")) for a in kind.args]
        return (sum(values) + len(values) if kind.base == "set" else max(values)), False
    return kind.length, False


def _plain_digits(kind: SqlType) -> int | None:
    """Quantos caracteres o valor pode ocupar escrito como texto; None se não dá para saber."""
    family = family_of(kind)
    if family == "int":
        return max(len(str(v)) for v in int_range(kind))
    if family == "decimal" and (shape := decimal_shape(kind)):
        return shape[0] + 2
    if family == "date":
        return 10
    return None


def _pg_string(kind: SqlType) -> tuple[int | None, bool]:
    return (None, False) if kind.base == "text" else string_limit(kind)


def conversion_risk(engine: Engine, old: SqlType, new: SqlType, char_bytes: int = 4) -> set[str]:
    """O que a troca de tipo pode custar: `lossy_round`, `lossy_cut` (mudam o dado sem erro) e
    `may_not_fit` (o banco recusa se algum valor não couber). Vazio: nenhum valor é afetado."""
    if old == new:
        return set()
    risks = _family_risk(engine, old, new, char_bytes)
    signed_to_unsigned = new.unsigned and not old.unsigned
    if signed_to_unsigned and family_of(new) in ("decimal", "float"):
        risks.add("may_not_fit")
    return risks


def _family_risk(  # noqa: PLR0911, PLR0912 - uma regra por família de destino
    engine: Engine, old: SqlType, new: SqlType, char_bytes: int
) -> set[str]:
    source, target = family_of(old), family_of(new)
    text = source == "string"
    if target == "string":
        limit, in_bytes = _pg_string(new) if engine == "postgresql" else string_limit(new)
        if new.base in ("enum", "set"):
            kept = old.base == new.base and new.args[: len(old.args)] == old.args
            return set() if kept else {"may_not_fit"}
        if limit is None:
            return set()
        if text:
            was, was_bytes = _pg_string(old) if engine == "postgresql" else string_limit(old)
            if was is not None and in_bytes and not was_bytes:
                was *= char_bytes
        else:
            was = _plain_digits(old)
        return set() if was is not None and was <= limit else {"may_not_fit"}
    if target == "int":
        if source == "int":
            low, high = int_range(old)
            new_low, new_high = int_range(new)
            return set() if new_low <= low and high <= new_high else {"may_not_fit"}
        if source == "bool":
            return set()
        if source in ("decimal", "float"):
            return {"lossy_round", "may_not_fit"}
        if text and engine == "mysql":
            return {"lossy_round", "may_not_fit"}
        return {"may_not_fit"}
    if target == "decimal":
        shape = decimal_shape(new)
        if shape is None:
            return set() if source in ("int", "decimal") else {"may_not_fit"}
        whole = shape[0] - shape[1]
        if source == "int":
            return set() if len(str(int_range(old)[1])) <= whole else {"may_not_fit"}
        if source == "decimal" and (was_shape := decimal_shape(old)):
            risks = {"lossy_round"} if was_shape[1] > shape[1] else set()
            return risks | ({"may_not_fit"} if was_shape[0] - was_shape[1] > whole else set())
        return {"lossy_round", "may_not_fit"}
    if target == "float":
        single = new.base in ("float", "real")
        if source == "int":
            return {"lossy_round"} if _INT_BITS[old.base] > (24 if single else 53) else set()
        if source == "float":
            return {"lossy_round"} if single and old.base not in ("float", "real") else set()
        if source == "decimal":
            return {"lossy_round"}
        return {"lossy_round", "may_not_fit"} if text else {"may_not_fit"}
    if target in ("date", "datetime", "time"):
        return _time_risk(engine, old, new, source, target)
    if target == "bool":
        return {"lossy_cut"} if source == "int" else {"may_not_fit"}
    if target == "bit" and source != "bit":
        return {"lossy_cut", "may_not_fit"} if engine == "postgresql" else {"may_not_fit"}
    if target == "binary" and source == "binary":
        was = _BLOB_BYTES.get(old.base, old.length)
        limit = None if new.base == "bytea" else _BLOB_BYTES.get(new.base, new.length)
        return set() if limit is None or (was or limit + 1) <= limit else {"may_not_fit"}
    return {"may_not_fit"}


def _time_risk(engine: Engine, old: SqlType, new: SqlType, source: str, target: str) -> set[str]:
    if target == "date":
        if source == "datetime":
            return {"lossy_cut"}
        return {"lossy_cut", "may_not_fit"} if source == "string" else {"may_not_fit"}
    if source == "string":
        return {"lossy_round", "may_not_fit"}
    if target == "time" and source == "datetime":
        return {"lossy_cut"}
    if source not in (target, "date") or (source == "date" and target != "datetime"):
        return {"may_not_fit"}
    risks: set[str] = set()
    if source == target:
        if fsp(engine, new) < fsp(engine, old):
            risks.add("lossy_round")
        if old.base.endswith("with time zone") and not new.base.endswith("with time zone"):
            risks.add("lossy_cut")
    if engine == "mysql" and new.base == "timestamp" and old.base != "timestamp":
        risks.add("may_not_fit")
    return risks


MYSQL_SUGGESTIONS = [
    "int",
    "bigint",
    "int unsigned",
    "bigint unsigned",
    "tinyint(1)",
    "decimal(10,2)",
    "double",
    "varchar(50)",
    "varchar(255)",
    "char(36)",
    "text",
    "mediumtext",
    "longtext",
    "date",
    "datetime",
    "datetime(6)",
    "timestamp",
    "json",
]
PG_SUGGESTIONS = [
    "integer",
    "bigint",
    "smallint",
    "boolean",
    "numeric(10,2)",
    "double precision",
    "text",
    "character varying(50)",
    "character varying(255)",
    "date",
    "timestamp without time zone",
    "timestamp with time zone",
    "uuid",
    "jsonb",
    "bytea",
]
