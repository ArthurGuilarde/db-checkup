"""Usuários e a atividade deles: quem usou o banco nos últimos 2 meses e quantas vezes.

Nenhum dos dois bancos guarda a data do último uso de uma conta. O que existe são **contadores**
somados desde um ponto (início do servidor ou do último reset):
- MySQL: `performance_schema.accounts` (conexões) e
  `events_statements_summary_by_account_by_event_name` (comandos);
- PostgreSQL: `pg_stat_statements` (chamadas por papel), quando a extensão existe.
O app guarda, no SQLite local e por conexão, uma leitura desses contadores por conta (só números:
nunca texto de consulta nem senha) e compara a de agora com as guardadas: se o contador subiu, a
conta foi usada depois da leitura antiga. Sem a extensão no PostgreSQL, usa o histórico de sessões
do app, sempre dizendo o que falta.

Estados (limite de inatividade de Configurações, padrão 60 dias):
- `active`: usada dentro do limite (conectada agora, contador subiu, ou contador > 0 e o contador
  começou há menos que o limite);
- `idle`: já foi usada, mas o app não consegue provar uso dentro do limite;
- `inactive`: provadamente sem uso pelo limite inteiro (contador zerado há mais que o limite, ou
  leituras guardadas cobrindo o limite sem o contador subir);
- `unknown`: sem uso visto, mas os dados cobrem menos que o limite ("dados insuficientes").
"""

from __future__ import annotations

import datetime as dt
import itertools
from dataclasses import dataclass
from typing import Any, Literal, TypedDict

from dbcheckup.dbaccess import DbAccessError, ErrorKind, Session
from dbcheckup.server.reader import NotReadOnlyError
from dbcheckup.storage import Database

DEFAULT_INACTIVITY_DAYS = 60
SNAPSHOT_EVERY = dt.timedelta(hours=1)
KEEP_SNAPSHOTS_DAYS = 400

State = Literal["active", "idle", "inactive", "unknown"]
Source = Literal["connected", "snapshots", "history", "counters"]


class UserActivity(TypedDict):
    user: str
    #: MySQL: de onde a conta conectou (hosts vistos no performance_schema); PostgreSQL: vazio
    hosts: list[str]
    #: MySQL: os hosts com que a conta está cadastrada (`%`, `10.%`...); usados ao editar limites
    account_hosts: list[str]
    state: State
    #: a conta está cadastrada no servidor (None quando o app não pôde ler a lista)
    registered: bool | None
    connected_now: int
    #: comandos (MySQL) ou chamadas (PostgreSQL) desde `counted_since`; None sem contador
    interactions: int | None
    #: conexões feitas desde `counted_since` (MySQL); None sem contador
    connections: int | None
    #: quando o app viu atividade (ISO 8601 UTC); None se só se sabe "desde o início do contador"
    last_active_at: str | None
    last_active_source: Source | None
    #: sem nenhum uso desde o início dos contadores e sem conexão agora
    never_seen: bool
    #: PostgreSQL: quantos bancos diferentes o papel usou (pg_stat_statements)
    databases: int | None


class UsersWarning:
    PERF_SCHEMA_OFF = "perf_schema_off"  # MySQL: performance_schema desligado
    NO_COUNTERS = "no_counters"  # PG: sem pg_stat_statements; só o histórico do app
    PGSS_NOT_LOADED = "pgss_not_loaded"  # PG: a extensão existe, mas não está em shared_preload
    PGSS_PARTIAL = "pgss_partial"  # PG: o usuário só vê as próprias chamadas
    ACCOUNTS_UNREADABLE = "accounts_unreadable"  # sem permissão de ler a lista de contas
    COUNTERS_UNREADABLE = "counters_unreadable"  # sem permissão de ler os contadores
    FEW_DATA = "few_data"  # os dados cobrem menos que o limite de inatividade


