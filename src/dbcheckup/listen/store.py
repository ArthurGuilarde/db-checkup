"""Conjuntos de tabelas e eventos da escuta no banco local."""

from __future__ import annotations

import datetime as dt
import json
from typing import TypedDict

from dbcheckup.listen.io import IoDelta
from dbcheckup.listen.reading import ListenEvent
from dbcheckup.storage import Database

MAX_NAME_CHARS = 80
MAX_TABLES = 500
DEFAULT_EVENT_LIMIT = 2000
# ao passar do limite de linhas, apaga as mais velhas até sobrar esta fração
LIMIT_TRIM_TO = 0.9


class ListenSet(TypedDict):
    id: int
    connection_id: int
    name: str
    tables: list[str]
    created_at: str


class StoredIo(IoDelta):
    sampled_at: str


class IoTotal(TypedDict):
    table: str
    reads: int
    writes: int
    disk_reads: int


class EventCount(TypedDict):
    #: posição da janela: 0 começa em `since`
    bucket: int
    table: str
    kind: str
    count: int


class ActorCount(TypedDict):
    user: str
    application: str
    host: str
    access: int
    locks: int
    waits: int


class StoredEvent(ListenEvent):
    sampled_at: str


class ListenSetError(ValueError):
    """Nome ou tabelas inválidos ao salvar um conjunto."""


def _iso(moment: dt.datetime) -> str:
    return moment.astimezone(dt.UTC).isoformat(timespec="seconds")


