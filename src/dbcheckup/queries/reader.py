"""Leitor das consultas mais pesadas: `pg_stat_statements` e o digest do `performance_schema`."""

from __future__ import annotations

import datetime as dt
import hashlib
import re
from typing import Any, Literal, NotRequired, TypedDict

from dbcheckup.dbaccess import DbAccessError, ErrorKind, Session
from dbcheckup.queries.hints import QueryHint, hint_for
from dbcheckup.server import NotReadOnlyError, extract_tables

DEFAULT_LIMIT = 20
MAX_LIMIT = 200
#: quantas linhas o servidor ordena e entrega antes do filtro por tabela e do corte
MAX_CANDIDATES = 3000

Sort = Literal["total_time", "mean_time", "calls", "rows_read"]
SORTS: tuple[str, ...] = ("total_time", "mean_time", "calls", "rows_read")

PG_HOWTO = (
    "shared_preload_libraries = 'pg_stat_statements' (precisa reiniciar o servidor) "
    "e CREATE EXTENSION pg_stat_statements; no banco"
)
PG_CREATE_INTERVENTION = "postgresql.pgss.create_extension"
MYSQL_HOWTO = (
    "UPDATE performance_schema.setup_consumers SET ENABLED = 'YES' WHERE NAME = 'statements_digest'"
)
MYSQL_DIGEST_INTERVENTION = "mysql.perf.enable_statements_digest"

_PG_SYSTEM_TEXT = re.compile(
    r"pg_stat_statements|pg_catalog|information_schema|\bpg_(?:stat_\w+|settings|class|roles"
    r"|database|namespace|attribute|index|locks|extension|type|proc)\b",
    re.IGNORECASE,
)
_MY_SYSTEM_TEXT = re.compile(
    r"performance_schema|information_schema|\bmysql\.\w+|\bsys\.\w+", re.IGNORECASE
)
_MY_SYSTEM_SCHEMAS = {"mysql", "sys", "information_schema", "performance_schema"}
_HIDDEN_TEXT = "<insufficient privilege>"
_DIGEST_TRUNCATED = 1024  # `max_digest_length` padrão: acima disso o texto vem cortado
_SQL_TEXT_LIMIT = 1024  # `performance_schema_max_sql_text_length` padrão (QUERY_SAMPLE_TEXT)
#: o limite do digest conta bytes de TOKENS, não do texto. O DIGEST_TEXT que o servidor monta
#: de volta pode parar abaixo do limite (visto no 8.0.42: 992 bytes com limite 1024, terminando em
#: "AS" e sem "..."). Abaixo desta fração do limite o texto não pode ter enchido o limite.
DIGEST_CUT_RATIO = 0.8
#: o tamanho máximo do texto inteiro trazido de uma sessão em execução
FULL_SQL_MAX_CHARS = 100_000


class TableRef(TypedDict):
    schema: str
    name: str


class HeavyQuery(TypedDict):
    rank: int
    #: identifica a consulta normalizada (banco ou schema, usuário e texto): chave dos snapshots
    key: str
    #: banco (PostgreSQL) ou schema (MySQL) onde rodou; "" quando o servidor não diz
    schema: str
    #: só o PostgreSQL separa por usuário
    user: str | None
    #: texto normalizado completo (sem valores), como o servidor guarda
    sql: str
    #: MySQL: um exemplo com valores reais, pode conter dados de clientes
    sample_sql: str | None
    calls: int
    total_ms: float
    mean_ms: float
    max_ms: float
    #: linhas devolvidas (PostgreSQL) ou enviadas (MySQL)
    rows: int
    #: MySQL: linhas examinadas; PostgreSQL: blocos de buffer lidos (aproximado)
    rows_read: int
    #: execuções sem índice (MySQL; None no PostgreSQL)
    no_index_calls: int | None
    tables: list[TableRef]
    #: o texto veio cortado pelo servidor
    truncated: bool
    first_seen: str | None
    last_seen: str | None
    #: o que quer dizer um tipo conhecido de consulta (COMMIT, SET...), vindo do pacote de regras
    hint: QueryHint | None
    #: identificador da consulta no servidor (MySQL DIGEST, PostgreSQL queryid); None quando o
    #: servidor não diz ou o ponto vem de um snapshot antigo
    digest: str | None
    #: MySQL: o exemplo com valores também veio cortado
    #: (performance_schema_max_sql_text_length)
    sample_truncated: NotRequired[bool]
    #: MySQL: o texto inteiro, com valores reais, quando o normalizado veio cortado e o app
    #: achou a consulta inteira: "running" (uma sessão a executa agora; vem de
    #: information_schema.PROCESSLIST), "sample" (o exemplo com valores não foi cortado) ou
    #: "saved" (guardado no arquivo local numa leitura anterior)
    full_sql: NotRequired[str | None]
    full_sql_source: NotRequired[str | None]
    #: "saved": quando o app pegou o texto (ISO 8601 UTC)
    full_sql_seen_at: NotRequired[str | None]


