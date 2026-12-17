"""Bancos, schemas e tabelas que cada usuário tocou, quando o servidor permite saber.

Nenhum dos dois bancos guarda isso de forma completa. O que existe:
- PostgreSQL `pg_stat_statements`: por papel e por banco (`dbid`), **exato**; as tabelas só vêm do
  texto das consultas guardadas, por um leitor simples (`extract_tables`), **aproximado**.
- MySQL `events_statements_summary_by_digest`: schemas e consultas, **sem usuário** (o digest soma
  todos); `events_statements_history_long` (consumidor desligado por padrão) liga sessão, usuário,
  schema e texto, mas só guarda as últimas consultas: **aproximado**, e o usuário vem de
  `performance_schema.threads`, que só conhece sessões ainda abertas.

Cada item diz a origem (`exact` ou `approximate`) e o período que cobre. Quando nada disso está
disponível, devolve o motivo e como ligar, sem inventar dado. Só leitura (ADR-008).
"""

from __future__ import annotations

import datetime as dt
import re
from collections import Counter
from typing import Any, Literal, TypedDict

from dbcheckup.dbaccess import DbAccessError, ErrorKind, Session
from dbcheckup.server.reader import NotReadOnlyError

MAX_STATEMENTS = 3000
MAX_PER_USER = 100

Kind = Literal["database", "schema", "table"]
Source = Literal["exact", "approximate"]

_KEYWORDS_TABLE = {"from", "join", "into", "update", "table", "using"}
_NOT_A_TABLE = {
    "select",
    "lateral",
    "unnest",
    "values",
    "only",
    "set",
    "where",
    "on",
    "as",
    "dual",
    "generate_series",
    "(",
}
_TOKEN = re.compile(
    r"""
    (?P<space>\s+)
  | (?P<lcomment>--[^\n]*|\#[^\n]*)
  | (?P<bcomment>/\*.*?\*/)
  | (?P<string>'(?:[^'\\]|\\.|'')*')
  | (?P<dollar>\$[A-Za-z_]*\$.*?\$[A-Za-z_]*\$)
  | (?P<qident>"(?:[^"]|"")+"|`(?:[^`]|``)+`)
  | (?P<word>[A-Za-z_][\w$]*)
  | (?P<param>\$\d+|\?|%s)
  | (?P<number>\d+(?:\.\d+)?)
  | (?P<punct>[(),.;=<>!+\-*/|&:\[\]]+)
    """,
    re.VERBOSE | re.DOTALL,
)


def _unquote(token: str) -> str:
    if token[0] == '"':
        return token[1:-1].replace('""', '"')
    if token[0] == "`":
        return token[1:-1].replace("``", "`")
    return token


def _tokens(sql: str) -> list[tuple[str, str]]:
    """(tipo, texto) sem espaços, comentários e literais: nomes (`ident`), palavras e pontuação."""
    out: list[tuple[str, str]] = []
    pos = 0
    while pos < len(sql):
        m = _TOKEN.match(sql, pos)
        if m is None:
            pos += 1  # caractere que o leitor não conhece: pula
            continue
        pos = m.end()
        kind = m.lastgroup or ""
        if kind in ("space", "lcomment", "bcomment", "string", "dollar", "number", "param"):
            continue
        if kind == "qident":
            out.append(("ident", _unquote(m.group())))
        elif kind == "word":
            out.append(("word", m.group()))
        else:
            out.append(("punct", m.group()))
    return out


def _cte_names(tokens: list[tuple[str, str]]) -> set[str]:
    """Nomes definidos por `WITH nome AS (...)`, que não são tabelas."""
    names: set[str] = set()
    for i, (kind, text) in enumerate(tokens):
        if (
            kind == "word"
            and text.lower() == "as"
            and i > 0
            and tokens[i - 1][0] in ("word", "ident")
        ):
            before = tokens[i - 1][1]
            if i + 1 < len(tokens) and tokens[i + 1][1] == "(" and _starts_cte(tokens, i):
                names.add(before.lower())
    return names


def _starts_cte(tokens: list[tuple[str, str]], as_index: int) -> bool:
    """O nome antes do AS está numa lista de WITH (depois de WITH ou de uma vírgula de CTE)?"""
    j = as_index - 2
    depth = 0
    while j >= 0:
        kind, text = tokens[j]
        if text == ")":
            depth += 1
        elif text == "(":
            depth -= 1
            if depth < 0:
                return False
        elif depth == 0 and kind == "word" and text.lower() in ("with", "recursive"):
            return True
        elif depth == 0 and kind == "word" and text.lower() in ("select", "from", "where"):
            return False
        j -= 1
    return False


