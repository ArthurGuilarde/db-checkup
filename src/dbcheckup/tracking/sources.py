"""O que o servidor oferece para acompanhar consultas, o digest de uma sessão e as sugestões
de versão anterior e de versão nova. Só leitura."""

from __future__ import annotations

from typing import Any, TypedDict

from dbcheckup.clients import QUERY_MAX_CHARS
from dbcheckup.dbaccess import DbAccessError, ErrorKind, Session
from dbcheckup.queries.reader import (
    MYSQL_DIGEST_INTERVENTION,
    MYSQL_HOWTO,
    PG_CREATE_INTERVENTION,
    PG_HOWTO,
    HeavyQuery,
    TableRef,
    _tables,
)
from dbcheckup.tracking.store import Tracking, TrackingStore
from dbcheckup.tracking.textnorm import (
    normalize,
    same_statement,
    same_target,
    strip_values,
    write_target,
)

#: o texto de uma sessão sai cortado neste tamanho (`clients.reader`)
SESSION_QUERY_CHARS = QUERY_MAX_CHARS
MAX_CANDIDATES = 30

_MY_CONSUMERS = (
    "SELECT NAME, ENABLED FROM performance_schema.setup_consumers WHERE NAME IN "
    "('statements_digest', 'events_statements_history', 'events_statements_history_long')"
)
_PG_EXTENSION = "SELECT 1 FROM pg_catalog.pg_extension WHERE extname = 'pg_stat_statements'"
_PG_PRELOADED = (
    "SELECT 1 WHERE position('pg_stat_statements' in "
    "coalesce(current_setting('shared_preload_libraries', true), '')) > 0"
)
_PG_COMPUTE_QUERY_ID = "SELECT current_setting('compute_query_id', true)"
MIN_QUERY_ID_MAJOR = 14
MIN_STATEMENT_DIGEST_MAJOR = 8


class SourceStatus(TypedDict):
    engine: str
    #: dá para acompanhar por digest (a fonte do servidor está ligada e legível)
    available: bool
    #: o que falta: digest_off | history_off | permission_denied | not_available | pgss_missing
    #: | pgss_needs_restart | pgss_unreadable. Vazio quando está tudo no lugar
    missing: list[str]
    #: avisos que não impedem: query_id_off (PostgreSQL), history_long_off (MySQL)
    notes: list[str]
    howto: str | None
    intervention: str | None
    #: o servidor guarda as últimas execuções por sessão (MySQL events_statements_history)
    history: bool
    history_short: bool
    history_long: bool
    #: o servidor dá o identificador da consulta em execução (STATEMENT_DIGEST ou query_id)
    session_digest: bool


def probe_sources(session: Session) -> SourceStatus:
    """Diz o que falta no servidor para acompanhar consultas, como a aba Consultas faz."""
    version = session.server_version
    if version.engine == "mysql":
        return _probe_mysql(session)
    return _probe_postgres(session)


def _status(engine: str) -> SourceStatus:
    return {
        "engine": engine,
        "available": True,
        "missing": [],
        "notes": [],
        "howto": None,
        "intervention": None,
        "history": False,
        "history_short": False,
        "history_long": False,
        "session_digest": False,
    }


def _probe_mysql(session: Session) -> SourceStatus:
    out = _status("mysql")
    try:
        rows = session.fetch_all(_MY_CONSUMERS)
    except DbAccessError as exc:
        out["available"] = False
        out["missing"] = [
            "permission_denied" if exc.kind == ErrorKind.PERMISSION_DENIED else "not_available"
        ]
        return out
    enabled = {str(r[0]).lower(): str(r[1]).upper() == "YES" for r in rows}
    if not enabled.get("statements_digest"):
        out["available"] = False
        out["missing"].append("digest_off")
        out["howto"], out["intervention"] = MYSQL_HOWTO, MYSQL_DIGEST_INTERVENTION
    history = enabled.get("events_statements_history", False)
    long_history = enabled.get("events_statements_history_long", False)
    out["history"] = history or long_history
    out["history_short"], out["history_long"] = history, long_history
    if not out["history"]:
        out["missing"].append("history_off")
    elif not long_history:
        out["notes"].append("history_long_off")
    out["session_digest"] = session.server_version.major >= MIN_STATEMENT_DIGEST_MAJOR
    return out


def _probe_postgres(session: Session) -> SourceStatus:
    out = _status("postgresql")
    if not session.fetch_all(_PG_EXTENSION):
        out["available"] = False
        if session.fetch_all(_PG_PRELOADED):
            out["missing"].append("pgss_missing")
            out["intervention"] = PG_CREATE_INTERVENTION
        else:
            out["missing"].append("pgss_needs_restart")
            out["howto"] = PG_HOWTO
    if session.server_version.major >= MIN_QUERY_ID_MAJOR:
        try:
            setting = session.fetch_all(_PG_COMPUTE_QUERY_ID)
        except DbAccessError:
            setting = []
        if setting and str(setting[0][0]).lower() == "off":
            out["notes"].append("query_id_off")
        else:
            out["session_digest"] = True
    return out


class SessionDigest(TypedDict):
    digest: str | None
    #: statement_digest | query_id | text | None
    source: str | None
    #: a consulta da aba Consultas com esse digest ou esse texto, quando está lá
    match: HeavyQuery | None
    sql: str
    tables: list[TableRef]


