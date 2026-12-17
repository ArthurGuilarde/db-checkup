"""Uso recente de tabelas e índices no MySQL por leituras guardadas dos contadores.

O MySQL não guarda a data do último acesso. O `performance_schema` só tem contadores somados
desde que o servidor ligou. O app guarda, no SQLite local e por conexão, uma leitura desses
contadores por dia (sem texto de consulta nem senha) e compara a leitura de agora com as guardadas:
se o contador subiu depois de uma leitura antiga, houve uso depois dela.

Interpretação: a data do último uso é a da leitura guardada **mais recente** em que o contador
ainda era menor que o de agora (o uso aconteceu depois dela). É a cota mais próxima da realidade
que as leituras permitem; a leitura mais antiga daria uma data velha demais e marcaria como
inativa uma tabela que foi usada ontem.
"""

from __future__ import annotations

import datetime as dt
import logging
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any

from dbcheckup.dbaccess import DbAccessError, ErrorKind, Session
from dbcheckup.inventory.reader import Inventory
from dbcheckup.inventory.usage import DEFAULT_ACTIVE_DAYS, DEFAULT_INACTIVITY_DAYS, classify_usage
from dbcheckup.storage import Database

log = logging.getLogger(__name__)

# duas leituras são do mesmo "ciclo do servidor" se o início dele difere por até isto (segundos)
SAME_START_TOLERANCE = 300
SECONDS_PER_DAY = 86400

# contadores por tabela (soma de tudo, leitura e escrita) e por índice (só leitura)
_COUNTERS = """
SELECT object_schema, object_name, COALESCE(index_name, ''),
       CAST(SUM(count_read) AS UNSIGNED), CAST(SUM(count_star) AS UNSIGNED)
FROM performance_schema.table_io_waits_summary_by_index_usage
WHERE object_schema NOT IN ('mysql', 'information_schema', 'performance_schema', 'sys')
GROUP BY object_schema, object_name, index_name
"""

_UPTIME = """
SELECT CAST(UNIX_TIMESTAMP() AS SIGNED), CAST(variable_value AS SIGNED)
FROM performance_schema.global_status WHERE variable_name = 'Uptime'
"""

# última escrita (InnoDB; zera quando o servidor reinicia)
_UPDATE_TIME = """
SELECT table_schema, table_name, DATE_FORMAT(update_time, '%Y-%m-%d %H:%i'),
       TIMESTAMPDIFF(DAY, update_time, NOW())
FROM information_schema.tables
WHERE update_time IS NOT NULL
  AND table_schema NOT IN ('mysql', 'information_schema', 'performance_schema', 'sys')
"""

Key = tuple[str, str, str, str]  # (tipo "t" ou "i", schema, tabela, índice)


@dataclass(frozen=True)
class Snapshot:
    taken_on: dt.date
    server_started: int
    values: dict[Key, int]


class UsageSnapshots:
    """Leituras dos contadores guardadas no SQLite local, por conexão."""

    def __init__(self, database: Database, connection_id: int) -> None:
        self._db = database
        self._connection_id = connection_id

    def load(self) -> list[Snapshot]:
        """Todas as leituras da conexão, da mais antiga para a mais nova."""
        result = []
        for head in self._db.query(
            "SELECT id, taken_on, server_started FROM usage_snapshots "
            "WHERE connection_id = ? ORDER BY taken_on, id",
            (self._connection_id,),
        ):
            rows = self._db.query(
                "SELECT kind, schema_name, table_name, index_name, value FROM usage_counters "
                "WHERE snapshot_id = ?",
                (head["id"],),
            )
            values = {
                (r["kind"], r["schema_name"], r["table_name"], r["index_name"]): r["value"]
                for r in rows
            }
            result.append(
                Snapshot(
                    dt.date.fromisoformat(head["taken_on"]), int(head["server_started"]), values
                )
            )
        return result

    def save(self, snapshot: Snapshot) -> None:
        with self._db.transaction() as conn:
            cursor = conn.execute(
                "INSERT INTO usage_snapshots (connection_id, taken_on, server_started) "
                "VALUES (?, ?, ?)",
                (self._connection_id, snapshot.taken_on.isoformat(), snapshot.server_started),
            )
            conn.executemany(
                "INSERT INTO usage_counters "
                "(snapshot_id, kind, schema_name, table_name, index_name, value) "
                "VALUES (?, ?, ?, ?, ?, ?)",
                [(cursor.lastrowid, *key, value) for key, value in snapshot.values.items()],
            )

    def prune(self, keep_days: int, today: dt.date) -> None:
        limit = (today - dt.timedelta(days=keep_days)).isoformat()
        with self._db.transaction() as conn:
            conn.execute(
                "DELETE FROM usage_snapshots WHERE connection_id = ? AND taken_on < ?",
                (self._connection_id, limit),
            )


def same_server_run(a: int, b: int) -> bool:
    return abs(a - b) <= SAME_START_TOLERANCE