def extract_tables(sql: str) -> list[tuple[str, str]]:
    """Tabelas citadas na consulta como (schema, tabela); schema vazio quando não vem no texto.

    Leitor simples e **aproximado**: olha o que vem depois de FROM, JOIN, INTO, UPDATE, TABLE e
    USING (inclusive listas separadas por vírgula depois de FROM), ignora subconsultas, nomes de
    CTE (`WITH x AS (...)`), funções, comentários e textos entre aspas. Não entende visões, nem
    SQL dinâmico, nem apelidos de outras sintaxes: por isso o resultado sai marcado aproximado.
    """
    tokens = _tokens(sql)
    ctes = _cte_names(tokens)
    found: list[tuple[str, str]] = []
    i = 0
    while i < len(tokens):
        kind, text = tokens[i]
        if kind == "word" and text.lower() in _KEYWORDS_TABLE:
            i = _read_table_list(tokens, i + 1, text.lower(), ctes, found)
        else:
            i += 1
    return found


def _read_name(
    tokens: list[tuple[str, str]], i: int, *, may_be_function: bool
) -> tuple[tuple[str, str] | None, int]:
    """Lê `nome`, `schema.nome` ou `banco.schema.nome` em tokens[i]; devolve o fim da leitura."""
    if i >= len(tokens) or tokens[i][0] not in ("word", "ident"):
        return None, i
    if tokens[i][0] == "word" and tokens[i][1].lower() in _NOT_A_TABLE:
        return None, i
    parts = [tokens[i][1]]
    i += 1
    while i + 1 < len(tokens) and tokens[i][1] == "." and tokens[i + 1][0] in ("word", "ident"):
        parts.append(tokens[i + 1][1])
        i += 2
    if may_be_function and i < len(tokens) and tokens[i][1] == "(":
        return None, i  # função (generate_series(...), now()...)
    return (parts[-2] if len(parts) > 1 else "", parts[-1]), i


def _read_table_list(
    tokens: list[tuple[str, str]],
    start: int,
    keyword: str,
    ctes: set[str],
    found: list[tuple[str, str]],
) -> int:
    i = start
    while True:
        # `IF NOT EXISTS`, `ONLY`, `LATERAL` entre a palavra-chave e o nome
        while (
            i < len(tokens)
            and tokens[i][0] == "word"
            and tokens[i][1].lower() in ("if", "not", "exists", "only")
        ):
            i += 1
        name, i = _read_name(tokens, i, may_be_function=keyword in ("from", "join"))
        if name is not None and not (name[0] == "" and name[1].lower() in ctes):
            found.append(name)
        if keyword != "from":
            return i
        # apelido (`t x`, `t AS x`) e depois, se vier vírgula, outra tabela da lista
        if i < len(tokens) and tokens[i][0] == "word" and tokens[i][1].lower() == "as":
            i += 2
        elif (
            i < len(tokens)
            and tokens[i][0] in ("word", "ident")
            and tokens[i][1].lower() not in _CLAUSES
        ):
            i += 1
        if i < len(tokens) and tokens[i][1] == ",":
            i += 1
            continue
        return i


_CLAUSES = {
    "where", "join", "left", "right", "inner", "outer", "full", "cross", "natural", "on", "using",
    "group", "order", "limit", "offset", "having", "union", "except", "intersect", "window",
    "for", "returning", "set", "select", "values", "fetch", "lateral",
}  # fmt: skip


class ObjectUse(TypedDict):
    kind: Kind
    #: banco (PostgreSQL), schema (MySQL) ou schema da tabela ("" quando o texto não diz)
    schema: str
    name: str
    #: chamadas (PostgreSQL) ou comandos (MySQL) que citam o objeto
    count: int
    source: Source
    #: período que o dado cobre (ISO 8601 UTC); None quando só se sabe "desde o início/reset"
    since: str | None
    until: str | None


class UserObjects(TypedDict):
    user: str
    objects: list[ObjectUse]


class ObjectsResult(TypedDict):
    engine: str
    available: bool
    #: not_available | permission_denied | consumer_off | pgss_missing | ...
    reason: str | None
    #: como ligar o que falta
    howto: str | None
    #: de onde vieram os números
    sources: list[str]
    #: por usuário (PostgreSQL por papel; MySQL só com o consumidor history_long ligado)
    users: list[UserObjects]
    #: o que o servidor não separa por usuário (MySQL: digest por schema)
    shared: list[ObjectUse]
    #: o servidor só mostra sessões abertas / últimas consultas: o dado é uma amostra
    sampled: bool


def _iso(moment: dt.datetime | None) -> str | None:
    return moment.astimezone(dt.UTC).isoformat(timespec="seconds") if moment else None


def _text(value: Any) -> str:
    if isinstance(value, bytes):
        return value.decode("utf-8", "replace")
    return "" if value is None else str(value)


