"""Consulta do rastro de auditoria: quem fez o quê, quando e de onde.

Lê dois lugares, sempre em sessão somente leitura (ADR-008) e sem guardar cópia:

- a tabela de trilha criada pela implantação (`dbcheckup_audit.tb_auditoria`);
- os logs de acesso do servidor: conexões, desconexões e falhas de login.

Horários da consulta entram e saem em America/Sao_Paulo, com milissegundos; a trilha guarda UTC.
"""

from __future__ import annotations

import csv
import datetime as dt
import io
import json
from collections.abc import Iterable, Mapping
from typing import Any, Literal, TypedDict
from zoneinfo import ZoneInfo

from dbcheckup.accesslog import AccessEntry, AccessLog, read_access_log
from dbcheckup.audit.rollout import AUDIT_SCHEMA, AUDIT_TABLE
from dbcheckup.dbaccess import DbAccessError, Session

ZONE = ZoneInfo("America/Sao_Paulo")
ZONE_NAME = "America/Sao_Paulo"
DEFAULT_LIMIT = 200
MAX_LIMIT = 1000
TRAIL_ACTIONS = ("INSERT", "UPDATE", "DELETE")
LOG_ACTIONS = ("connect", "disconnect", "auth_failed")
RESULT_OK = "ok"
MS_TAIL_US = 999

Source = Literal["trail", "log"]
CSV_COLUMNS = (
    "at",
    "source",
    "user",
    "host",
    "application",
    "object",
    "action",
    "result",
    "rows",
    "before",
    "after",
)


class TrailQuery(TypedDict, total=False):
    #: pedaço do nome do usuário (sem diferenciar maiúsculas)
    user: str
    #: "2026-12-17T14:30:00.123" em America/Sao_Paulo (ou com fuso explícito)
    start: str
    end: str
    #: pedaço de "schema.tabela"
    object: str
    #: INSERT | UPDATE | DELETE | connect | disconnect | auth_failed
    action: str
    #: "ok" ou "error" (qualquer resultado diferente de ok)
    result: str
    #: "all" (padrão), "trail" (só a tabela) ou "log" (só os logs do servidor)
    source: str
    limit: int


class TrailEvent(TypedDict):
    key: str
    source: Source
    #: ISO 8601 em UTC, com milissegundos
    at: str
    #: o mesmo instante em America/Sao_Paulo ("2026-12-17 14:30:00.123")
    at_local: str
    user: str
    host: str
    application: str
    schema: str
    table: str
    object: str
    action: str
    result: str
    rows: int | None
    before: dict[str, Any] | None
    after: dict[str, Any] | None
    #: colunas cujo valor mudou entre antes e depois (UPDATE)
    changed: list[str]


class LogStatus(TypedDict):
    enabled: bool
    readable: bool
    reason: str | None


class TrailResult(TypedDict):
    trail_exists: bool
    #: por que a tabela não pôde ser lida (permissão, erro do banco); None se leu ou não existe
    trail_error: str | None
    events: list[TrailEvent]
    truncated: bool
    limit: int
    log: LogStatus | None
    zone: str


class QueryError(ValueError):
    """Filtro inválido (a ponte devolve invalid_params)."""


def parse_moment(text: str) -> dt.datetime:
    """Texto do filtro -> instante em UTC. Sem fuso, vale America/Sao_Paulo."""
    try:
        moment = dt.datetime.fromisoformat(text.strip())
    except ValueError:
        raise QueryError(f"data/hora inválida: {text!r}") from None
    if moment.tzinfo is None:
        moment = moment.replace(tzinfo=ZONE)
    return moment.astimezone(dt.UTC)


def _iso(moment: dt.datetime) -> str:
    return moment.astimezone(dt.UTC).isoformat(timespec="milliseconds")


def _local(moment: dt.datetime) -> str:
    return moment.astimezone(ZONE).strftime("%Y-%m-%d %H:%M:%S.%f")[:-3]


def _as_utc(value: Any) -> dt.datetime:
    """Horário lido da trilha: o PostgreSQL devolve com fuso; o MySQL guarda UTC sem fuso."""
    if isinstance(value, dt.datetime):
        return value.replace(tzinfo=dt.UTC) if value.tzinfo is None else value.astimezone(dt.UTC)
    return dt.datetime.fromisoformat(str(value)).replace(tzinfo=dt.UTC)


def _like(text: str) -> str:
    escaped = text.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
    return f"%{escaped}%"


def _limit(query: Mapping[str, Any]) -> int:
    raw = query.get("limit", DEFAULT_LIMIT)
    if isinstance(raw, bool) or not isinstance(raw, int) or raw < 1:
        raise QueryError("limit precisa ser um inteiro maior que zero")
    return min(raw, MAX_LIMIT)


