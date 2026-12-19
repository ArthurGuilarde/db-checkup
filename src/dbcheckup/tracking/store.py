"""Acompanhamentos, versões, sugestões e execuções no banco local.

Só contagens, tempos e texto normalizado: nunca valores de parâmetros nem dados das linhas.
"""

from __future__ import annotations

import datetime as dt
import json
import sqlite3
from collections.abc import Sequence
from typing import Literal, TypedDict

from dbcheckup.queries.reader import TableRef
from dbcheckup.storage import Database
from dbcheckup.tracking.textnorm import strip_values

MAX_NAME_CHARS = 80
MAX_SNIPPET_CHARS = 200
MAX_SQL_CHARS = 20_000
MAX_EXECUTIONS = 5000
#: folga para casar uma execução do servidor com a mesma vista antes pelo histórico de sessões (s)
HISTORY_MERGE_SLACK_S = 10


def _max_or_none(a: object, b: object) -> int | None:
    values = [int(v) for v in (a, b) if isinstance(v, int)]
    return max(values) if values else None


Mode = Literal["digest", "text"]
Origin = Literal["execution", "batch", "history"]


class TrackingError(ValueError):
    """Dados inválidos ao criar ou mudar um acompanhamento."""

    def __init__(self, message: str, code: str = "invalid_params") -> None:
        super().__init__(message)
        self.code = code


class VersionInput(TypedDict, total=False):
    """O que se sabe de uma consulta ao virar versão (vem da aba Consultas ou de um snapshot)."""

    key: str
    digest: str | None
    schema: str
    sql: str
    #: exemplo com valores de verdade (MySQL): só o texto sem valores é guardado
    sample_sql: str | None
    tables: list[TableRef]
    calls: int
    mean_ms: float
    max_ms: float
    rows_read: int
    first_seen: str | None
    last_seen: str | None


class Tracking(TypedDict):
    id: int
    connection_id: int
    name: str
    mode: str
    snippet: str
    active: bool
    created_at: str


class Version(TypedDict):
    id: int
    tracking_id: int
    number: int
    key: str
    digest: str | None
    schema: str
    sql: str
    example: str | None
    tables: list[TableRef]
    role: str
    first_seen: str | None
    last_seen: str | None
    base_executions: int
    base_mean_ms: float
    base_max_ms: float
    base_rows_read: int


class Suggestion(TypedDict):
    id: int
    tracking_id: int
    digest: str
    key: str
    schema: str
    sql: str
    tables: list[TableRef]
    calls: int
    mean_ms: float
    max_ms: float
    rows_read: int
    status: str
    seen_at: str


class Execution(TypedDict):
    id: int
    version_id: int
    version_number: int
    started_at: str
    ended_at: str
    duration_ms: float
    rows_read: int | None
    rows_sent: int | None
    rows_affected: int | None
    rows_locked: int | None
    tables_locked: int | None
    session_pid: int | None
    origin: str
    batch_count: int


class NewExecution(TypedDict, total=False):
    version_id: int
    started_at: dt.datetime
    ended_at: dt.datetime
    duration_ms: float
    rows_read: int | None
    rows_sent: int | None
    rows_affected: int | None
    rows_locked: int | None
    tables_locked: int | None
    session_pid: int | None
    origin: str
    batch_count: int
    source_key: str


class ActiveTracking(TypedDict):
    tracking: Tracking
    versions: list[Version]


def iso(moment: dt.datetime) -> str:
    return moment.astimezone(dt.UTC).isoformat(timespec="seconds")


def _tables(raw: str) -> list[TableRef]:
    try:
        data = json.loads(raw)
    except ValueError:
        return []
    return [{"schema": str(t.get("schema", "")), "name": str(t.get("name", ""))} for t in data]


def _tracking(r: sqlite3.Row) -> Tracking:
    return {
        "id": int(r["id"]),
        "connection_id": int(r["connection_id"]),
        "name": r["name"],
        "mode": r["mode"],
        "snippet": r["snippet"],
        "active": bool(r["active"]),
        "created_at": r["created_at"],
    }