class RememberedText(TypedDict):
    """Texto inteiro guardado no arquivo local numa leitura anterior."""

    sql: str
    #: quando o app pegou o texto (ISO 8601 UTC)
    seen_at: str


class TextLimits(TypedDict):
    """Limites do servidor que cortam o texto das consultas (MySQL), em bytes."""

    #: LEAST(max_digest_length, performance_schema_max_digest_length): o texto normalizado
    digest: int
    #: performance_schema_max_sql_text_length: o exemplo com valores
    sql_text: int


class HeavyQueriesResult(TypedDict):
    engine: str
    available: bool
    #: pgss_missing | pgss_needs_restart | pgss_unreadable | digest_off | permission_denied
    #: | not_available
    reason: str | None
    howto: str | None
    #: id da intervenção que liga a fonte, quando o app consegue
    intervention: str | None
    #: início do acumulado (ISO 8601 UTC) e momento da leitura
    since: str | None
    until: str
    sort: str
    limit: int
    table: str | None
    #: filtro de banco/schema inteiro: a consulta roda nele ou cita tabela dele
    schema: str | None
    #: bancos/schemas que aparecem nas consultas lidas, para o seletor
    schemas: list[str]
    include_system: bool
    #: sempre True: os contadores são acumulados, não por horário
    accumulated: bool
    #: o que `rows_read` conta: rows_examined (MySQL) ou blocks (PostgreSQL, aproximado)
    rows_read_kind: str
    #: quantas linhas o servidor entregou antes dos filtros e do corte
    candidates: int
    #: quantas passaram nos filtros (antes do corte em `limit`)
    matched: int
    #: consultas cujo texto o usuário não pode ver (PostgreSQL)
    hidden: int
    queries: list[HeavyQuery]
    #: MySQL: os limites que cortam o texto, para dizer o que aumentar
    text_limits: NotRequired[TextLimits | None]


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


def _float(value: Any) -> float:
    try:
        return round(float(value or 0), 3)
    except (TypeError, ValueError):
        return 0.0


def _key(engine: str, schema: str, user: str | None, sql: str) -> str:
    raw = "\x00".join((engine, schema, user or "", sql))
    return hashlib.sha1(raw.encode("utf-8"), usedforsecurity=False).hexdigest()[:20]


def parse_table_filter(value: str | None) -> tuple[str, str] | None:
    """`shop.orders` -> ("shop", "orders"); `orders` -> ("", "orders"); vazio -> None."""
    text = (value or "").strip().strip('`"')
    if not text:
        return None
    if "." in text:
        schema, _, name = text.rpartition(".")
        return schema.strip('`"'), name.strip('`"')
    return "", text


def parse_schema_filter(value: str | None) -> str | None:
    """`sql_devnegocios` -> "sql_devnegocios"; `shop.` ou `shop.*` -> "shop"; vazio -> None."""
    text = (value or "").strip().strip('`"').strip()
    text = text.removesuffix(".*").removesuffix(".").strip('`"').strip()
    return text or None


def in_schema(query: HeavyQuery, schema: str) -> bool:
    """A consulta roda no banco/schema (coluna Banco / schema) ou cita tabela dele."""
    wanted = schema.lower()
    if query["schema"].lower() == wanted:
        return True
    return any(ref["schema"].lower() == wanted for ref in query["tables"])


def schemas_of(items: list[HeavyQuery]) -> list[str]:
    """Os bancos/schemas das consultas e das tabelas citadas, sem repetir, em ordem alfabética."""
    found: dict[str, str] = {}
    for item in items:
        for name in (item.get("schema", ""), *(ref["schema"] for ref in item["tables"])):
            if name and name.lower() not in found:
                found[name.lower()] = name
    return sorted(found.values(), key=str.lower)