class UsersResult(TypedDict):
    engine: str
    #: de onde vêm os números: performance_schema | pg_stat_statements | history
    source: str
    #: início dos contadores (ISO 8601 UTC): início do servidor ou último reset
    counted_since: str | None
    limit_days: int
    users: list[UserActivity]
    warnings: list[str]
    #: leituras guardadas deste app e desde quando (ISO 8601 UTC)
    snapshots: int
    observed_since: str | None
    counts: dict[str, int]
    #: PostgreSQL sem pg_stat_statements: como ligar
    howto: str | None


def _text(value: Any) -> str:
    if isinstance(value, bytes):
        return value.decode("utf-8", "replace")
    return "" if value is None else str(value)


def _int(value: Any) -> int:
    try:
        return int(value or 0)
    except (TypeError, ValueError):
        return 0


def _iso(moment: dt.datetime) -> str:
    return moment.astimezone(dt.UTC).isoformat(timespec="seconds")


# --- Leituras guardadas ------------------------------------------------------------------------

Key = str  # usuário (o MySQL soma as contas do mesmo usuário em hosts diferentes)
Counters = dict[Key, tuple[int, int]]  # (comandos, conexões)


@dataclass(frozen=True)
class Reading:
    taken_at: dt.datetime
    counted_since: int
    counters: Counters


class UserSnapshots:
    """Leituras dos contadores por conta, guardadas no SQLite local por conexão."""

    def __init__(self, database: Database, connection_id: int) -> None:
        self._db = database
        self._connection_id = connection_id

    def load(self) -> list[Reading]:
        """Da mais antiga para a mais nova."""
        result: list[Reading] = []
        for head in self._db.query(
            "SELECT id, taken_at, counted_since FROM user_snapshots "
            "WHERE connection_id = ? ORDER BY taken_at, id",
            (self._connection_id,),
        ):
            rows = self._db.query(
                "SELECT user_name, statements, connections FROM user_counters "
                "WHERE snapshot_id = ?",
                (head["id"],),
            )
            counters = {r["user_name"]: (int(r["statements"]), int(r["connections"])) for r in rows}
            result.append(
                Reading(
                    dt.datetime.fromisoformat(head["taken_at"]), head["counted_since"], counters
                )
            )
        return result

    def save(self, reading: Reading) -> None:
        with self._db.transaction() as conn:
            cursor = conn.execute(
                "INSERT INTO user_snapshots (connection_id, taken_at, counted_since) "
                "VALUES (?, ?, ?)",
                (self._connection_id, _iso(reading.taken_at), reading.counted_since),
            )
            conn.executemany(
                "INSERT INTO user_counters (snapshot_id, user_name, statements, connections) "
                "VALUES (?, ?, ?, ?)",
                [
                    (cursor.lastrowid, user, statements, connections)
                    for user, (statements, connections) in reading.counters.items()
                ],
            )

    def prune(self, now: dt.datetime) -> None:
        limit = _iso(now - dt.timedelta(days=KEEP_SNAPSHOTS_DAYS))
        with self._db.transaction() as conn:
            conn.execute(
                "DELETE FROM user_snapshots WHERE connection_id = ? AND taken_at < ?",
                (self._connection_id, limit),
            )

    def record_if_due(self, reading: Reading, history: list[Reading]) -> bool:
        """Guarda a leitura se a última é mais velha que `SNAPSHOT_EVERY` (ou não há nenhuma)."""
        if history and reading.taken_at - history[-1].taken_at < SNAPSHOT_EVERY:
            return False
        self.save(reading)
        self.prune(reading.taken_at)
        return True


# --- Comparação das leituras ---------------------------------------------------------------------


def _grew(before: tuple[int, int] | None, after: tuple[int, int]) -> bool:
    """O contador subiu entre duas leituras? Se ele diminuiu, o servidor reiniciou: subiu de 0."""
    if after == (0, 0) or before is None:
        return False  # sem uso, ou sem leitura anterior para comparar
    # um contador que diminuiu é reinício ou reset: o que há agora aconteceu depois dele
    return after[0] != before[0] or after[1] != before[1]


