"""Parar um comando que a ponte está rodando, pelo `run_id` da interface.

Um comando de ponte que roda algo demorado no banco registra a sessão enquanto ela trabalha:

    with cancellable(None, record, password, session):
        session.fetch_all(sql)

- `run_id`: o da execução acompanhada; `None` usa o que a interface mandou junto do comando
  (`progress.current()`). Sem nenhum, não registra nada.
- `record`: a conexão salva (diz o banco e onde ele está); `password`: a senha em uso, que fica
  só em memória enquanto o bloco roda.
- `session`: a sessão que vai rodar o comando (precisa de `backend_pid`).

O comando `commands.cancel {run_id}` chama `cancel`: marca a execução como cancelada (quem roda
vários comandos confere `progress.current().cancelled` e não manda os seguintes) e, por uma
sessão curta, manda `KILL QUERY` (MySQL) ou `pg_cancel_backend` (PostgreSQL) para cada sessão
registrada naquele `run_id`. O comando interrompido volta como `DbAccessError(CANCELLED)`.
"""

from __future__ import annotations

import contextlib
import threading
from collections.abc import Callable, Iterator
from dataclasses import dataclass, field
from typing import Any

from dbcheckup.connections import ConnectionRecord
from dbcheckup.dbaccess import ConnectionParams, Session, open_session
from dbcheckup.diagnostics import progress

#: tempo limite da sessão curta que manda parar
CANCEL_TIMEOUT_MS = 5_000


@dataclass(frozen=True)
class Target:
    """Onde mandar o Parar: os dados da conexão no momento em que o comando começou."""

    params: ConnectionParams = field(repr=False)
    pid: int


def target_for(record: ConnectionRecord, password: str, pid: int) -> Target:
    params = ConnectionParams(
        engine=record["engine"],  # type: ignore[arg-type]
        host=record["host"],
        port=record["port"],
        username=record["username"],
        password=password,
        database=record["database"],
        read_only=True,
        statement_timeout_ms=CANCEL_TIMEOUT_MS,
    )
    return Target(params, pid)


def kill_query(target: Target, opener: Callable[[ConnectionParams], Session]) -> None:
    """Manda parar o comando da sessão `target.pid` (a sessão continua aberta no servidor)."""
    sql = (
        f"SELECT pg_cancel_backend({int(target.pid)})"
        if target.params.engine == "postgresql"
        else f"KILL QUERY {int(target.pid)}"
    )
    killer = opener(target.params)
    try:
        killer.query(sql)
    finally:
        killer.close()


_running: dict[str, list[Target]] = {}
_lock = threading.Lock()


@contextlib.contextmanager
def cancellable(
    run_id: str | None, record: ConnectionRecord, password: str, session: Any
) -> Iterator[None]:
    """Enquanto o bloco roda, `commands.cancel` para o comando de `session` (ver o módulo)."""
    if run_id is None:
        tracked = progress.current()
        run_id = tracked.run_id if tracked is not None else None
    pid = getattr(session, "backend_pid", None)
    if not run_id or not isinstance(pid, int):
        yield
        return
    target = target_for(record, password, pid)
    with _lock:
        _running.setdefault(run_id, []).append(target)
    try:
        yield
    finally:
        with _lock:
            left = [t for t in _running.get(run_id, []) if t is not target]
            if left:
                _running[run_id] = left
            else:
                _running.pop(run_id, None)


def cancel(run_id: str, opener: Callable[[ConnectionParams], Session] = open_session) -> int:
    """Para o que estiver rodando para `run_id`; devolve quantos pedidos foram ao banco."""
    progress.cancel(run_id)
    with _lock:
        targets = list(_running.get(run_id, []))
    for target in targets:
        kill_query(target, opener)
    return len(targets)
