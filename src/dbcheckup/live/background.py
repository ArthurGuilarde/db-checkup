"""Comandos do editor SQL que passaram do tempo limite e seguem em segundo plano.

No MySQL o tempo limite do servidor (`MAX_EXECUTION_TIME`) só vale para SELECT. Um comando de
escrita que demora não é parado: `run_with_limit` roda o lote numa thread, espera até o limite
(contado por comando de escrita) e, se passar, devolve logo o que já terminou. A thread continua
na própria sessão, que sai do slot do editor, até o banco responder; os comandos seguintes do
lote não rodam. O resultado real fica num registro em memória (`background_runs()`), que a
interface consulta e que some quando o app fecha (o comando continua no servidor).
"""

from __future__ import annotations

import contextvars
import datetime as dt
import logging
import threading
import time
import uuid
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any, Literal, TypedDict, cast

from dbcheckup.dbaccess import CommandSession, DbAccessError, ErrorKind
from dbcheckup.editor import classify, run_statements
from dbcheckup.editor.runner import EditorRun, StatementResult
from dbcheckup.live.registry import LiveConnection

log = logging.getLogger(__name__)

State = Literal["running", "done", "failed", "stopped"]

#: folga além do limite: um comando que o próprio servidor corta no limite ainda responde a tempo
GRACE_S = 0.5
POLL_S = 0.05
#: quantos comandos terminados ficam no registro
MAX_FINISHED = 50


class BackgroundNotice(TypedDict):
    """O que `editor.run` devolve sobre o comando que foi para segundo plano."""

    job_id: str
    sql: str
    #: posição do comando no lote (a partir de 0)
    index: int
    started_at: str
    #: quantos comandos seguintes não vão rodar
    skipped: int
    limit_s: int


class BackgroundJob(BackgroundNotice):
    connection_id: int
    connection_name: str
    state: State
    elapsed_ms: int
    duration_ms: int | None
    result: StatementResult | None
    stop_requested: bool


@dataclass
class Job:
    job_id: str
    connection_id: int
    connection_name: str
    sql: str
    index: int
    started_at: str
    started: float
    skipped: int
    limit_s: int
    #: id da sessão no servidor, para o Parar
    pid: int
    #: o que quem criou precisa para parar (dados da conexão sem segredo ficam na ponte)
    context: Any = field(repr=False, default=None)
    state: State = "running"
    duration_ms: int | None = None
    result: StatementResult | None = None
    stop_requested: bool = False

    def notice(self) -> BackgroundNotice:
        return {
            "job_id": self.job_id,
            "sql": self.sql,
            "index": self.index,
            "started_at": self.started_at,
            "skipped": self.skipped,
            "limit_s": self.limit_s,
        }

    def info(self) -> BackgroundJob:
        elapsed = (
            self.duration_ms
            if self.duration_ms is not None
            else int((time.monotonic() - self.started) * 1000)
        )
        return {
            **self.notice(),
            "connection_id": self.connection_id,
            "connection_name": self.connection_name,
            "state": self.state,
            "elapsed_ms": elapsed,
            "duration_ms": self.duration_ms,
            "result": self.result,
            "stop_requested": self.stop_requested,
        }


class BackgroundRuns:
    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._jobs: dict[str, Job] = {}

    def add(self, job: Job) -> None:
        with self._lock:
            finished = [k for k, j in self._jobs.items() if j.state != "running"]
            for key in finished[: max(0, len(finished) - MAX_FINISHED + 1)]:
                del self._jobs[key]
            self._jobs[job.job_id] = job

    def get(self, job_id: str) -> Job | None:
        with self._lock:
            return self._jobs.get(job_id)

    def list(self, connection_id: int | None = None) -> list[Job]:
        with self._lock:
            jobs = list(self._jobs.values())
        return [j for j in jobs if connection_id is None or j.connection_id == connection_id]

    def dismiss(self, job_id: str) -> bool:
        """Esquece um comando terminado. False se não existe ou ainda está rodando."""
        with self._lock:
            job = self._jobs.get(job_id)
            if job is None or job.state == "running":
                return False
            del self._jobs[job_id]
            return True

    def clear(self) -> None:
        with self._lock:
            self._jobs.clear()


_runs = BackgroundRuns()


def background_runs() -> BackgroundRuns:
    return _runs


@dataclass
class _Current:
    index: int
    sql: str
    started: float
    started_at: str
    write: bool


OnFinish = Callable[[Job, list[StatementResult], int], None]
"""Recebe o comando terminado, os resultados do lote que rodaram e a duração total (ms)."""


