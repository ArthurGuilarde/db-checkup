"""Progresso de um diagnóstico em andamento.

A ponte é de pedido e resposta, então o progresso é lido por consulta: a interface manda um
`run_id` junto do comando (o registro de comandos o retira dos parâmetros e abre a execução), e
enquanto o comando roda ela pergunta `progress.get(run_id)` e pode pedir `progress.cancel(run_id)`.
O executor de regras avisa cada regra que começa e termina; o cancelamento vale entre regras
(uma consulta já enviada ao banco termina antes).
"""

from __future__ import annotations

import contextlib
import contextvars
import threading
import time
from collections.abc import Iterator, Mapping
from dataclasses import dataclass, field
from typing import Any, TypedDict

# execuções terminadas ficam um tempo para a interface ler o fim; as mais velhas são esquecidas
KEEP_FINISHED_SECONDS = 120.0
MAX_RUNS = 100


class ProgressInfo(TypedDict):
    run_id: str
    total: int
    done: int
    percent: int
    rule_id: str | None
    title: dict[str, str] | None
    technical_term: str | None
    elapsed_ms: int
    finished: bool
    cancelled: bool
    #: etapa atual de um comando com mais de uma (ex.: exportar relatório: read, format)
    stage: str | None
    #: comando SQL em execução (intervenções e Executar) e sua posição na lista
    command: str | None
    command_index: int
    command_total: int
    #: andamento real informado pelo banco, quando existe (dbprogress.DbProgress)
    db: dict[str, Any] | None


@dataclass
class Run:
    run_id: str
    total: int = 0
    done: int = 0
    rule_id: str | None = None
    title: dict[str, str] | None = None
    technical_term: str | None = None
    started: float = field(default_factory=time.monotonic)
    ended: float | None = None
    finished: bool = False
    cancelled: bool = False
    stage: str | None = None
    command: str | None = None
    command_index: int = 0
    command_total: int = 0
    db: dict[str, Any] | None = None

    def begin_command(self, sql: str, index: int, total: int) -> None:
        self.command = sql
        self.command_index = index
        self.command_total = total
        self.db = None

    def set_db(self, info: Mapping[str, Any] | None) -> None:
        self.db = None if info is None else dict(info)

    def start_rules(self, total: int) -> None:
        # um comando pode rodar mais de uma leva de regras: os totais se somam
        self.total += total

    def begin_rule(self, rule: dict[str, Any] | Any) -> None:
        self.rule_id = rule["id"]
        self.title = dict(rule["title"])
        self.technical_term = rule.get("technical_term")

    def end_rule(self) -> None:
        self.done += 1

    def info(self) -> ProgressInfo:
        end = self.ended if self.ended is not None else time.monotonic()
        percent = 100 if self.finished else (self.done * 100 // self.total if self.total else 0)
        return {
            "run_id": self.run_id,
            "total": self.total,
            "done": self.done,
            "percent": min(percent, 100),
            "rule_id": None if self.finished else self.rule_id,
            "title": None if self.finished else self.title,
            "technical_term": None if self.finished else self.technical_term,
            "elapsed_ms": int((end - self.started) * 1000),
            "finished": self.finished,
            "cancelled": self.cancelled,
            "stage": None if self.finished else self.stage,
            "command": None if self.finished else self.command,
            "command_index": self.command_index,
            "command_total": self.command_total,
            "db": None if self.finished else self.db,
        }


_runs: dict[str, Run] = {}
_lock = threading.Lock()
_current: contextvars.ContextVar[Run | None] = contextvars.ContextVar(
    "diagnostic_run", default=None
)


def current() -> Run | None:
    """A execução do comando que está rodando nesta thread, se a interface pediu progresso."""
    return _current.get()


def set_stage(stage: str) -> None:
    """Marca a etapa do comando em andamento (sem efeito sem progresso pedido)."""
    run = _current.get()
    if run is not None:
        run.stage = stage


def _prune(now: float) -> None:
    for key in [
        k for k, r in _runs.items() if r.ended is not None and now - r.ended > KEEP_FINISHED_SECONDS
    ]:
        del _runs[key]
    while len(_runs) > MAX_RUNS:
        del _runs[next(iter(_runs))]


@contextlib.contextmanager
def track(run_id: str | None) -> Iterator[Run | None]:
    """Abre o acompanhamento de um comando; sem `run_id` não faz nada."""
    if not run_id:
        yield None
        return
    run = Run(run_id)
    with _lock:
        _prune(time.monotonic())
        _runs[run_id] = run
    token = _current.set(run)
    try:
        yield run
    finally:
        _current.reset(token)
        run.ended = time.monotonic()
        run.finished = True


def get(run_id: str) -> ProgressInfo | None:
    with _lock:
        run = _runs.get(run_id)
    return run.info() if run else None


def cancel(run_id: str) -> bool:
    """Pede para parar antes da próxima regra. False se a execução não existe mais."""
    with _lock:
        run = _runs.get(run_id)
    if run is None or run.finished:
        return False
    run.cancelled = True
    return True
