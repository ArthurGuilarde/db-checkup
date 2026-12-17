"""Histórico de ações: tudo o que o usuário fez no app que mexe no banco ou na configuração.

A tabela `intervention_log` nasceu para as intervenções e depois passou a cobrir todos
os tipos de ação (`kind`): intervenções, comandos Executar dos achados, edições na grade, escritas
do editor SQL, mudanças do modo seguro e de configuração. Cada linha guarda quando, a conexão, o
comando exato (ou a descrição, nas ações que não são SQL), o resultado ou o erro e a duração.

Senhas e valores de campos sensíveis nunca entram: `redact` troca esses valores por `***` antes de
gravar.
"""

from __future__ import annotations

import datetime as dt
import re
import sqlite3
from typing import NotRequired, TypedDict

from dbcheckup.storage import Database

MAX_RESULT_CHARS = 2000
KINDS = ("intervention", "finding", "grid_edit", "editor_write", "safe_mode", "setting")
#: o que `interventions.log` sempre listou: o que mexeu no banco pelas intervenções do app
INTERVENTION_KINDS = ("intervention", "finding", "grid_edit")
MASK = "'***'"

_SECRET_NAME = r"(?:pass(?:word|wd)?|senha|secret|token|api[_-]?key|hash|credential)\w*"
_VALUE = r"""'(?:[^']|'')*'|"[^"]*"|[^\s,;)]+"""
_REDACTIONS: tuple[re.Pattern[str], ...] = (
    # coluna sensível recebendo um valor: SET senha = 'x', password_hash = 'x'
    re.compile(rf"""(?i)(\b{_SECRET_NAME}["`]?\s*=\s*)({_VALUE})"""),
    # CREATE/ALTER USER ... IDENTIFIED [WITH plugin] BY 'x'
    re.compile(r"(?i)(\bIDENTIFIED\s+(?:WITH\s+\w+\s+)?BY\s+)('(?:[^']|'')*')"),
    # CREATE/ALTER ROLE ... PASSWORD 'x'  e  SET PASSWORD = 'x'
    re.compile(r"(?i)(\bPASSWORD\s*(?:=\s*)?)('(?:[^']|'')*')"),
)


def redact(text: str) -> str:
    """Troca por `'***'` senhas e valores de campos sensíveis que apareçam no texto."""
    for pattern in _REDACTIONS:
        text = pattern.sub(lambda m: f"{m.group(1)}{MASK}", text)
    return text


def kind_of(intervention_id: str) -> str:
    """Tipo da ação, a partir do identificador que cada origem já usa."""
    for prefix, kind in (
        ("finding:", "finding"),
        ("editor:grid", "grid_edit"),
        ("editor:sql", "editor_write"),
        ("safe_mode:", "safe_mode"),
        ("setting:", "setting"),
    ):
        if intervention_id.startswith(prefix):
            return kind
    return "intervention"


class LogEntry(TypedDict):
    id: int
    executed_at: str
    connection_id: int | None
    connection_name: str
    intervention_id: str
    kind: str
    sql: str
    status: str  # ok | error
    result: str
    duration_ms: int | None


class NewLogEntry(TypedDict):
    connection_id: int | None
    connection_name: str
    intervention_id: str
    sql: str
    status: str  # ok | error
    result: str
    kind: NotRequired[str]
    duration_ms: NotRequired[int | None]


class InterventionLog:
    def __init__(self, db: Database) -> None:
        self.db = db

    def record(self, new: NewLogEntry, at: dt.datetime | None = None) -> LogEntry:
        when = (at or dt.datetime.now(dt.UTC)).astimezone(dt.UTC).isoformat(timespec="seconds")
        kind = new.get("kind") or kind_of(new["intervention_id"])
        with self.db.transaction() as conn:
            cursor = conn.execute(
                "INSERT INTO intervention_log (executed_at, connection_id, connection_name, "
                "intervention_id, kind, sql, status, result, duration_ms) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    when,
                    new["connection_id"],
                    new["connection_name"],
                    new["intervention_id"],
                    kind,
                    redact(new["sql"]),
                    new["status"],
                    redact(new["result"])[:MAX_RESULT_CHARS],
                    new.get("duration_ms"),
                ),
            )
            new_id = int(cursor.lastrowid or 0)
        return self.get(new_id)

    def get(self, entry_id: int) -> LogEntry:
        row = self.db.query("SELECT * FROM intervention_log WHERE id = ?", (entry_id,))[0]
        return _entry(row)

    def recent(
        self,
        connection_id: int | None = None,
        limit: int = 100,
        kind: str | None = None,
        kinds: tuple[str, ...] | None = None,
    ) -> list[LogEntry]:
        where, args = self._filters(connection_id, kind, kinds)
        rows = self.db.query(
            f"SELECT * FROM intervention_log{where} ORDER BY id DESC LIMIT ?", (*args, limit)
        )
        return [_entry(r) for r in rows]

    def count(self, connection_id: int | None = None, kind: str | None = None) -> int:
        where, args = self._filters(connection_id, kind)
        rows = self.db.query(f"SELECT COUNT(*) AS n FROM intervention_log{where}", args)
        return int(rows[0]["n"])

    def prune(self, keep_days: int, now: dt.datetime | None = None) -> int:
        """Apaga o que passou da retenção. Devolve quantas linhas saíram."""
        cutoff = ((now or dt.datetime.now(dt.UTC)) - dt.timedelta(days=keep_days)).isoformat(
            timespec="seconds"
        )
        with self.db.transaction() as conn:
            return conn.execute(
                "DELETE FROM intervention_log WHERE executed_at < ?", (cutoff,)
            ).rowcount

    @staticmethod
    def _filters(
        connection_id: int | None, kind: str | None, kinds: tuple[str, ...] | None = None
    ) -> tuple[str, tuple[object, ...]]:
        clauses: list[str] = []
        args: list[object] = []
        if kinds is not None:
            clauses.append(f"kind IN ({', '.join('?' for _ in kinds)})")
            args.extend(kinds)
        if connection_id is not None:
            clauses.append("connection_id = ?")
            args.append(connection_id)
        if kind is not None:
            clauses.append("kind = ?")
            args.append(kind)
        return (" WHERE " + " AND ".join(clauses) if clauses else ""), tuple(args)


def _entry(r: sqlite3.Row) -> LogEntry:
    return {
        "id": int(r["id"]),
        "executed_at": str(r["executed_at"]),
        "connection_id": r["connection_id"],
        "connection_name": str(r["connection_name"]),
        "intervention_id": str(r["intervention_id"]),
        "kind": str(r["kind"]),
        "sql": str(r["sql"]),
        "status": str(r["status"]),
        "result": str(r["result"]),
        "duration_ms": None if r["duration_ms"] is None else int(r["duration_ms"]),
    }