def _int(value: Any) -> int:
    try:
        return int(value or 0)
    except (TypeError, ValueError):
        return 0


def _top(items: list[ObjectUse]) -> list[ObjectUse]:
    return sorted(items, key=lambda o: (-o["count"], o["kind"], o["schema"], o["name"]))[
        :MAX_PER_USER
    ]


def _table_uses(
    statements: list[tuple[str, int]], since: str | None, until: str | None
) -> list[ObjectUse]:
    counts: Counter[tuple[str, str]] = Counter()
    for sql, calls in statements:
        for table in set(extract_tables(sql)):
            counts[table] += calls
    return [
        {
            "kind": "table",
            "schema": schema,
            "name": name,
            "count": n,
            "source": "approximate",
            "since": since,
            "until": until,
        }
        for (schema, name), n in counts.items()
    ]


def _empty(engine: str, reason: str, howto: str | None = None) -> ObjectsResult:
    return {
        "engine": engine,
        "available": False,
        "reason": reason,
        "howto": howto,
        "sources": [],
        "users": [],
        "shared": [],
        "sampled": False,
    }


# --- PostgreSQL ----------------------------------------------------------------------------------

_PG_EXTENSION = "SELECT 1 FROM pg_catalog.pg_extension WHERE extname = 'pg_stat_statements'"
_PG_STATEMENTS = f"""
SELECT r.rolname, coalesce(d.datname, ''), s.query, s.calls
FROM pg_stat_statements s
JOIN pg_catalog.pg_roles r ON r.oid = s.userid
LEFT JOIN pg_catalog.pg_database d ON d.oid = s.dbid
ORDER BY s.calls DESC LIMIT {MAX_STATEMENTS}
"""
_PG_RESET = "SELECT stats_reset FROM pg_stat_statements_info"
PG_HOWTO = (
    "shared_preload_libraries = 'pg_stat_statements' (precisa reiniciar o servidor) "
    "e CREATE EXTENSION pg_stat_statements; no banco"
)


def _read_postgres(session: Session, now: dt.datetime) -> ObjectsResult:
    if not session.fetch_all(_PG_EXTENSION):
        return _empty("postgresql", "pgss_missing", PG_HOWTO)
    try:
        rows = session.fetch_all(_PG_STATEMENTS)
    except DbAccessError as exc:
        if exc.kind in (ErrorKind.PERMISSION_DENIED, ErrorKind.QUERY_FAILED):
            return _empty("postgresql", "pgss_unreadable", PG_HOWTO)
        raise
    since: str | None = None
    try:
        reset = session.fetch_all(_PG_RESET)
        if reset and reset[0][0] is not None:
            since = _iso(reset[0][0])
    except DbAccessError:
        pass  # antes do PostgreSQL 14 não há data do reset
    until = _iso(now)
    databases: dict[str, Counter[str]] = {}
    statements: dict[str, list[tuple[str, int]]] = {}
    for role, database, query, calls in rows:
        user = _text(role)
        if database:
            databases.setdefault(user, Counter())[_text(database)] += _int(calls)
        statements.setdefault(user, []).append((_text(query), _int(calls)))
    users: list[UserObjects] = []
    for user in sorted({*databases, *statements}, key=str.lower):
        found: list[ObjectUse] = [
            {
                "kind": "database",
                "schema": "",
                "name": name,
                "count": n,
                "source": "exact",
                "since": since,
                "until": until,
            }
            for name, n in databases.get(user, Counter()).items()
        ]
        found += _table_uses(statements.get(user, []), since, until)
        users.append({"user": user, "objects": _top(found)})
    return {
        "engine": "postgresql",
        "available": True,
        "reason": None,
        "howto": None,
        "sources": ["pg_stat_statements"],
        "users": users,
        "shared": [],
        "sampled": False,
    }


# --- MySQL ---------------------------------------------------------------------------------------

_MY_DIGEST = f"""
SELECT SCHEMA_NAME, DIGEST_TEXT, COUNT_STAR,
       UNIX_TIMESTAMP(FIRST_SEEN), UNIX_TIMESTAMP(LAST_SEEN)
FROM performance_schema.events_statements_summary_by_digest
WHERE SCHEMA_NAME IS NOT NULL ORDER BY COUNT_STAR DESC LIMIT {MAX_STATEMENTS}
"""
_MY_CONSUMER = (
    "SELECT ENABLED FROM performance_schema.setup_consumers "
    "WHERE NAME = 'events_statements_history_long'"
)
_MY_HISTORY = f"""
SELECT t.PROCESSLIST_USER, h.CURRENT_SCHEMA, h.SQL_TEXT, h.TIMER_START
FROM performance_schema.events_statements_history_long h
JOIN performance_schema.threads t ON t.THREAD_ID = h.THREAD_ID
WHERE h.SQL_TEXT IS NOT NULL AND t.PROCESSLIST_USER IS NOT NULL
ORDER BY h.EVENT_ID DESC LIMIT {MAX_STATEMENTS}
"""
_MY_UPTIME = (
    "SELECT CAST(UNIX_TIMESTAMP() AS SIGNED), CAST(variable_value AS SIGNED) "
    "FROM performance_schema.global_status WHERE variable_name = 'Uptime'"
)
MYSQL_HOWTO = (
    "UPDATE performance_schema.setup_consumers SET ENABLED = 'YES' "
    "WHERE NAME = 'events_statements_history_long'"
)
CONSUMER_INTERVENTION = "mysql.perf.enable_history_long"