def _matches(tables: list[TableRef], wanted: tuple[str, str]) -> bool:
    schema, name = wanted
    for found in tables:
        if found["name"].lower() != name.lower():
            continue
        if not schema or not found["schema"] or found["schema"].lower() == schema.lower():
            return True
    return False


def _tables(sql: str) -> list[TableRef]:
    seen: list[TableRef] = []
    for schema, name in extract_tables(sql):
        ref: TableRef = {"schema": schema, "name": name}
        if ref not in seen:
            seen.append(ref)
    return seen


def _empty(  # noqa: PLR0913, PLR0917
    engine: str,
    now: dt.datetime,
    params: dict[str, Any],
    reason: str,
    howto: str | None = None,
    intervention: str | None = None,
) -> HeavyQueriesResult:
    return {
        "engine": engine,
        "available": False,
        "reason": reason,
        "howto": howto,
        "intervention": intervention,
        "since": None,
        "until": _iso(now) or "",
        "sort": params["sort"],
        "limit": params["limit"],
        "table": params["table"],
        "schema": params["schema"],
        "schemas": [],
        "include_system": params["include_system"],
        "accumulated": True,
        "rows_read_kind": "blocks" if engine == "postgresql" else "rows_examined",
        "candidates": 0,
        "matched": 0,
        "hidden": 0,
        "queries": [],
    }


def _finish(
    result: HeavyQueriesResult,
    items: list[HeavyQuery],
    wanted: tuple[str, str] | None,
    schema: str | None = None,
) -> HeavyQueriesResult:
    result["schemas"] = schemas_of(items)
    if schema:
        items = [q for q in items if in_schema(q, schema)]
    if wanted:
        items = [q for q in items if _matches(q["tables"], wanted)]
    result["matched"] = len(items)
    top = items[: result["limit"]]
    for rank, item in enumerate(top, 1):
        item["rank"] = rank
        item["hint"] = hint_for(result["engine"], item["sql"])
    result["queries"] = top
    return result


# --- PostgreSQL ----------------------------------------------------------------------------------

_PG_EXTENSION = "SELECT 1 FROM pg_catalog.pg_extension WHERE extname = 'pg_stat_statements'"
_PG_PRELOADED = (
    "SELECT 1 WHERE position('pg_stat_statements' in "
    "coalesce(current_setting('shared_preload_libraries', true), '')) > 0"
)
_PG_RESET = "SELECT stats_reset FROM pg_stat_statements_info"


def _pg_statement_sql(major: int, sort: str) -> str:
    if major >= 13:  # noqa: PLR2004
        total, mean, high = "total_exec_time", "mean_exec_time", "max_exec_time"
    else:
        total, mean, high = "total_time", "mean_time", "max_time"
    order = {
        "total_time": f"s.{total}",
        "mean_time": f"s.{mean}",
        "calls": "s.calls",
        "rows_read": "(s.shared_blks_hit + s.shared_blks_read)",
    }[sort]
    return f"""
SELECT r.rolname, coalesce(d.datname, ''), s.query, s.calls, s.{total}, s.{mean}, s.{high},
       s.rows, s.shared_blks_hit + s.shared_blks_read, s.queryid::text
FROM pg_stat_statements s
JOIN pg_catalog.pg_roles r ON r.oid = s.userid
LEFT JOIN pg_catalog.pg_database d ON d.oid = s.dbid
ORDER BY {order} DESC NULLS LAST, s.calls DESC LIMIT {MAX_CANDIDATES}
"""