def session_digest(
    session: Session, pid: int, query: str, heavy: list[HeavyQuery]
) -> SessionDigest:
    """O digest da consulta que a sessão `pid` está rodando.

    MySQL 8.0+: `STATEMENT_DIGEST`. PostgreSQL 14+: `query_id` de `pg_stat_activity`. Senão, pelo
    texto normalizado contra as consultas da aba Consultas."""
    digest: str | None = None
    source: str | None = None
    version = session.server_version
    if version.engine == "mysql":
        if version.major >= MIN_STATEMENT_DIGEST_MAJOR and len(query) < SESSION_QUERY_CHARS:
            digest = _scalar(session, "SELECT STATEMENT_DIGEST(%s)", (query,))
            source = "statement_digest" if digest else None
    elif version.major >= MIN_QUERY_ID_MAJOR:
        digest = _scalar(
            session,
            "SELECT query_id::text FROM pg_catalog.pg_stat_activity WHERE pid = %s",
            (pid,),
        )
        digest = None if digest in (None, "", "0") else digest
        source = "query_id" if digest else None
    match: HeavyQuery | None = None
    if digest:
        match = next((q for q in heavy if q["digest"] == digest), None)
    if match is None:
        wanted = normalize(query)
        cut = len(query) >= SESSION_QUERY_CHARS
        for q in heavy:
            if same_statement(
                wanted, normalize(q["sql"]), a_truncated=cut, b_truncated=q["truncated"]
            ):
                match = q
                break
        if match is not None and digest is None:
            digest, source = match["digest"], "text" if match["digest"] else None
    sql = match["sql"] if match is not None else normalize_for_storage(query)
    return {
        "digest": digest,
        "source": source,
        "match": match,
        "sql": sql,
        "tables": _tables(query),
    }


def normalize_for_storage(query: str) -> str:
    """O texto da sessão sem valores (formato preservado), para guardar como versão."""
    return strip_values(query)


def _scalar(session: Session, sql: str, params: tuple[Any, ...]) -> str | None:
    try:
        rows = session.fetch_all(sql, params)
    except DbAccessError:
        return None
    if not rows or rows[0][0] is None:
        return None
    value = rows[0][0]
    return value.decode("utf-8", "replace") if isinstance(value, bytes) else str(value)


# --- sugestões -------------------------------------------------------------------------------


class PreviousCandidate(TypedDict):
    #: current (leitura de agora) | snapshot
    source: str
    snapshot_id: int | None
    taken_at: str | None
    #: grava na mesma tabela de destino (vêm primeiro)
    writes_target: bool
    query: HeavyQuery


def _names(tables: list[TableRef]) -> set[str]:
    return {t["name"].lower() for t in tables}


def suggest_previous(
    sql: str,
    tables: list[TableRef],
    digest: str | None,
    current: list[HeavyQuery],
    snapshots: list[tuple[int, str, list[HeavyQuery]]],
) -> list[PreviousCandidate]:
    """As outras consultas da leitura atual e dos snapshots que gravam ou leem as mesmas tabelas,
    primeiro as que gravam na tabela de destino da consulta."""
    target = write_target(sql)
    names = _names(tables)
    mine = normalize(sql)
    seen: set[str] = set()
    found: list[PreviousCandidate] = []

    def consider(q: HeavyQuery, source: str, snap_id: int | None, taken: str | None) -> None:
        if (digest and q["digest"] == digest) or normalize(q["sql"]) == mine or q["key"] in seen:
            return
        theirs = write_target(q["sql"])
        writes = same_target(target, theirs)
        if not writes and not (names and names & _names(q["tables"])):
            return
        seen.add(q["key"])
        found.append(
            {
                "source": source,
                "snapshot_id": snap_id,
                "taken_at": taken,
                "writes_target": writes,
                "query": q,
            }
        )

    for q in current:
        consider(q, "current", None, None)
    for snap_id, taken, items in snapshots:
        for q in items:
            consider(q, "snapshot", snap_id, taken)
    found.sort(key=lambda c: (not c["writes_target"], c["source"] != "current"))
    return found[:MAX_CANDIDATES]


class JoinSuggestion(TypedDict):
    tracking_id: int
    name: str
    #: a consulta já é versão deste acompanhamento
    already_version: bool
    #: write_target | same_tables
    reason: str


def suggest_join(
    store: TrackingStore,
    connection_id: int,
    sql: str,
    tables: list[TableRef],
    digest: str | None,
) -> JoinSuggestion | None:
    """O acompanhamento ao qual a consulta parece uma versão nova (mesma tabela de destino ou as
    mesmas tabelas), para a aba Sessões oferecer juntar."""
    target = write_target(sql)
    names = _names(tables)
    best: JoinSuggestion | None = None
    for tracking in store.for_connection(connection_id):
        versions = store.versions(tracking["id"])
        if digest and any(v["digest"] == digest for v in versions):
            return _join(tracking, True, "digest")
        current = next((v for v in reversed(versions) if v["role"] == "current"), None)
        if current is None or best is not None:
            continue
        if same_target(target, write_target(current["sql"])):
            best = _join(tracking, False, "write_target")
        elif names and names == _names(current["tables"]):
            best = _join(tracking, False, "same_tables")
    return best


def _join(tracking: Tracking, already: bool, reason: str) -> JoinSuggestion:
    return {
        "tracking_id": tracking["id"],
        "name": tracking["name"],
        "already_version": already,
        "reason": reason,
    }