def _read_mysql(session: Session, now: dt.datetime) -> ObjectsResult:
    try:
        digests = session.fetch_all(_MY_DIGEST)
    except DbAccessError as exc:
        if exc.kind == ErrorKind.PERMISSION_DENIED:
            return _empty("mysql", "permission_denied")
        if exc.kind == ErrorKind.QUERY_FAILED:
            return _empty("mysql", "not_available")
        raise
    schemas: Counter[str] = Counter()
    first: dt.datetime | None = None
    statements: list[tuple[str, int]] = []
    for schema, text, count, seen_first, _last in digests:
        schemas[_text(schema)] += _int(count)
        statements.append((_text(text), _int(count)))
        if seen_first is not None:
            moment = dt.datetime.fromtimestamp(float(seen_first), dt.UTC)
            first = moment if first is None else min(first, moment)
    since, until = _iso(first), _iso(now)
    shared: list[ObjectUse] = [
        {
            "kind": "schema",
            "schema": "",
            "name": name,
            "count": n,
            "source": "exact",
            "since": since,
            "until": until,
        }
        for name, n in schemas.items()
    ]
    shared += _table_uses(statements, since, until)
    result: ObjectsResult = {
        "engine": "mysql",
        "available": True,
        "reason": None,
        "howto": None,
        "sources": ["events_statements_summary_by_digest"],
        "users": [],
        "shared": _top(shared),
        "sampled": False,
    }
    consumer = session.fetch_all(_MY_CONSUMER)
    if not consumer or str(consumer[0][0]).upper() != "YES":
        result["reason"] = "consumer_off"
        result["howto"] = MYSQL_HOWTO
        return result
    _add_history(session, result, now)
    return result


def _add_history(session: Session, result: ObjectsResult, now: dt.datetime) -> None:
    try:
        rows = session.fetch_all(_MY_HISTORY)
        uptime = session.fetch_all(_MY_UPTIME)
    except DbAccessError as exc:
        if exc.kind in (ErrorKind.PERMISSION_DENIED, ErrorKind.QUERY_FAILED):
            result["reason"] = "history_unreadable"
            return
        raise
    started = (
        dt.datetime.fromtimestamp(_int(uptime[0][0]) - _int(uptime[0][1]), dt.UTC)
        if uptime
        else None
    )
    schemas: dict[str, Counter[str]] = {}
    statements: dict[str, list[tuple[str, int]]] = {}
    oldest: dt.datetime | None = None
    for user, schema, sql, timer in rows:
        name = _text(user)
        if schema:
            schemas.setdefault(name, Counter())[_text(schema)] += 1
        statements.setdefault(name, []).append((_text(sql), 1))
        if started is not None and timer is not None:
            moment = started + dt.timedelta(seconds=_int(timer) / 1e12)
            oldest = moment if oldest is None else min(oldest, moment)
    since, until = _iso(oldest), _iso(now)
    users: list[UserObjects] = []
    for name in sorted({*schemas, *statements}, key=str.lower):
        found: list[ObjectUse] = [
            {
                "kind": "schema",
                "schema": "",
                "name": schema,
                "count": n,
                "source": "approximate",
                "since": since,
                "until": until,
            }
            for schema, n in schemas.get(name, Counter()).items()
        ]
        found += _table_uses(statements.get(name, []), since, until)
        users.append({"user": name, "objects": _top(found)})
    result["users"] = users
    result["sampled"] = True
    result["sources"].append("events_statements_history_long")


def read_objects(session: Session, now: dt.datetime | None = None) -> ObjectsResult:
    """O que dá para saber dos objetos que cada usuário tocou, dizendo a origem e o período."""
    if not session.read_only:
        raise NotReadOnlyError(
            "A leitura dos objetos por usuário só roda em sessão somente leitura."
        )
    now = now or dt.datetime.now(dt.UTC)
    if session.server_version.engine == "mysql":
        return _read_mysql(session, now)
    return _read_postgres(session, now)