def _version(r: sqlite3.Row) -> Version:
    return {
        "id": int(r["id"]),
        "tracking_id": int(r["tracking_id"]),
        "number": int(r["number"]),
        "key": r["query_key"],
        "digest": r["digest"],
        "schema": r["schema_name"],
        "sql": r["sql_text"],
        "example": r["example"],
        "tables": _tables(r["tables"]),
        "role": r["role"],
        "first_seen": r["first_seen"],
        "last_seen": r["last_seen"],
        "base_executions": int(r["base_executions"]),
        "base_mean_ms": float(r["base_mean_ms"]),
        "base_max_ms": float(r["base_max_ms"]),
        "base_rows_read": int(r["base_rows_read"]),
    }


def _suggestion(r: sqlite3.Row) -> Suggestion:
    return {
        "id": int(r["id"]),
        "tracking_id": int(r["tracking_id"]),
        "digest": r["digest"],
        "key": r["query_key"],
        "schema": r["schema_name"],
        "sql": r["sql_text"],
        "tables": _tables(r["tables"]),
        "calls": int(r["calls"]),
        "mean_ms": float(r["mean_ms"]),
        "max_ms": float(r["max_ms"]),
        "rows_read": int(r["rows_read"]),
        "status": r["status"],
        "seen_at": r["seen_at"],
    }


def _opt(value: object) -> int | None:
    return None if value is None else int(str(value))


def _roles(count: int) -> list[str]:
    """Papel de cada versão por ordem de número: a última é a atual, a anterior a ela, o resto
    antigas."""
    roles = ["older"] * count
    if count >= 1:
        roles[-1] = "current"
    if count >= 2:  # noqa: PLR2004
        roles[-2] = "previous"
    return roles