def _read_postgres(
    session: Session, now: dt.datetime, params: dict[str, Any]
) -> HeavyQueriesResult:
    if not session.fetch_all(_PG_EXTENSION):
        if session.fetch_all(_PG_PRELOADED):
            return _empty("postgresql", now, params, "pgss_missing", None, PG_CREATE_INTERVENTION)
        return _empty("postgresql", now, params, "pgss_needs_restart", PG_HOWTO)
    try:
        rows = session.fetch_all(_pg_statement_sql(session.server_version.major, params["sort"]))
    except DbAccessError as exc:
        if exc.kind in (ErrorKind.PERMISSION_DENIED, ErrorKind.QUERY_FAILED):
            return _empty("postgresql", now, params, "pgss_unreadable", PG_HOWTO)
        raise
    result = _empty("postgresql", now, params, "")
    result["available"], result["reason"] = True, None
    try:
        reset = session.fetch_all(_PG_RESET)
        if reset and reset[0][0] is not None:
            result["since"] = _iso(reset[0][0])
    except DbAccessError:
        pass  # antes do PostgreSQL 14 não há data do reset
    result["candidates"] = len(rows)
    items: list[HeavyQuery] = []
    for role, database, query, calls, total, mean, high, returned, blocks, *extra in rows:
        sql = _text(query)
        if sql == _HIDDEN_TEXT:
            result["hidden"] += 1
            continue
        if not params["include_system"] and _PG_SYSTEM_TEXT.search(sql):
            continue
        user, schema = _text(role), _text(database)
        items.append(
            {
                "rank": 0,
                "key": _key("postgresql", schema, user, sql),
                "schema": schema,
                "user": user,
                "sql": sql,
                "sample_sql": None,
                "calls": _int(calls),
                "total_ms": _float(total),
                "mean_ms": _float(mean),
                "max_ms": _float(high),
                "rows": _int(returned),
                "rows_read": _int(blocks),
                "no_index_calls": None,
                "tables": _tables(sql),
                "truncated": False,
                "first_seen": None,
                "last_seen": None,
                "hint": None,
                "digest": _text(extra[0]) if extra and extra[0] is not None else None,
            }
        )
    return _finish(result, items, params["wanted"], params["schema"])


# --- MySQL ---------------------------------------------------------------------------------------

_MY_CONSUMER = (
    "SELECT ENABLED FROM performance_schema.setup_consumers WHERE NAME = 'statements_digest'"
)
_MY_ORDER = {
    "total_time": "SUM_TIMER_WAIT",
    "mean_time": "AVG_TIMER_WAIT",
    "calls": "COUNT_STAR",
    "rows_read": "SUM_ROWS_EXAMINED",
}


def _mysql_digest_sql(sort: str) -> str:
    return f"""
SELECT SCHEMA_NAME, DIGEST_TEXT, QUERY_SAMPLE_TEXT, COUNT_STAR, SUM_TIMER_WAIT, AVG_TIMER_WAIT,
       MAX_TIMER_WAIT, SUM_ROWS_SENT, SUM_ROWS_EXAMINED, SUM_NO_INDEX_USED,
       UNIX_TIMESTAMP(FIRST_SEEN), UNIX_TIMESTAMP(LAST_SEEN), DIGEST,
       LEAST(@@max_digest_length, @@performance_schema_max_digest_length),
       @@performance_schema_max_sql_text_length
FROM performance_schema.events_statements_summary_by_digest
WHERE DIGEST_TEXT IS NOT NULL
ORDER BY {_MY_ORDER[sort]} DESC, COUNT_STAR DESC LIMIT {MAX_CANDIDATES}
"""


def _ms(picoseconds: Any) -> float:
    return _float(_int(picoseconds) / 1e9)


def digest_maybe_cut(sql: str, limit: int = _DIGEST_TRUNCATED) -> bool:
    """O texto normalizado do MySQL pode ter parado no limite do digest.

    O limite (`max_digest_length`, `performance_schema_max_digest_length`) conta bytes de tokens,
    não do texto, e o servidor não marca o corte: o texto pode parar abaixo do limite e no meio
    da consulta. Daí a margem de `DIGEST_CUT_RATIO`.
    """
    return len(sql.encode("utf-8")) >= DIGEST_CUT_RATIO * (limit or _DIGEST_TRUNCATED)


def sample_cut(sample: str, limit: int = _SQL_TEXT_LIMIT) -> bool:
    """O exemplo com valores parou em `performance_schema_max_sql_text_length` (fim "...")."""
    size = len(sample.encode("utf-8"))
    # o "..." entra dentro do limite; um caractere de vários bytes pode sobrar antes dele
    return sample.endswith("...") and size >= (limit or _SQL_TEXT_LIMIT) - 4


def _same_text(a: str, b: str) -> bool:
    # import aqui: o pacote tracking importa este módulo (import circular no topo)
    from dbcheckup.tracking.textnorm import normalize  # noqa: PLC0415

    return normalize(a) == normalize(b)


def _starts_like(full: str, cut: str) -> bool:
    """`full` é a consulta inteira de que `cut` (normalizado e cortado) é o começo."""
    from dbcheckup.tracking.textnorm import TAIL_DROP, normalize  # noqa: PLC0415

    head = normalize(cut)[:-TAIL_DROP]
    return bool(head) and normalize(full).startswith(head)