def last_use(
    history: list[Snapshot], key: Key, current: int, started: int
) -> tuple[dt.date | None, dt.date | None]:
    """(último uso, início da observação) de um objeto, comparando com as leituras guardadas.

    Só entram leituras do mesmo ciclo do servidor (os contadores zeram quando ele reinicia).
    Devolve:
    - `(data, None)` quando o contador subiu depois de uma leitura guardada: houve uso depois dela;
    - `(None, data)` quando todas as leituras do ciclo têm o mesmo valor de agora: sem uso observado
      desde a leitura mais antiga (`data`);
    - `(None, None)` quando não há leitura do ciclo para comparar.
    """
    same = [s for s in history if same_server_run(s.server_started, started)]
    if not same:
        return None, None
    smaller = [s for s in same if s.values.get(key, 0) < current]
    if smaller:
        return max(s.taken_on for s in smaller), None
    return None, min(s.taken_on for s in same)


def read_counters(session: Session) -> dict[Key, int]:
    """Contadores de agora: tabela = tudo (leitura e escrita); índice = só leitura."""
    values: dict[Key, int] = {}
    for row in session.fetch_all(_COUNTERS):
        schema, table, index = str(row[0]), str(row[1]), str(row[2])
        reads, total = row[3], row[4]
        table_key = ("t", schema, table, "")
        values[table_key] = values.get(table_key, 0) + int(total or 0)
        if index:
            values[("i", schema, table, index)] = int(reads or 0)
    return values


def _read_uptime(session: Session) -> tuple[int, int]:
    """(início do servidor em segundos desde 1970, tempo ligado em segundos)."""
    rows = session.fetch_all(_UPTIME)
    now, uptime = int(rows[0][0]), int(rows[0][1])
    return now - uptime, uptime


def _update_times(session: Session) -> dict[tuple[str, str], tuple[str, int]]:
    return {
        (str(r[0]), str(r[1])): (str(r[2]), max(int(r[3]), 0))
        for r in session.fetch_all(_UPDATE_TIME)
        if r[2] is not None
    }


@dataclass(frozen=True)
class _Reading:
    """Tudo que a classificação de um objeto precisa saber da leitura de agora."""

    history: list[Snapshot]
    counters: dict[Key, int]
    updates: dict[tuple[str, str], tuple[str, int]]
    started: int
    uptime_days: int
    today: dt.date
    active: float
    inactivity: float

    def classify(self, last_days: int | None, window: int | None) -> str:
        return classify_usage(
            last_days, window, active_days=self.active, inactivity_days=self.inactivity
        )


def _fill(item: Any, key: Key, r: _Reading) -> None:
    current = r.counters.get(key, 0)
    item["last_used_at"] = None
    item["last_used_days"] = None
    item["usage_window_days"] = None
    if current == 0:
        # nunca usado desde que o servidor ligou
        item["usage_window_days"] = r.uptime_days
        status = r.classify(None, r.uptime_days)
    else:
        used_on, observed_since = last_use(r.history, key, current, r.started)
        if used_on is not None:
            item["last_used_at"] = used_on.isoformat()
            item["last_used_days"] = (r.today - used_on).days
        elif observed_since is not None:
            item["usage_window_days"] = (r.today - observed_since).days
        status = r.classify(item["last_used_days"], item["usage_window_days"])
        if status == "unknown":
            status = "insufficient"  # sem leitura anterior para comparar
    if key[0] == "t" and (key[1], key[2]) in r.updates:
        wrote_at, wrote_days = r.updates[(key[1], key[2])]
        if item["last_used_days"] is None or wrote_days < item["last_used_days"]:
            item["last_used_at"], item["last_used_days"] = wrote_at, wrote_days
            status = r.classify(wrote_days, None)
    item["usage_status"] = status


def apply_mysql_usage(
    inventory: Inventory,
    session: Session,
    snapshots: UsageSnapshots,
    limits: Mapping[str, float],
    today: dt.date | None = None,
) -> Inventory:
    """Preenche último uso e selo das tabelas e índices do MySQL e guarda a leitura de hoje."""
    today = today or dt.date.today()
    try:
        started, uptime = _read_uptime(session)
        counters = read_counters(session)
        updates = _update_times(session)
    except DbAccessError as exc:
        if exc.kind != ErrorKind.PERMISSION_DENIED:
            raise
        log.info("sem permissão para ler o uso no performance_schema: %s", exc.detail)
        inventory["usage_supported"] = False
        inventory["usage_note"] = "unavailable"
        return inventory
    history = snapshots.load()
    reading = _Reading(
        history=history,
        counters=counters,
        updates=updates,
        started=started,
        uptime_days=uptime // SECONDS_PER_DAY,
        today=today,
        active=limits.get("active_days", DEFAULT_ACTIVE_DAYS),
        inactivity=limits.get("inactivity_days", DEFAULT_INACTIVITY_DAYS),
    )
    same = [s for s in history if same_server_run(s.server_started, started)]
    history_days = (today - min(s.taken_on for s in same)).days if same else None
    for table in inventory["tables"]:
        _fill(table, ("t", table["schema"], table["name"], ""), reading)
    for index in inventory["indexes"]:
        _fill(index, ("i", index["schema"], index["table"], index["name"]), reading)
    inventory["usage_supported"] = True
    inventory["stats_since_days"] = reading.uptime_days
    inventory["usage_history_days"] = history_days
    inventory["usage_note"] = (
        "building" if history_days is None or history_days < reading.inactivity else None
    )
    if not any(s.taken_on == today for s in same):
        snapshots.save(Snapshot(today, started, counters))
    snapshots.prune(int(reading.inactivity * 2), today)
    return inventory