def _text(query: Mapping[str, Any], name: str) -> str:
    value = query.get(name, "")
    if not isinstance(value, str):
        raise QueryError(f"{name} precisa ser um texto")
    return value.strip()


def validate(query: Mapping[str, Any]) -> dict[str, Any]:
    """Filtro limpo e conferido; levanta QueryError se algo não serve."""
    clean: dict[str, Any] = {name: _text(query, name) for name in ("user", "object")}
    action = _text(query, "action")
    if action and action not in (*TRAIL_ACTIONS, *LOG_ACTIONS):
        raise QueryError(f"ação desconhecida: {action!r}")
    result = _text(query, "result")
    if result and result not in (RESULT_OK, "error"):
        raise QueryError("result precisa ser ok ou error")
    source = _text(query, "source") or "all"
    if source not in ("all", "trail", "log"):
        raise QueryError("source precisa ser all, trail ou log")
    clean.update({"action": action, "result": result, "source": source, "limit": _limit(query)})
    for name in ("start", "end"):
        text = _text(query, name)
        clean[name] = parse_moment(text) if text else None
    if clean["end"]:
        # a tela mostra milissegundos, a trilha do PostgreSQL guarda microssegundos: o fim do
        # período vale até o último microssegundo daquele milissegundo
        clean["end"] += dt.timedelta(microseconds=MS_TAIL_US)
    if clean["start"] and clean["end"] and clean["start"] > clean["end"]:
        raise QueryError("o início do período é depois do fim")
    return clean


# --- tabela de trilha ------------------------------------------------------------------------


def _exists(session: Session) -> bool:
    sql = (
        "SELECT COUNT(*) FROM information_schema.tables WHERE table_schema = %s AND table_name = %s"
    )
    return bool(session.fetch_all(sql, (AUDIT_SCHEMA, AUDIT_TABLE))[0][0])


def _json(value: Any) -> dict[str, Any] | None:
    if value is None:
        return None
    if isinstance(value, bytes | bytearray):
        value = value.decode("utf-8", "replace")
    if isinstance(value, str):
        try:
            value = json.loads(value)
        except ValueError:
            return {"valor": value}
    return value if isinstance(value, dict) else {"valor": value}


def _changed(before: dict[str, Any] | None, after: dict[str, Any] | None) -> list[str]:
    if before is None or after is None:
        return []
    return [k for k in after if k in before and before[k] != after[k]]


def _where(engine: str, q: Mapping[str, Any]) -> tuple[str, list[Any]]:
    mysql = engine == "mysql"
    clauses: list[str] = []
    params: list[Any] = []
    if q["user"]:
        clauses.append("LOWER(nm_usuario) LIKE LOWER(%s)")
        params.append(_like(q["user"]))
    if q["object"]:
        concat = "CONCAT(nm_esquema, '.', nm_tabela)" if mysql else "nm_esquema || '.' || nm_tabela"
        clauses.append(f"LOWER({concat}) LIKE LOWER(%s)")
        params.append(_like(q["object"]))
    if q["action"]:
        clauses.append("tp_acao = %s")
        params.append(q["action"])
    if q["result"] == RESULT_OK:
        clauses.append("st_resultado = 'ok'")
    elif q["result"] == "error":
        clauses.append("st_resultado <> 'ok'")
    for name, op in (("start", ">="), ("end", "<=")):
        moment: dt.datetime | None = q[name]
        if moment is not None:
            clauses.append(f"dh_evento {op} %s")
            params.append(moment.replace(tzinfo=None) if mysql else moment)
    return (" WHERE " + " AND ".join(clauses)) if clauses else "", params


def _trail_events(rows: Iterable[tuple[Any, ...]]) -> list[TrailEvent]:
    events: list[TrailEvent] = []
    for row in rows:
        (rid, at, user, host, app, schema, table, action, before, after, result, count) = row
        moment = _as_utc(at)
        old, new = _json(before), _json(after)
        events.append(
            {
                "key": f"trail:{rid}",
                "source": "trail",
                "at": _iso(moment),
                "at_local": _local(moment),
                "user": str(user or ""),
                "host": str(host or ""),
                "application": str(app or ""),
                "schema": str(schema or ""),
                "table": str(table or ""),
                "object": f"{schema}.{table}",
                "action": str(action or ""),
                "result": str(result or ""),
                "rows": None if count is None else int(count),
                "before": old,
                "after": new,
                "changed": _changed(old, new),
            }
        )
    return events