class TrackingStore:
    def __init__(self, database: Database) -> None:
        self.db = database

    # --- acompanhamentos ---------------------------------------------------------------------

    def create(  # noqa: PLR0913
        self,
        connection_id: int,
        name: str,
        current: VersionInput,
        *,
        previous: VersionInput | None = None,
        mode: str = "digest",
        snippet: str = "",
        now: dt.datetime | None = None,
    ) -> int:
        clean = self._clean_name(name)
        if mode not in ("digest", "text"):
            raise TrackingError("mode precisa ser digest ou text.")
        text = snippet.strip()[:MAX_SNIPPET_CHARS]
        if mode == "text" and not text:
            raise TrackingError("Informe o trecho do texto que identifica a consulta.")
        when = iso(now or dt.datetime.now(dt.UTC))
        try:
            with self.db.transaction() as conn:
                cur = conn.execute(
                    "INSERT INTO trackings (connection_id, name, mode, snippet, active, "
                    "created_at) VALUES (?, ?, ?, ?, 1, ?)",
                    (connection_id, clean, mode, text, when),
                )
                tracking_id = int(cur.lastrowid or 0)
                if previous is not None:
                    self._insert_version(conn, tracking_id, previous, when)
                self._insert_version(conn, tracking_id, current, when)
                self._refresh_roles(conn, tracking_id)
        except sqlite3.IntegrityError as exc:
            if "UNIQUE" in str(exc):
                raise TrackingError("Já existe um acompanhamento com esse nome.") from None
            raise
        return tracking_id

    @staticmethod
    def _clean_name(name: str) -> str:
        clean = name.strip()
        if not clean:
            raise TrackingError("Dê um nome ao acompanhamento.")
        if len(clean) > MAX_NAME_CHARS:
            raise TrackingError(f"O nome vai até {MAX_NAME_CHARS} caracteres.")
        return clean

    def rename(self, tracking_id: int, name: str) -> None:
        clean = self._clean_name(name)
        try:
            with self.db.transaction() as conn:
                cur = conn.execute(
                    "UPDATE trackings SET name = ? WHERE id = ?", (clean, tracking_id)
                )
        except sqlite3.IntegrityError:
            raise TrackingError("Já existe um acompanhamento com esse nome.") from None
        if cur.rowcount == 0:
            raise TrackingError("Esse acompanhamento não existe mais.", "tracking_not_found")

    def set_active(self, tracking_id: int, active: bool) -> None:
        with self.db.transaction() as conn:
            cur = conn.execute(
                "UPDATE trackings SET active = ? WHERE id = ?", (1 if active else 0, tracking_id)
            )
        if cur.rowcount == 0:
            raise TrackingError("Esse acompanhamento não existe mais.", "tracking_not_found")

    def delete(self, tracking_id: int) -> bool:
        with self.db.transaction() as conn:
            return conn.execute("DELETE FROM trackings WHERE id = ?", (tracking_id,)).rowcount > 0

    def get(self, tracking_id: int) -> Tracking | None:
        rows = self.db.query("SELECT * FROM trackings WHERE id = ?", (tracking_id,))
        return _tracking(rows[0]) if rows else None

    def for_connection(self, connection_id: int) -> list[Tracking]:
        rows = self.db.query(
            "SELECT * FROM trackings WHERE connection_id = ? ORDER BY created_at DESC, id DESC",
            (connection_id,),
        )
        return [_tracking(r) for r in rows]

    def active(self, connection_id: int) -> list[ActiveTracking]:
        """Acompanhamentos ligados da conexão com as versões, para a coleta."""
        out: list[ActiveTracking] = []
        for tracking in self.for_connection(connection_id):
            if tracking["active"]:
                out.append({"tracking": tracking, "versions": self.versions(tracking["id"])})
        return out

    def has_active(self, connection_id: int) -> bool:
        rows = self.db.query(
            "SELECT 1 FROM trackings WHERE connection_id = ? AND active = 1 LIMIT 1",
            (connection_id,),
        )
        return bool(rows)

    # --- versões -----------------------------------------------------------------------------

    @staticmethod
    def _insert_version(
        conn: sqlite3.Connection, tracking_id: int, v: VersionInput, when: str
    ) -> int:
        sql = (v.get("sql") or "").strip()
        if not sql:
            raise TrackingError("A consulta precisa ter o texto normalizado.")
        sample = v.get("sample_sql")
        example = strip_values(sample)[:MAX_SQL_CHARS] if sample else None
        number = int(
            conn.execute(
                "SELECT coalesce(max(number), 0) + 1 FROM tracking_versions WHERE tracking_id = ?",
                (tracking_id,),
            ).fetchone()[0]
        )
        cur = conn.execute(
            "INSERT INTO tracking_versions (tracking_id, number, query_key, digest, schema_name, "
            "sql_text, example, tables, role, first_seen, last_seen, base_executions, "
            "base_mean_ms, base_max_ms, base_rows_read) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?, 'current', ?, ?, ?, ?, ?, ?)",
            (
                tracking_id,
                number,
                v.get("key") or "",
                v.get("digest") or None,
                v.get("schema") or "",
                sql[:MAX_SQL_CHARS],
                example,
                json.dumps(v.get("tables") or []),
                v.get("first_seen") or when,
                v.get("last_seen"),
                max(0, int(v.get("calls") or 0)),
                float(v.get("mean_ms") or 0),
                float(v.get("max_ms") or 0),
                max(0, int(v.get("rows_read") or 0)),
            ),
        )
        return int(cur.lastrowid or 0)

    @staticmethod
    def _refresh_roles(conn: sqlite3.Connection, tracking_id: int) -> None:
        ids = [
            int(r[0])
            for r in conn.execute(
                "SELECT id FROM tracking_versions WHERE tracking_id = ? ORDER BY number",
                (tracking_id,),
            ).fetchall()
        ]
        for version_id, role in zip(ids, _roles(len(ids)), strict=True):
            conn.execute("UPDATE tracking_versions SET role = ? WHERE id = ?", (role, version_id))

    def add_version(
        self, tracking_id: int, v: VersionInput, now: dt.datetime | None = None
    ) -> Version:
        """Acrescenta uma versão nova: ela vira a atual e a atual vira a anterior."""
        if self.get(tracking_id) is None:
            raise TrackingError("Esse acompanhamento não existe mais.", "tracking_not_found")
        when = iso(now or dt.datetime.now(dt.UTC))
        digest = v.get("digest")
        if digest and any(x["digest"] == digest for x in self.versions(tracking_id)):
            raise TrackingError("Essa consulta já é uma versão deste acompanhamento.")
        with self.db.transaction() as conn:
            version_id = self._insert_version(conn, tracking_id, v, when)
            self._refresh_roles(conn, tracking_id)
        found = self.version(version_id)
        assert found is not None
        return found

    def remove_version(self, tracking_id: int, version_id: int) -> None:
        versions = self.versions(tracking_id)
        if not any(v["id"] == version_id for v in versions):
            raise TrackingError("Essa versão não existe mais.", "version_not_found")
        if len(versions) <= 1:
            raise TrackingError("O acompanhamento precisa de ao menos uma versão.")
        with self.db.transaction() as conn:
            conn.execute("DELETE FROM tracking_versions WHERE id = ?", (version_id,))
            self._refresh_roles(conn, tracking_id)

    def versions(self, tracking_id: int) -> list[Version]:
        rows = self.db.query(
            "SELECT * FROM tracking_versions WHERE tracking_id = ? ORDER BY number", (tracking_id,)
        )
        return [_version(r) for r in rows]

    def version(self, version_id: int) -> Version | None:
        rows = self.db.query("SELECT * FROM tracking_versions WHERE id = ?", (version_id,))
        return _version(rows[0]) if rows else None

    def touch_version(self, version_id: int, seen_at: dt.datetime) -> None:
        with self.db.transaction() as conn:
            conn.execute(
                "UPDATE tracking_versions SET last_seen = ?, "
                "first_seen = coalesce(first_seen, ?) WHERE id = ? "
                "AND (last_seen IS NULL OR last_seen < ?)",
                (iso(seen_at), iso(seen_at), version_id, iso(seen_at)),
            )

    # --- sugestões ---------------------------------------------------------------------------

    def known_digests(self, tracking_id: int) -> set[str]:
        """Digests que já são versão ou já viraram sugestão (aceita, ignorada ou pendente)."""
        rows = self.db.query(
            "SELECT digest FROM tracking_versions WHERE tracking_id = ? AND digest IS NOT NULL "
            "UNION SELECT digest FROM tracking_suggestions WHERE tracking_id = ?",
            (tracking_id, tracking_id),
        )
        return {r[0] for r in rows}

    def add_suggestion(
        self, tracking_id: int, v: VersionInput, now: dt.datetime | None = None
    ) -> bool:
        """Grava uma sugestão de versão nova (uma por digest). Devolve se era nova."""
        digest = v.get("digest")
        if not digest:
            return False
        with self.db.transaction() as conn:
            cur = conn.execute(
                "INSERT OR IGNORE INTO tracking_suggestions (tracking_id, digest, query_key, "
                "schema_name, sql_text, tables, calls, mean_ms, max_ms, rows_read, status, "
                "seen_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'pending', ?)",
                (
                    tracking_id,
                    digest,
                    v.get("key") or "",
                    v.get("schema") or "",
                    (v.get("sql") or "")[:MAX_SQL_CHARS],
                    json.dumps(v.get("tables") or []),
                    int(v.get("calls") or 0),
                    float(v.get("mean_ms") or 0),
                    float(v.get("max_ms") or 0),
                    int(v.get("rows_read") or 0),
                    iso(now or dt.datetime.now(dt.UTC)),
                ),
            )
        return cur.rowcount > 0

    def suggestions(self, tracking_id: int, status: str = "pending") -> list[Suggestion]:
        rows = self.db.query(
            "SELECT * FROM tracking_suggestions WHERE tracking_id = ? AND status = ? "
            "ORDER BY seen_at DESC, id DESC",
            (tracking_id, status),
        )
        return [_suggestion(r) for r in rows]

    def suggestion(self, suggestion_id: int) -> Suggestion | None:
        rows = self.db.query("SELECT * FROM tracking_suggestions WHERE id = ?", (suggestion_id,))
        return _suggestion(rows[0]) if rows else None

    def set_suggestion_status(self, suggestion_id: int, status: str) -> None:
        with self.db.transaction() as conn:
            conn.execute(
                "UPDATE tracking_suggestions SET status = ? WHERE id = ?", (status, suggestion_id)
            )

    # --- execuções ---------------------------------------------------------------------------

    def record_executions(
        self, connection_id: int, tracking_id: int, items: Sequence[NewExecution]
    ) -> list[bool]:
        """Grava as execuções; a que já existe (mesma versão e `source_key`) é ignorada.

        Devolve, para cada item, se era nova."""
        fresh: list[bool] = []
        if not items:
            return fresh
        with self.db.transaction() as conn:
            for e in items:
                if self._merge_into_history(conn, e):
                    fresh.append(True)
                    continue
                cur = conn.execute(
                    "INSERT OR IGNORE INTO tracking_executions (connection_id, tracking_id, "
                    "version_id, started_at, ended_at, duration_ms, rows_read, rows_sent, "
                    "rows_affected, rows_locked, tables_locked, session_pid, origin, batch_count, "
                    "source_key) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                    (
                        connection_id,
                        tracking_id,
                        e["version_id"],
                        iso(e["started_at"]),
                        iso(e["ended_at"]),
                        round(float(e["duration_ms"]), 3),
                        e.get("rows_read"),
                        e.get("rows_sent"),
                        e.get("rows_affected"),
                        e.get("rows_locked"),
                        e.get("tables_locked"),
                        e.get("session_pid"),
                        e.get("origin", "execution"),
                        max(1, int(e.get("batch_count", 1))),
                        e["source_key"],
                    ),
                )
                fresh.append(cur.rowcount > 0)
        return fresh

    @staticmethod
    def _merge_into_history(conn: sqlite3.Connection, e: NewExecution) -> bool:
        """A execução que o servidor contou já entrou pelo histórico de sessões: completa aquela.

        O histórico de sessões só vê a execução de tempos em tempos (duração aproximada, sem linhas
        lidas); a do servidor é exata. Em vez de contar duas vezes, a linha do histórico recebe os
        números exatos e fica com o maior pico de travas visto.
        """
        if e.get("origin", "execution") != "execution" or int(e.get("batch_count", 1)) != 1:
            return False
        slack = dt.timedelta(seconds=HISTORY_MERGE_SLACK_S)
        row = conn.execute(
            "SELECT id, rows_locked, tables_locked, session_pid FROM tracking_executions "
            "WHERE version_id = ? AND origin = 'history' AND started_at <= ? AND ended_at >= ? "
            "ORDER BY ABS(julianday(started_at) - julianday(?)) LIMIT 1",
            (
                e["version_id"],
                iso(e["ended_at"] + slack),
                iso(e["started_at"] - slack),
                iso(e["started_at"]),
            ),
        ).fetchone()
        if row is None:
            return False
        conn.execute(
            "UPDATE tracking_executions SET started_at = ?, ended_at = ?, duration_ms = ?, "
            "rows_read = ?, rows_sent = ?, rows_affected = ?, rows_locked = ?, tables_locked = ?, "
            "session_pid = ?, origin = 'execution', source_key = ? WHERE id = ?",
            (
                iso(e["started_at"]),
                iso(e["ended_at"]),
                round(float(e["duration_ms"]), 3),
                e.get("rows_read"),
                e.get("rows_sent"),
                e.get("rows_affected"),
                _max_or_none(row[1], e.get("rows_locked")),
                _max_or_none(row[2], e.get("tables_locked")),
                e.get("session_pid") if e.get("session_pid") is not None else row[3],
                e["source_key"],
                row[0],
            ),
        )
        return True

    def executions(
        self,
        tracking_id: int,
        *,
        since: dt.datetime | None = None,
        until: dt.datetime | None = None,
        limit: int = MAX_EXECUTIONS,
    ) -> tuple[list[Execution], bool]:
        """As execuções do período, da mais recente para a mais antiga, e se passou do limite."""
        sql = (
            "SELECT e.*, v.number AS version_number FROM tracking_executions e "
            "JOIN tracking_versions v ON v.id = e.version_id WHERE e.tracking_id = ?"
        )
        args: list[object] = [tracking_id]
        if since is not None:
            sql += " AND e.ended_at >= ?"
            args.append(iso(since))
        if until is not None:
            sql += " AND e.ended_at <= ?"
            args.append(iso(until))
        sql += " ORDER BY e.ended_at DESC, e.id DESC LIMIT ?"
        args.append(limit + 1)
        rows = self.db.query(sql, tuple(args))
        out: list[Execution] = [
            {
                "id": int(r["id"]),
                "version_id": int(r["version_id"]),
                "version_number": int(r["version_number"]),
                "started_at": r["started_at"],
                "ended_at": r["ended_at"],
                "duration_ms": float(r["duration_ms"]),
                "rows_read": _opt(r["rows_read"]),
                "rows_sent": _opt(r["rows_sent"]),
                "rows_affected": _opt(r["rows_affected"]),
                "rows_locked": _opt(r["rows_locked"]),
                "tables_locked": _opt(r["tables_locked"]),
                "session_pid": _opt(r["session_pid"]),
                "origin": r["origin"],
                "batch_count": int(r["batch_count"]),
            }
            for r in rows[:limit]
        ]
        return out, len(rows) > limit

    def all_executions(self, version_id: int) -> list[sqlite3.Row]:
        return self.db.query(
            "SELECT duration_ms, rows_read, rows_locked, tables_locked, batch_count, origin "
            "FROM tracking_executions WHERE version_id = ?",
            (version_id,),
        )

    def counts(self, tracking_id: int) -> dict[int, int]:
        """Quantas execuções cada versão tem (o lote conta as que soma)."""
        rows = self.db.query(
            "SELECT version_id, sum(batch_count) FROM tracking_executions WHERE tracking_id = ? "
            "GROUP BY version_id",
            (tracking_id,),
        )
        return {int(r[0]): int(r[1]) for r in rows}

    # --- guarda e tamanho ----------------------------------------------------------------------

    def purge(self, now: dt.datetime, retention_days: int) -> int:
        """Apaga as execuções mais velhas que o tempo de guarda do histórico."""
        limit = iso(now - dt.timedelta(days=retention_days))
        with self.db.transaction() as conn:
            return conn.execute(
                "DELETE FROM tracking_executions WHERE ended_at < ?", (limit,)
            ).rowcount

    def count(self, connection_id: int | None = None) -> int:
        if connection_id is None:
            return int(self.db.query("SELECT count(*) FROM tracking_executions")[0][0])
        return int(
            self.db.query(
                "SELECT count(*) FROM tracking_executions WHERE connection_id = ?",
                (connection_id,),
            )[0][0]
        )

    def enforce_limit(self, max_rows: int, trim_to: float = 0.9) -> int:
        """Passou de `max_rows`: apaga as mais antigas até sobrar 90% do limite."""
        total = self.count()
        if total <= max_rows:
            return 0
        excess = total - int(max_rows * trim_to)
        with self.db.transaction() as conn:
            return conn.execute(
                "DELETE FROM tracking_executions WHERE id IN "
                "(SELECT id FROM tracking_executions ORDER BY ended_at, id LIMIT ?)",
                (excess,),
            ).rowcount

    def clear_executions(self, connection_id: int | None = None) -> int:
        """Apaga as execuções de uma conexão (ou de todas); os acompanhamentos ficam."""
        with self.db.transaction() as conn:
            if connection_id is None:
                return conn.execute("DELETE FROM tracking_executions").rowcount
            return conn.execute(
                "DELETE FROM tracking_executions WHERE connection_id = ?", (connection_id,)
            ).rowcount
