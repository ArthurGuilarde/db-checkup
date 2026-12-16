"""Registro local de cada intervenção executada (tabela `intervention_log`)."""

from __future__ import annotations

import datetime as dt
import sqlite3
from typing import TypedDict

from dbcheckup.storage import Database

MAX_RESULT_CHARS = 2000


class LogEntry(TypedDict):
    id: int
    executed_at: str
    connection_id: int | None
    connection_name: str
    intervention_id: str
    sql: str
    status: str  # ok | error
    result: str


class NewLogEntry(TypedDict):
    connection_id: int
    connection_name: str
    intervention_id: str
    sql: str
    status: str  # ok | error
    result: str


class InterventionLog:
    def __init__(self, db: Database) -> None:
        self.db = db

    def record(self, new: NewLogEntry, at: dt.datetime | None = None) -> LogEntry:
        when = (at or dt.datetime.now(dt.UTC)).astimezone(dt.UTC).isoformat(timespec="seconds")
        with self.db.transaction() as conn:
            cursor = conn.execute(
                "INSERT INTO intervention_log (executed_at, connection_id, connection_name, "
                "intervention_id, sql, status, result) VALUES (?, ?, ?, ?, ?, ?, ?)",
                (
                    when,
                    new["connection_id"],
                    new["connection_name"],
                    new["intervention_id"],
                    new["sql"],
                    new["status"],
                    new["result"][:MAX_RESULT_CHARS],
                ),
            )
            new_id = int(cursor.lastrowid or 0)
        return self.get(new_id)

    def get(self, entry_id: int) -> LogEntry:
        row = self.db.query("SELECT * FROM intervention_log WHERE id = ?", (entry_id,))[0]
        return _entry(row)

    def recent(self, connection_id: int | None = None, limit: int = 100) -> list[LogEntry]:
        if connection_id is None:
            rows = self.db.query(
                "SELECT * FROM intervention_log ORDER BY id DESC LIMIT ?", (limit,)
            )
        else:
            rows = self.db.query(
                "SELECT * FROM intervention_log WHERE connection_id = ? ORDER BY id DESC LIMIT ?",
                (connection_id, limit),
            )
        return [_entry(r) for r in rows]


def _entry(r: sqlite3.Row) -> LogEntry:
    return {
        "id": int(r["id"]),
        "executed_at": str(r["executed_at"]),
        "connection_id": r["connection_id"],
        "connection_name": str(r["connection_name"]),
        "intervention_id": str(r["intervention_id"]),
        "sql": str(r["sql"]),
        "status": str(r["status"]),
        "result": str(r["result"]),
    }