def _cut_state(
    sql: str, sample: str, digest_limit: int, sql_limit: int
) -> tuple[bool, bool, str | None]:
    """Se o texto normalizado veio cortado e, quando der, o texto inteiro pelo exemplo."""
    sample_truncated = bool(sample) and sample_cut(sample, sql_limit)
    truncated = digest_maybe_cut(sql, digest_limit)
    full: str | None = None
    if truncated and sample and not sample_truncated:
        # o exemplo está inteiro: se for maior que o normalizado, é ele a consulta inteira
        if _same_text(sample, sql):
            truncated = False
        else:
            full = sample
    return truncated, sample_truncated, full


_MY_RUNNING_DIGESTS = """
SELECT ec.DIGEST, t.PROCESSLIST_ID
FROM performance_schema.events_statements_current ec
JOIN performance_schema.threads t ON t.THREAD_ID = ec.THREAD_ID
WHERE ec.END_EVENT_ID IS NULL AND ec.DIGEST IS NOT NULL AND t.PROCESSLIST_ID IS NOT NULL
"""
_MY_PROCESSLIST = (
    "SELECT id, LEFT(info, {chars}) FROM information_schema.processlist WHERE id IN ({ids})"
)


def _running_full_text(session: Session, items: list[HeavyQuery]) -> None:
    """Traz o texto inteiro das consultas cortadas que alguma sessão executa agora.

    O performance_schema guarda o digest da consulta em execução; com ele se acha a sessão, e
    `information_schema.PROCESSLIST.INFO` traz o texto inteiro dela. Se a
    consulta não estiver rodando no momento da leitura, fica o texto cortado.
    """
    wanted = {
        q["digest"]: q for q in items if q["truncated"] and not q.get("full_sql") and q["digest"]
    }
    if not wanted:
        return
    try:
        running = [
            (_text(r[0]), int(r[1]))
            for r in session.fetch_all(_MY_RUNNING_DIGESTS)
            if _text(r[0]) in wanted
        ]
        if not running:
            return
        ids = ", ".join(sorted({str(pid) for _, pid in running}))
        sql = _MY_PROCESSLIST.format(chars=FULL_SQL_MAX_CHARS, ids=ids)
        texts = {int(r[0]): _text(r[1]) for r in session.fetch_all(sql) if r[1] is not None}
    except DbAccessError:
        return  # sem permissão ou sem a tabela: fica o texto cortado
    for digest, pid in running:
        query, text = wanted[digest], texts.get(pid, "")
        # a sessão pode ter passado para outra consulta entre as duas leituras
        longer = len(text) > max(len(query["sql"]), len(query.get("full_sql") or ""))
        if longer and _starts_like(text, query["sql"]):
            query["full_sql"], query["full_sql_source"] = text, "running"


def _remembered_full_text(items: list[HeavyQuery], saved: dict[str, RememberedText]) -> None:
    """O texto inteiro guardado numa leitura anterior, para quem segue cortado agora."""
    for q in items:
        found = saved.get(q["digest"] or "") if q["truncated"] and not q.get("full_sql") else None
        if found and len(found["sql"]) > len(q["sql"]) and _starts_like(found["sql"], q["sql"]):
            q["full_sql"], q["full_sql_source"] = found["sql"], "saved"
            q["full_sql_seen_at"] = found["seen_at"]


def _with_full_tables(items: list[HeavyQuery]) -> None:
    """As tabelas lidas do texto inteiro, quando o cortado parou antes do FROM."""
    for q in items:
        full = q.get("full_sql")
        if full:
            q["tables"] = _tables(full)