def last_growth(key: Key, history: list[Reading], now_reading: Reading) -> dt.datetime | None:
    """Quando o app viu o contador da conta subir: a hora da leitura em que isso apareceu."""
    points = [*history, now_reading]
    found: dt.datetime | None = None
    for earlier, later in itertools.pairwise(points):
        after = later.counters.get(key)
        if after is None:
            continue
        before = earlier.counters.get(key, (0, 0)) if earlier.counters else None
        if _grew(before, after):
            found = later.taken_at
    return found


def classify(  # noqa: PLR0913
    *,
    now: dt.datetime,
    limit_days: int,
    counters: tuple[int, int] | None,
    connected_now: int,
    grew_at: dt.datetime | None,
    history_seen: dt.datetime | None,
    counted_since: dt.datetime | None,
    observed_since: dt.datetime | None,
) -> tuple[State, dt.datetime | None, Source | None]:
    """(estado, última atividade vista, de onde veio) de uma conta."""
    window = dt.timedelta(days=limit_days)
    if connected_now > 0:
        return "active", now, "connected"
    seen: list[tuple[dt.datetime, Source]] = []
    if grew_at:
        seen.append((grew_at, "snapshots"))
    if history_seen:
        seen.append((history_seen, "history"))
    best = max(seen, key=lambda item: item[0]) if seen else None
    if best and now - best[0] <= window:
        return "active", best[0], best[1]
    used = counters is not None and counters != (0, 0)
    if used and counted_since is not None and now - counted_since <= window:
        return "active", None, "counters"  # usada depois do início dos contadores, dentro do limite
    # leituras que cobrem o limite inteiro, sem uso visto: é prova de inatividade
    covered = observed_since is not None and now - observed_since >= window
    if best or used:  # já foi usada, mas não dentro do limite (ou não dá para provar quando)
        return (
            ("inactive" if covered else "idle"),
            best[0] if best else None,
            best[1] if best else None,
        )
    started = counted_since or observed_since
    old_enough = started is not None and now - started >= window
    return ("inactive" if (old_enough or covered) else "unknown"), None, None


# --- MySQL ---------------------------------------------------------------------------------------

_MY_ACCOUNTS = """
SELECT USER, HOST, CURRENT_CONNECTIONS, TOTAL_CONNECTIONS
FROM performance_schema.accounts WHERE USER IS NOT NULL
"""
_MY_STATEMENTS = """
SELECT USER, CAST(SUM(COUNT_STAR) AS UNSIGNED)
FROM performance_schema.events_statements_summary_by_account_by_event_name
WHERE USER IS NOT NULL GROUP BY USER
"""
_MY_REGISTERED = "SELECT `User`, `Host` FROM mysql.user"
_MY_UPTIME = (
    "SELECT CAST(UNIX_TIMESTAMP() AS SIGNED), CAST(variable_value AS SIGNED) "
    "FROM performance_schema.global_status WHERE variable_name = 'Uptime'"
)
_MY_PS_ON = "SELECT @@performance_schema"


class _Raw(TypedDict):
    counters: Counters
    connected: dict[str, int]
    hosts: dict[str, list[str]]
    registered: set[str] | None
    account_hosts: dict[str, list[str]]
    databases: dict[str, int]
    counted_since: dt.datetime | None
    source: str
    warnings: list[str]
    howto: str | None