class ListenStore:
    def __init__(self, database: Database) -> None:
        self.db = database

    # --- conjuntos ---------------------------------------------------------------------------

    def save_set(
        self,
        connection_id: int,
        name: str,
        tables: list[str],
        *,
        set_id: int | None = None,
        now: dt.datetime | None = None,
    ) -> ListenSet:
        """Cria o conjunto (ou troca nome e tabelas de `set_id`)."""
        clean = name.strip()
        if not clean:
            raise ListenSetError("Dê um nome ao conjunto.")
        if len(clean) > MAX_NAME_CHARS:
            raise ListenSetError(f"O nome vai até {MAX_NAME_CHARS} caracteres.")
        unique = list(dict.fromkeys(t.strip() for t in tables if t.strip()))
        if not unique:
            raise ListenSetError("Marque ao menos uma tabela.")
        if len(unique) > MAX_TABLES:
            raise ListenSetError(f"Um conjunto vai até {MAX_TABLES} tabelas.")
        payload = json.dumps(unique)
        created = _iso(now or dt.datetime.now(dt.UTC))
        try:
            with self.db.transaction() as conn:
                if set_id is None:
                    cur = conn.execute(
                        "INSERT INTO listen_sets (connection_id, name, tables, created_at) "
                        "VALUES (?, ?, ?, ?)",
                        (connection_id, clean, payload, created),
                    )
                    set_id = int(cur.lastrowid or 0)
                else:
                    cur = conn.execute(
                        "UPDATE listen_sets SET name = ?, tables = ? "
                        "WHERE id = ? AND connection_id = ?",
                        (clean, payload, set_id, connection_id),
                    )
                    if cur.rowcount == 0:
                        raise ListenSetError("Esse conjunto não existe mais.")
        except Exception as exc:
            if "UNIQUE" in str(exc):
                raise ListenSetError("Já existe um conjunto com esse nome.") from None
            raise
        found = self.get_set(set_id)
        assert found is not None
        return found

    def get_set(self, set_id: int) -> ListenSet | None:
        rows = self.db.query(
            "SELECT id, connection_id, name, tables, created_at FROM listen_sets WHERE id = ?",
            (set_id,),
        )
        return self._row(rows[0]) if rows else None

    def sets(self, connection_id: int) -> list[ListenSet]:
        rows = self.db.query(
            "SELECT id, connection_id, name, tables, created_at FROM listen_sets "
            "WHERE connection_id = ? ORDER BY name COLLATE NOCASE",
            (connection_id,),
        )
        return [self._row(r) for r in rows]

    def delete_set(self, set_id: int) -> bool:
        with self.db.transaction() as conn:
            return conn.execute("DELETE FROM listen_sets WHERE id = ?", (set_id,)).rowcount > 0

    @staticmethod
    def _row(row: object) -> ListenSet:
        r: dict[str, object] = dict(row)  # type: ignore[call-overload]
        return {
            "id": int(r["id"]),  # type: ignore[call-overload]
            "connection_id": int(r["connection_id"]),  # type: ignore[call-overload]
            "name": str(r["name"]),
            "tables": [str(t) for t in json.loads(str(r["tables"]))],
            "created_at": str(r["created_at"]),
        }

    # --- eventos -----------------------------------------------------------------------------

    def record(self, set_id: int, now: dt.datetime, events: list[ListenEvent]) -> int:
        if not events:
            return 0
        stamp = _iso(now)
        with self.db.transaction() as conn:
            conn.executemany(
                "INSERT INTO listen_events (set_id, sampled_at, kind, table_name, pid, user_name, "
                "host, application, state, detail, query) VALUES (?,?,?,?,?,?,?,?,?,?,?)",
                [
                    (
                        set_id,
                        stamp,
                        e["kind"],
                        e["table"],
                        e["pid"],
                        e["user"],
                        e["host"],
                        e["application"],
                        e["state"],
                        e["detail"],
                        e["sql"],
                    )
                    for e in events
                ],
            )
        return len(events)

    def events(  # noqa: PLR0913
        self,
        set_id: int,
        *,
        since: dt.datetime,
        until: dt.datetime,
        table: str | None = None,
        kind: str | None = None,
        limit: int = DEFAULT_EVENT_LIMIT,
    ) -> tuple[list[StoredEvent], bool]:
        """Eventos do período, do mais novo ao mais antigo, e se passou de `limit`."""
        sql = (
            "SELECT sampled_at, kind, table_name, pid, user_name, host, application, state, "
            "detail, query FROM listen_events WHERE set_id = ? AND sampled_at >= ? "
            "AND sampled_at <= ?"
        )
        args: list[object] = [set_id, _iso(since), _iso(until)]
        if table:
            sql += " AND table_name = ?"
            args.append(table)
        if kind:
            sql += " AND kind = ?"
            args.append(kind)
        sql += " ORDER BY sampled_at DESC, id DESC LIMIT ?"
        args.append(limit + 1)
        rows = self.db.query(sql, args)
        out: list[StoredEvent] = [
            {
                "sampled_at": str(r["sampled_at"]),
                "kind": str(r["kind"]),
                "table": str(r["table_name"]),
                "pid": int(r["pid"]),
                "user": str(r["user_name"]),
                "host": str(r["host"]),
                "application": str(r["application"]),
                "state": str(r["state"]),
                "detail": str(r["detail"]),
                "sql": str(r["query"]),
            }
            for r in rows[:limit]
        ]
        return out, len(rows) > limit

    def event_counts(
        self,
        set_id: int,
        *,
        since: dt.datetime,
        until: dt.datetime,
        bucket_seconds: int,
        table: str | None = None,
    ) -> list[EventCount]:
        """Quantos eventos de cada tipo e tabela caíram em cada janela do período."""
        sql = (
            "SELECT cast((cast(strftime('%s', sampled_at) AS INTEGER) - ?) / ? AS INTEGER) AS b, "
            "table_name, kind, count(*) AS n FROM listen_events "
            "WHERE set_id = ? AND sampled_at >= ? AND sampled_at <= ?"
        )
        args: list[object] = [
            int(since.timestamp()),
            bucket_seconds,
            set_id,
            _iso(since),
            _iso(until),
        ]
        if table:
            sql += " AND table_name = ?"
            args.append(table)
        sql += " GROUP BY b, table_name, kind ORDER BY b, table_name, kind"
        return [
            {
                "bucket": int(r["b"]),
                "table": str(r["table_name"]),
                "kind": str(r["kind"]),
                "count": int(r["n"]),
            }
            for r in self.db.query(sql, args)
        ]

    def top_actors(
        self, set_id: int, *, since: dt.datetime, until: dt.datetime, limit: int = 10
    ) -> list[ActorCount]:
        """Quem mais apareceu no período: usuário, aplicação e host, com a contagem por tipo."""
        rows = self.db.query(
            "SELECT user_name, application, host, "
            "sum(kind = 'access') AS access, sum(kind IN ('lock', 'mdl')) AS locks, "
            "sum(kind IN ('wait', 'mdl_wait')) AS waits, count(*) AS n FROM listen_events "
            "WHERE set_id = ? AND sampled_at >= ? AND sampled_at <= ? "
            "GROUP BY user_name, application, host ORDER BY waits DESC, locks DESC, n DESC LIMIT ?",
            (set_id, _iso(since), _iso(until), limit),
        )
        return [
            {
                "user": str(r["user_name"]),
                "application": str(r["application"]),
                "host": str(r["host"]),
                "access": int(r["access"]),
                "locks": int(r["locks"]),
                "waits": int(r["waits"]),
            }
            for r in rows
        ]

    # --- I/O por tabela ---------------------------------------------------------------

    def record_io(self, set_id: int, now: dt.datetime, deltas: list[IoDelta]) -> int:
        if not deltas:
            return 0
        stamp = _iso(now)
        with self.db.transaction() as conn:
            conn.executemany(
                "INSERT INTO listen_io (set_id, sampled_at, table_name, reads, writes, disk_reads) "
                "VALUES (?,?,?,?,?,?)",
                [
                    (set_id, stamp, d["table"], d["reads"], d["writes"], d["disk_reads"])
                    for d in deltas
                ],
            )
        return len(deltas)

    def io_rows(
        self, set_id: int, *, since: dt.datetime, until: dt.datetime, table: str | None = None
    ) -> list[StoredIo]:
        """Diferenças gravadas no período, da mais antiga à mais nova."""
        sql = (
            "SELECT sampled_at, table_name, reads, writes, disk_reads FROM listen_io "
            "WHERE set_id = ? AND sampled_at >= ? AND sampled_at <= ?"
        )
        args: list[object] = [set_id, _iso(since), _iso(until)]
        if table:
            sql += " AND table_name = ?"
            args.append(table)
        sql += " ORDER BY sampled_at, id"
        return [
            {
                "sampled_at": str(r["sampled_at"]),
                "table": str(r["table_name"]),
                "reads": int(r["reads"]),
                "writes": int(r["writes"]),
                "disk_reads": int(r["disk_reads"]),
            }
            for r in self.db.query(sql, args)
        ]

    def io_totals(self, set_id: int, *, since: dt.datetime, until: dt.datetime) -> list[IoTotal]:
        """Soma das diferenças por tabela no período, da que mais leu para a que menos."""
        rows = self.db.query(
            "SELECT table_name, sum(reads) AS reads, sum(writes) AS writes, "
            "sum(disk_reads) AS disk_reads FROM listen_io "
            "WHERE set_id = ? AND sampled_at >= ? AND sampled_at <= ? "
            "GROUP BY table_name ORDER BY reads + writes DESC, table_name",
            (set_id, _iso(since), _iso(until)),
        )
        return [
            {
                "table": str(r["table_name"]),
                "reads": int(r["reads"]),
                "writes": int(r["writes"]),
                "disk_reads": int(r["disk_reads"]),
            }
            for r in rows
        ]

    def count(self, set_id: int | None = None) -> int:
        if set_id is None:
            rows = self.db.query("SELECT count(*) FROM listen_events")
        else:
            rows = self.db.query("SELECT count(*) FROM listen_events WHERE set_id = ?", (set_id,))
        return int(rows[0][0])

    def purge(self, now: dt.datetime, retention_days: int) -> int:
        limit = _iso(now - dt.timedelta(days=retention_days))
        with self.db.transaction() as conn:
            conn.execute("DELETE FROM listen_io WHERE sampled_at < ?", (limit,))
            return conn.execute("DELETE FROM listen_events WHERE sampled_at < ?", (limit,)).rowcount

    def enforce_limit(self, max_rows: int) -> int:
        """Passou de `max_rows` no total: apaga as mais antigas até sobrar 90% do limite."""
        total = self.count()
        if total <= max_rows:
            return 0
        # o limite vale para os eventos; o I/O só guarda tabelas com movimento e vai pela guarda
        excess = total - int(max_rows * LIMIT_TRIM_TO)
        with self.db.transaction() as conn:
            return conn.execute(
                "DELETE FROM listen_events WHERE id IN "
                "(SELECT id FROM listen_events ORDER BY sampled_at, id LIMIT ?)",
                (excess,),
            ).rowcount

    def clear(self, set_id: int) -> int:
        with self.db.transaction() as conn:
            conn.execute("DELETE FROM listen_io WHERE set_id = ?", (set_id,))
            return conn.execute("DELETE FROM listen_events WHERE set_id = ?", (set_id,)).rowcount