def _read_mysql(session: Session, now: dt.datetime, params: dict[str, Any]) -> HeavyQueriesResult:
    try:
        rows = session.fetch_all(_mysql_digest_sql(params["sort"]))
        consumer = session.fetch_all(_MY_CONSUMER)
    except DbAccessError as exc:
        if exc.kind == ErrorKind.PERMISSION_DENIED:
            return _empty("mysql", now, params, "permission_denied")
        if exc.kind == ErrorKind.QUERY_FAILED:
            return _empty("mysql", now, params, "not_available")
        raise
    digest_off = not consumer or str(consumer[0][0]).upper() != "YES"
    if digest_off and not rows:
        return _empty("mysql", now, params, "digest_off", MYSQL_HOWTO, MYSQL_DIGEST_INTERVENTION)
    result = _empty("mysql", now, params, "")
    result["available"] = True
    result["reason"] = "digest_off" if digest_off else None
    if digest_off:
        result["howto"], result["intervention"] = MYSQL_HOWTO, MYSQL_DIGEST_INTERVENTION
    result["candidates"] = len(rows)
    first: dt.datetime | None = None
    items: list[HeavyQuery] = []
    limits: dict[str, int] = {}
    for row in rows:
        (
            schema_name,
            digest,
            sample,
            calls,
            total,
            mean,
            high,
            sent,
            examined,
            no_index,
            first_seen,
            last_seen,
            *extra,
        ) = row
        sql, schema = _text(digest), _text(schema_name)
        moments = [
            dt.datetime.fromtimestamp(float(s), dt.UTC) if s is not None else None
            for s in (first_seen, last_seen)
        ]
        digest_id = _text(extra[0]) if extra and extra[0] is not None else None
        # o texto normalizado para no limite efetivo do servidor (o menor dos dois), não
        # sempre em 1024: quem aumentou o limite não vê mais o aviso à toa
        digest_limit = _int(extra[1]) if len(extra) > 1 and extra[1] is not None else 0
        digest_limit = digest_limit or _DIGEST_TRUNCATED
        sql_limit = _int(extra[2]) if len(extra) > 2 and extra[2] is not None else 0  # noqa: PLR2004
        sql_limit = sql_limit or _SQL_TEXT_LIMIT
        limits = {"digest": digest_limit, "sql_text": sql_limit}
        truncated, sample_truncated, full = _cut_state(sql, _text(sample), digest_limit, sql_limit)
        if moments[0] is not None:
            first = moments[0] if first is None else min(first, moments[0])
        if not params["include_system"] and (
            schema.lower() in _MY_SYSTEM_SCHEMAS or _MY_SYSTEM_TEXT.search(sql)
        ):
            continue
        items.append(
            {
                "rank": 0,
                "key": _key("mysql", schema, None, sql),
                "schema": schema,
                "user": None,
                "sql": sql,
                "sample_sql": _text(sample) or None,
                "calls": _int(calls),
                "total_ms": _ms(total),
                "mean_ms": _ms(mean),
                "max_ms": _ms(high),
                "rows": _int(sent),
                "rows_read": _int(examined),
                "no_index_calls": _int(no_index),
                "tables": _tables(sql),
                "first_seen": _iso(moments[0]),
                "last_seen": _iso(moments[1]),
                "hint": None,
                "digest": digest_id,
                "truncated": truncated,
                "sample_truncated": sample_truncated,
                "full_sql": full,
                "full_sql_source": "sample" if full else None,
            }
        )
    result["since"] = _iso(first)
    if limits:
        result["text_limits"] = {"digest": limits["digest"], "sql_text": limits["sql_text"]}
    _running_full_text(session, items)
    _remembered_full_text(items, params["saved"])
    _with_full_tables(items)
    return _finish(result, items, params["wanted"], params["schema"])


def read_heavy_queries(  # noqa: PLR0913
    session: Session,
    *,
    sort: str = "total_time",
    limit: int = DEFAULT_LIMIT,
    table: str | None = None,
    include_system: bool = False,
    now: dt.datetime | None = None,
    schema: str | None = None,
    saved: dict[str, RememberedText] | None = None,
) -> HeavyQueriesResult:
    """As top `limit` consultas por `sort`, de todo o servidor, de um banco/schema inteiro
    (`schema`) ou só as que citam `table`. `saved`: textos inteiros guardados no arquivo
    local, por digest, para as consultas que o MySQL só tem cortadas."""
    if not session.read_only:
        raise NotReadOnlyError("A leitura das consultas pesadas só roda em sessão somente leitura.")
    if sort not in SORTS:
        raise ValueError(f"ordenação desconhecida: {sort}")
    wanted = parse_table_filter(table)
    params: dict[str, Any] = {
        "sort": sort,
        "limit": max(1, min(int(limit), MAX_LIMIT)),
        "table": table.strip() if table and table.strip() else None,
        "schema": parse_schema_filter(schema),
        "include_system": include_system,
        "wanted": wanted,
        "saved": saved or {},
    }
    now = now or dt.datetime.now(dt.UTC)
    if session.server_version.engine == "mysql":
        return _read_mysql(session, now, params)
    return _read_postgres(session, now, params)