def read_trail(
    session: Session, engine: str, q: Mapping[str, Any]
) -> tuple[list[TrailEvent], str | None]:
    """Eventos da tabela de trilha (do mais novo ao mais antigo) e o erro de leitura, se houve."""
    where, params = _where(engine, q)
    trail = f"{AUDIT_SCHEMA}.{AUDIT_TABLE}"
    cast_json = "" if engine == "mysql" else "::text"
    sql = (
        "SELECT id, dh_evento, nm_usuario, nm_host, nm_aplicacao, nm_esquema, nm_tabela, tp_acao, "
        f"vl_antes{cast_json}, vl_depois{cast_json}, st_resultado, qt_linhas FROM {trail}{where} "
        "ORDER BY dh_evento DESC, id DESC LIMIT %s"
    )
    try:
        rows = session.fetch_all(sql, (*params, q["limit"] + 1))
    except DbAccessError as exc:
        return [], exc.detail or exc.message
    return _trail_events(rows), None


# --- logs do servidor ------------------------------------------------------------------------


def _log_events(entries: Iterable[AccessEntry], q: Mapping[str, Any]) -> list[TrailEvent]:
    events: list[TrailEvent] = []
    for number, entry in enumerate(entries):
        try:
            moment = _as_utc(entry["at"])
        except ValueError:
            continue  # horário sem fuso conhecido: não dá para situar no período
        action = entry["event"]
        result = "error" if action == "auth_failed" else RESULT_OK
        if q["action"] and q["action"] != action:
            continue
        if q["result"] and q["result"] != result:
            continue
        if q["user"] and q["user"].lower() not in entry["user"].lower():
            continue
        if q["start"] and moment < q["start"]:
            continue
        if q["end"] and moment > q["end"]:
            continue
        events.append(
            {
                "key": f"log:{number}:{entry['pid']}",
                "source": "log",
                "at": _iso(moment),
                "at_local": _local(moment),
                "user": entry["user"],
                "host": entry["client"],
                "application": entry["application"],
                "schema": "",
                "table": "",
                "object": entry["database"],
                "action": action,
                "result": result,
                "rows": None,
                "before": None,
                "after": None,
                "changed": [],
            }
        )
    return events


def _wants_trail(q: Mapping[str, Any]) -> bool:
    return q["source"] in ("all", "trail") and q["action"] not in LOG_ACTIONS


def _wants_log(q: Mapping[str, Any]) -> bool:
    # o log de acesso não tem tabela nem ação de linha: com esses filtros ele não entra
    return q["source"] in ("all", "log") and not q["object"] and q["action"] not in TRAIL_ACTIONS


def search(session: Session, engine: str, query: Mapping[str, Any]) -> TrailResult:
    """Busca na trilha e nos logs de acesso, junta e ordena do mais novo ao mais antigo."""
    q = validate(query)
    events: list[TrailEvent] = []
    trail_exists = False
    trail_error: str | None = None
    if _wants_trail(q):
        try:
            trail_exists = _exists(session)
        except DbAccessError as exc:
            trail_error = exc.detail or exc.message
        if trail_exists:
            found, trail_error = read_trail(session, engine, q)
            events.extend(found)
    log_status: LogStatus | None = None
    if _wants_log(q):
        log: AccessLog = read_access_log(session)
        log_status = {
            "enabled": log["enabled"],
            "readable": log["readable"],
            "reason": log["reason"],
        }
        events.extend(_log_events(log["entries"], q))
    events.sort(key=lambda e: (e["at"], e["key"]), reverse=True)
    truncated = len(events) > q["limit"]
    return {
        "trail_exists": trail_exists,
        "trail_error": trail_error,
        "events": events[: q["limit"]],
        "truncated": truncated,
        "limit": q["limit"],
        "log": log_status,
        "zone": ZONE_NAME,
    }


def to_csv(events: Iterable[Mapping[str, Any]]) -> str:
    """CSV (UTF-8 com BOM, para o Excel) dos eventos exibidos; horário em America/Sao_Paulo."""
    out = io.StringIO()
    writer = csv.writer(out, lineterminator="\n")
    writer.writerow(CSV_COLUMNS)
    for event in events:
        before, after = event.get("before"), event.get("after")
        writer.writerow(
            [
                event.get("at_local", ""),
                event.get("source", ""),
                event.get("user", ""),
                event.get("host", ""),
                event.get("application", ""),
                event.get("object", ""),
                event.get("action", ""),
                event.get("result", ""),
                "" if event.get("rows") is None else event["rows"],
                "" if before is None else json.dumps(before, ensure_ascii=False, default=str),
                "" if after is None else json.dumps(after, ensure_ascii=False, default=str),
            ]
        )
    return "\ufeff" + out.getvalue()


def filename(now: dt.datetime) -> str:
    return f"rastro-auditoria-{now.astimezone(ZONE):%Y%m%d-%H%M%S}.csv"


__all__ = [
    "CSV_COLUMNS",
    "DEFAULT_LIMIT",
    "MAX_LIMIT",
    "QueryError",
    "TrailEvent",
    "TrailQuery",
    "TrailResult",
    "filename",
    "parse_moment",
    "search",
    "to_csv",
    "validate",
]
