"""Progresso real de um comando longo, lido do próprio banco.

Enquanto uma intervenção ou um comando de achado roda, uma segunda sessão somente leitura pergunta
ao banco o andamento daquela conexão:

- PostgreSQL: `pg_stat_progress_vacuum`, `_analyze`, `_create_index` (também REINDEX) e `_cluster`
  (VACUUM FULL), por `pid`.
- MySQL: `performance_schema.events_stages_current` (estágios do ALTER/OPTIMIZE), pelo id da
  conexão. Só existe se o servidor mede estágios; senão não há progresso a mostrar.

Sem andamento informado pelo banco, nada é mostrado: a interface fica só com o tempo decorrido.
"""

from __future__ import annotations

import contextlib
import logging
import threading
from collections.abc import Callable, Iterator
from typing import Any, Protocol, TypedDict

from dbcheckup.diagnostics import progress

log = logging.getLogger(__name__)

POLL_SECONDS = 1.0


class DbProgress(TypedDict):
    #: de onde veio (nome da visão ou do evento de estágio)
    source: str
    phase: str | None
    done: int | None
    total: int | None
    percent: int | None
    #: motivo de não haver andamento medido (ex.: "stages_off"); None quando há ou não se aplica
    unavailable: str | None


class Fetcher(Protocol):
    def fetch_all(self, sql: str, params: tuple[Any, ...] = ()) -> list[tuple[Any, ...]]: ...

    def close(self) -> None: ...


# (visão, colunas: fase, feito, total)
_PG_VIEWS: tuple[tuple[str, str, str, str], ...] = (
    ("pg_stat_progress_vacuum", "phase", "heap_blks_scanned", "heap_blks_total"),
    ("pg_stat_progress_analyze", "phase", "sample_blks_scanned", "sample_blks_total"),
    ("pg_stat_progress_create_index", "phase", "blocks_done", "blocks_total"),
    ("pg_stat_progress_cluster", "phase", "heap_blks_scanned", "heap_blks_total"),
)

_MYSQL_STAGE = (
    "SELECT s.EVENT_NAME, s.WORK_COMPLETED, s.WORK_ESTIMATED "
    "FROM performance_schema.events_stages_current s "
    "JOIN performance_schema.threads t ON t.THREAD_ID = s.THREAD_ID "
    "WHERE t.PROCESSLIST_ID = %s"
)


_MYSQL_CONSUMER = (
    "SELECT ENABLED FROM performance_schema.setup_consumers WHERE NAME = 'events_stages_current'"
)


def percent_of(done: int | None, total: int | None) -> int | None:
    """Porcentagem de `done` em `total`; None quando o banco ainda não sabe o total."""
    if done is None or not total or total <= 0:
        return None
    return max(0, min(100, done * 100 // total))


def _int(value: Any) -> int | None:
    return int(value) if isinstance(value, int | float) else None


def read_postgres(session: Fetcher, pid: int) -> DbProgress | None:
    for view, phase_col, done_col, total_col in _PG_VIEWS:
        rows = session.fetch_all(
            f"SELECT {phase_col}, {done_col}, {total_col} FROM {view} WHERE pid = %s", (pid,)
        )
        if rows:
            phase, done, total = rows[0]
            done_n, total_n = _int(done), _int(total)
            return {
                "source": view,
                "phase": None if phase is None else str(phase),
                "done": done_n,
                "total": total_n,
                "percent": percent_of(done_n, total_n),
                "unavailable": None,
            }
    return None


def read_mysql(session: Fetcher, connection_id: int) -> DbProgress | None:
    rows = session.fetch_all(_MYSQL_STAGE, (connection_id,))
    if not rows:
        consumer = session.fetch_all(_MYSQL_CONSUMER)
        if consumer and str(consumer[0][0]).upper() != "YES":
            # o servidor não mede estágios: o app não liga isso sozinho (mexe no servidor todo)
            return {
                "source": "events_stages_current",
                "phase": None,
                "done": None,
                "total": None,
                "percent": None,
                "unavailable": "stages_off",
            }
        return None
    event, completed, estimated = rows[0]
    done_n, total_n = _int(completed), _int(estimated)
    return {
        "source": "events_stages_current",
        "phase": str(event).removeprefix("stage/"),
        "done": done_n,
        "total": total_n,
        "percent": percent_of(done_n, total_n),
        "unavailable": None,
    }


def backend_id(session: Fetcher, engine: str) -> int | None:
    """O id que o banco usa para a sessão que vai rodar o comando."""
    sql = "SELECT pg_backend_pid()" if engine == "postgresql" else "SELECT CONNECTION_ID()"
    rows = session.fetch_all(sql)
    return _int(rows[0][0]) if rows else None


def read(session: Fetcher, engine: str, target: int) -> DbProgress | None:
    reader = read_postgres if engine == "postgresql" else read_mysql
    return reader(session, target)


@contextlib.contextmanager
def watch(
    engine: str, opener: Callable[[], Fetcher], target: int | None, interval: float | None = None
) -> Iterator[None]:
    """Lê o andamento do banco em segundo plano enquanto o bloco roda.

    Só age se a interface pediu progresso (`run_id`); sem isso não abre sessão nenhuma. Qualquer
    falha da leitura é ignorada: o comando principal nunca depende dela.
    """
    run = progress.current()
    if run is None or target is None:
        yield
        return
    wait = POLL_SECONDS if interval is None else interval
    stop = threading.Event()

    def loop() -> None:
        session: Fetcher | None = None
        try:
            session = opener()
            while not stop.is_set():
                try:
                    run.set_db(read(session, engine, target))
                except Exception:
                    log.debug("leitura do andamento no banco falhou", exc_info=True)
                    run.set_db(None)
                stop.wait(wait)
        except Exception:
            log.debug("sessão de leitura do andamento não abriu", exc_info=True)
        finally:
            if session is not None:
                with contextlib.suppress(Exception):
                    session.close()

    thread = threading.Thread(target=loop, name="db-progress", daemon=True)
    thread.start()
    try:
        yield
    finally:
        stop.set()
        thread.join(timeout=3)