def _read_mysql(session: Session, now: dt.datetime) -> _Raw:
    raw: _Raw = {
        "counters": {},
        "connected": {},
        "hosts": {},
        "registered": None,
        "account_hosts": {},
        "databases": {},
        "counted_since": None,
        "source": "performance_schema",
        "warnings": [],
        "howto": None,
    }
    if not _int(session.fetch_all(_MY_PS_ON)[0][0]):
        raw["warnings"].append(UsersWarning.PERF_SCHEMA_OFF)
        raw["source"] = "history"
        return raw
    uptime = session.fetch_all(_MY_UPTIME)
    if uptime:
        raw["counted_since"] = dt.datetime.fromtimestamp(
            _int(uptime[0][0]) - _int(uptime[0][1]), dt.UTC
        )
    try:
        accounts = session.fetch_all(_MY_ACCOUNTS)
        statements = {_text(r[0]): _int(r[1]) for r in session.fetch_all(_MY_STATEMENTS)}
    except DbAccessError as exc:
        if exc.kind != ErrorKind.PERMISSION_DENIED:
            raise
        raw["warnings"].append(UsersWarning.COUNTERS_UNREADABLE)
        raw["source"] = "history"
        return raw
    connections: dict[str, int] = {}
    for user, host, current, total in accounts:
        name = _text(user)
        connections[name] = connections.get(name, 0) + _int(total)
        raw["connected"][name] = raw["connected"].get(name, 0) + _int(current)
        raw["hosts"].setdefault(name, [])
        if _text(host) and _text(host) not in raw["hosts"][name]:
            raw["hosts"][name].append(_text(host))
    for name in {*statements, *connections}:
        raw["counters"][name] = (statements.get(name, 0), connections.get(name, 0))
    try:
        registered: set[str] = set()
        for user, host in session.fetch_all(_MY_REGISTERED):
            registered.add(_text(user))
            raw["account_hosts"].setdefault(_text(user), []).append(_text(host))
        raw["registered"] = registered
    except DbAccessError as exc:
        if exc.kind != ErrorKind.PERMISSION_DENIED:
            raise
        raw["warnings"].append(UsersWarning.ACCOUNTS_UNREADABLE)
    return raw


# --- PostgreSQL ----------------------------------------------------------------------------------

_PG_EXTENSION = "SELECT 1 FROM pg_catalog.pg_extension WHERE extname = 'pg_stat_statements'"
_PG_PRELOADED = "SELECT setting FROM pg_catalog.pg_settings WHERE name = 'shared_preload_libraries'"
_PG_CALLS = """
SELECT r.rolname, sum(s.calls)::bigint, count(DISTINCT s.dbid)
FROM pg_stat_statements s JOIN pg_catalog.pg_roles r ON r.oid = s.userid
GROUP BY r.rolname
"""
_PG_RESET = "SELECT stats_reset FROM pg_stat_statements_info"
_PG_SEES_ALL = """
SELECT rolsuper OR pg_catalog.pg_has_role(current_user, 'pg_read_all_stats', 'MEMBER')
FROM pg_catalog.pg_roles WHERE rolname = current_user
"""
_PG_CONNECTED = """
SELECT usename, count(*) FROM pg_catalog.pg_stat_activity
WHERE backend_type = 'client backend' AND usename IS NOT NULL GROUP BY usename
"""
_PG_REGISTERED = "SELECT rolname FROM pg_catalog.pg_roles WHERE rolcanlogin"

PG_HOWTO = (
    "shared_preload_libraries = 'pg_stat_statements' (precisa reiniciar o servidor) "
    "e CREATE EXTENSION pg_stat_statements; no banco"
)


def _read_postgres(session: Session) -> _Raw:
    raw: _Raw = {
        "counters": {},
        "connected": {_text(u): _int(n) for u, n in session.fetch_all(_PG_CONNECTED)},
        "hosts": {},
        "registered": {_text(r[0]) for r in session.fetch_all(_PG_REGISTERED)},
        "account_hosts": {},
        "databases": {},
        "counted_since": None,
        "source": "history",
        "warnings": [],
        "howto": None,
    }
    if not session.fetch_all(_PG_EXTENSION):
        preloaded = _text(session.fetch_all(_PG_PRELOADED)[0][0])
        raw["warnings"].append(UsersWarning.NO_COUNTERS)
        if "pg_stat_statements" not in preloaded:
            raw["warnings"].append(UsersWarning.PGSS_NOT_LOADED)
        raw["howto"] = PG_HOWTO
        return raw
    try:
        rows = session.fetch_all(_PG_CALLS)
    except DbAccessError as exc:
        if exc.kind not in (ErrorKind.PERMISSION_DENIED, ErrorKind.QUERY_FAILED):
            raise
        raw["warnings"] += [UsersWarning.COUNTERS_UNREADABLE, UsersWarning.NO_COUNTERS]
        raw["howto"] = PG_HOWTO
        return raw
    raw["source"] = "pg_stat_statements"
    for user, calls, databases in rows:
        raw["counters"][_text(user)] = (_int(calls), 0)
        raw["databases"][_text(user)] = _int(databases)
    if not _int(session.fetch_all(_PG_SEES_ALL)[0][0]):
        raw["warnings"].append(UsersWarning.PGSS_PARTIAL)
    try:
        reset = session.fetch_all(_PG_RESET)
        if reset and reset[0][0] is not None:
            raw["counted_since"] = reset[0][0]
    except DbAccessError:
        pass  # antes do PostgreSQL 14 a extensão não guarda a data do reset
    return raw