def run_with_limit(  # noqa: PLR0913, PLR0915
    live: LiveConnection,
    slot: str,
    timeout_ms: int,
    statements: list[str],
    max_rows: int,
    *,
    connection_name: str,
    context: Any,
    on_finish: OnFinish,
) -> tuple[EditorRun, BackgroundNotice | None]:
    """Roda o lote numa sessão que escreve; o que passar do limite segue em segundo plano.

    Devolve o resultado do que terminou e o aviso do comando que continua (None quando tudo
    terminou a tempo). `on_finish` roda uma única vez, na thread do comando, e só para o que foi
    para segundo plano. Erros de conexão antes disso sobem como em `run_statements`.
    """
    limit_s = timeout_ms / 1000
    state = threading.Lock()
    detach = threading.Event()
    done = threading.Event()
    results: list[StatementResult] = []
    current: _Current | None = None
    session: CommandSession | None = None
    job: Job | None = None
    finished = False
    outcome: EditorRun | None = None
    error: BaseException | None = None
    started = time.monotonic()

    def wait_for_server(unbounded: bool) -> None:
        setter = getattr(session, "wait_for_server", None)
        if callable(setter) and not getattr(session, "closed", False):
            setter(unbounded)

    def before(index: int, sql: str) -> bool:
        nonlocal current
        write = classify(sql).kind == "write"
        with state:
            if detach.is_set():
                return False
            wait_for_server(write)
            now = dt.datetime.now(dt.UTC).isoformat(timespec="seconds")
            current = _Current(index, sql, time.monotonic(), now, write)
        return True

    def after(_index: int, result: StatementResult) -> None:
        nonlocal current
        with state:
            results.append(result)
            current = None

    def work() -> None:
        nonlocal session, outcome, error, finished
        try:
            with live.using(slot, read_only=False, timeout_ms=timeout_ms, detach=detach) as opened:
                session = cast(CommandSession, opened)
                try:
                    outcome = run_statements(
                        session, statements, max_rows, before=before, after=after
                    )
                finally:
                    with state:
                        finished = True
                    wait_for_server(False)
        except BaseException as exc:
            error = exc
        finally:
            with state:
                finished = True
            if job is not None:
                _finish(job, results, error, int((time.monotonic() - started) * 1000), on_finish)
            done.set()

    # a thread herda o contexto: o andamento (run_id) e o Parar da barra continuam valendo
    context_copy = contextvars.copy_context()
    threading.Thread(
        target=context_copy.run, args=(work,), name="dbcheckup-editor", daemon=True
    ).start()

    while not done.wait(POLL_S):
        with state:
            if finished or current is None or not current.write:
                continue
            if time.monotonic() - current.started < limit_s + GRACE_S:
                continue
            job = Job(
                job_id=uuid.uuid4().hex,
                connection_id=live.id,
                connection_name=connection_name,
                sql=current.sql,
                index=current.index,
                started_at=current.started_at,
                started=current.started,
                skipped=len(statements) - current.index - 1,
                limit_s=round(limit_s),
                pid=int(getattr(session, "backend_pid", 0)),
                context=context,
            )
            _runs.add(job)
            detach.set()
            partial: EditorRun = {
                "results": list(results),
                "duration_ms": int((time.monotonic() - started) * 1000),
                "stopped": False,
                "cancelled": False,
            }
            return partial, job.notice()

    if error is not None:
        raise error
    assert outcome is not None
    return outcome, None


def _finish(
    job: Job,
    results: list[StatementResult],
    error: BaseException | None,
    total_ms: int,
    on_finish: OnFinish,
) -> None:
    """Guarda o resultado real do comando em segundo plano e avisa quem criou."""
    duration_ms = int((time.monotonic() - job.started) * 1000)
    if len(results) <= job.index:
        # a sessão caiu (ou algo inesperado): não há resposta do banco para este comando
        if isinstance(error, DbAccessError):
            failure = (error.kind, error.message, error.detail)
        else:
            log.error("comando em segundo plano terminou sem resposta", exc_info=error)
            failure = (ErrorKind.QUERY_FAILED, "Erro inesperado ao rodar o comando.", str(error))
        results.append(
            {
                "sql": job.sql,
                "columns": [],
                "rows": [],
                "row_count": 0,
                "truncated": False,
                "duration_ms": duration_ms,
                "error": {"code": failure[0], "message": failure[1], "detail": failure[2]},
            }
        )
    result = results[job.index]
    job.result = result
    job.duration_ms = result["duration_ms"]
    state: State = "done"
    if result["error"] is not None:
        stopped = job.stop_requested and result["error"]["code"] == ErrorKind.CANCELLED
        state = "stopped" if stopped else "failed"
    try:
        on_finish(job, results, total_ms)
    except Exception:
        log.exception("não consegui registrar o fim do comando em segundo plano")
    # por último: quem vê o estado final já encontra o registro no histórico
    job.state = state