# --- Leitura -------------------------------------------------------------------------------------


def read_users(
    session: Session,
    store: UserSnapshots,
    *,
    history_seen: dict[str, tuple[dt.datetime, dt.datetime]] | None = None,
    limit_days: int = DEFAULT_INACTIVITY_DAYS,
    now: dt.datetime | None = None,
) -> UsersResult:
    """Contas com estado, última atividade vista e quantas interações. Guarda a leitura de agora."""
    if not session.read_only:
        raise NotReadOnlyError("A leitura dos usuários só roda em sessão somente leitura.")
    now = now or dt.datetime.now(dt.UTC)
    engine = session.server_version.engine
    raw = _read_mysql(session, now) if engine == "mysql" else _read_postgres(session)
    seen_history = history_seen or {}
    history = store.load()
    reading = Reading(
        now, int(raw["counted_since"].timestamp()) if raw["counted_since"] else 0, raw["counters"]
    )
    recorded = store.record_if_due(reading, history) if raw["counters"] else False
    counted_since = raw["counted_since"]
    if counted_since is not None and counted_since.tzinfo is None:
        counted_since = counted_since.replace(tzinfo=dt.UTC)
    observed_since = (
        history[0].taken_at
        if history
        else (min((first for first, _ in seen_history.values()), default=None))
    )
    if history and seen_history:
        observed_since = min(observed_since or now, *(f for f, _ in seen_history.values()))
    names = {*raw["counters"], *raw["connected"], *seen_history, *(raw["registered"] or set())}
    users: list[UserActivity] = []
    for name in sorted(names, key=str.lower):
        counters = raw["counters"].get(name) if raw["source"] != "history" else None
        grew = last_growth(name, history, reading) if raw["counters"] else None
        state, last, source = classify(
            now=now,
            limit_days=limit_days,
            counters=counters if raw["source"] != "history" else None,
            connected_now=raw["connected"].get(name, 0),
            grew_at=grew,
            history_seen=seen_history[name][1] if name in seen_history else None,
            counted_since=counted_since,
            observed_since=observed_since,
        )
        zero = counters in (None, (0, 0))
        users.append(
            {
                "user": name,
                "hosts": raw["hosts"].get(name, []),
                "account_hosts": sorted(raw["account_hosts"].get(name, [])),
                "state": state,
                "registered": None if raw["registered"] is None else name in raw["registered"],
                "connected_now": raw["connected"].get(name, 0),
                "interactions": counters[0] if counters is not None else None,
                "connections": counters[1] if counters is not None and engine == "mysql" else None,
                "last_active_at": _iso(last) if last else None,
                "last_active_source": source,
                "never_seen": zero
                and raw["connected"].get(name, 0) == 0
                and name not in seen_history,
                "databases": raw["databases"].get(name),
            }
        )
    warnings = list(raw["warnings"])
    horizon = counted_since or observed_since
    if horizon is None or now - horizon < dt.timedelta(days=limit_days):
        warnings.append(UsersWarning.FEW_DATA)
    counts: dict[str, int] = {
        state: sum(1 for u in users if u["state"] == state) for state in STATES
    }
    return {
        "engine": engine,
        "source": raw["source"],
        "counted_since": _iso(counted_since) if counted_since else None,
        "limit_days": limit_days,
        "users": users,
        "warnings": warnings,
        "snapshots": len(history) + (1 if recorded else 0),
        "observed_since": _iso(observed_since) if observed_since else None,
        "counts": counts,
        "howto": raw["howto"],
    }


STATES: tuple[State, ...] = ("active", "idle", "inactive", "unknown")
