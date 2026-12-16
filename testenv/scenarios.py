"""Cenários que criam situações para as telas de diagnóstico, no ambiente de teste.

Uso (na raiz do repositório, com o ambiente de pé):
    uv run python -m testenv.scenarios lock --engine postgresql --seconds 120
    uv run python -m testenv.scenarios long --engine mysql --seconds 60
    uv run python -m testenv.scenarios idle --engine postgresql

Cenários:
    lock  uma sessão segura a linha de um pedido numa transação aberta e outra espera por ela
          (bloqueio: quem bloqueia quem, há quanto tempo, em qual objeto);
    long  uma consulta demorada (pg_sleep / SLEEP) roda durante o tempo pedido (sessão longa);
    idle  uma sessão abre transação, mexe numa linha e fica parada (idle in transaction).
Ctrl+C encerra antes do tempo; ao sair, tudo é desfeito (rollback), nada muda nos dados.
"""

from __future__ import annotations

import argparse
import contextlib
import sys
import threading
import time
from collections.abc import Callable, Iterator
from typing import Any

import psycopg
import pymysql

from testenv import settings
from testenv.settings import SampleDatabase

LOCKED_ORDER_ID = 1


class _PgSession:
    def __init__(self, db: SampleDatabase, name: str) -> None:
        self._conn = psycopg.connect(
            host=db.host,
            port=db.port,
            user=db.user,
            password=db.password,
            dbname=db.database,
            application_name=f"dbcheckup-scenario-{name}",
            connect_timeout=5,
        )

    def execute(self, sql: str) -> None:
        self._conn.execute(sql)

    def rollback(self) -> None:
        self._conn.rollback()

    def close(self) -> None:
        self._conn.close()

    def cancel(self) -> None:
        self._conn.cancel_safe()


class _MySqlSession:
    def __init__(self, db: SampleDatabase, name: str) -> None:
        self._conn = pymysql.connect(
            host=db.host,
            port=db.port,
            user=db.user,
            password=db.password,
            database=db.database,
            connect_timeout=5,
            autocommit=False,
            program_name=f"dbcheckup-scenario-{name}",
        )
        self.thread_id: int = self._conn.thread_id()  # type: ignore[no-untyped-call]

    def execute(self, sql: str) -> None:
        with self._conn.cursor() as cursor:
            cursor.execute(sql)

    def rollback(self) -> None:
        self._conn.rollback()

    def close(self) -> None:
        self._conn.close()


def database(engine: str) -> SampleDatabase:
    if engine == "postgresql":
        return settings.postgres()
    if engine == "mysql":
        return settings.mysql()
    raise ValueError(f"banco desconhecido: {engine}")


def open_session(db: SampleDatabase, name: str) -> _PgSession | _MySqlSession:
    return _PgSession(db, name) if db.engine == "postgresql" else _MySqlSession(db, name)


def _quietly(action: Callable[[], Any]) -> None:
    with contextlib.suppress(Exception):
        action()


def _sleep_sql(db: SampleDatabase, seconds: float) -> str:
    if db.engine == "postgresql":
        return f"SELECT pg_sleep({seconds})"
    return f"SELECT SLEEP({seconds})"


def _lock_wait_sql(db: SampleDatabase) -> str:
    if db.engine == "postgresql":
        return "SET lock_timeout = 0; UPDATE orders SET status = 'paid' WHERE id = 1"
    return "UPDATE orders SET status = 'paid' WHERE id = 1"


@contextlib.contextmanager
def lock(db: SampleDatabase, seconds: float) -> Iterator[None]:
    """Sessão "blocker" segura o pedido 1; sessão "waiter" espera por ele em outra thread."""
    blocker = open_session(db, "blocker")
    waiter = open_session(db, "waiter")
    if isinstance(waiter, _MySqlSession):
        # espera tanto quanto o cenário, para o bloqueio ficar visível o tempo todo
        waiter.execute(f"SET SESSION innodb_lock_wait_timeout = {max(1, int(seconds) + 5)}")
    blocker.execute(
        f"UPDATE orders SET status = 'shipped' WHERE id = {LOCKED_ORDER_ID}"
    )  # transação aberta
    thread = threading.Thread(target=_quietly, args=(lambda: waiter.execute(_lock_wait_sql(db)),))
    thread.start()
    try:
        yield
    finally:
        _quietly(blocker.rollback)  # libera o waiter
        thread.join(timeout=10)
        _quietly(waiter.rollback)
        _quietly(blocker.close)
        _quietly(waiter.close)


@contextlib.contextmanager
def long_query(db: SampleDatabase, seconds: float) -> Iterator[None]:
    """Uma consulta lenta roda em outra thread durante o cenário."""
    session = open_session(db, "long")
    thread = threading.Thread(
        target=_quietly, args=(lambda: session.execute(_sleep_sql(db, seconds)),)
    )
    thread.start()
    try:
        yield
    finally:
        if isinstance(session, _PgSession):
            _quietly(session.cancel)
        else:
            killer = open_session(db, "killer")
            _quietly(lambda: killer.execute(f"KILL QUERY {session.thread_id}"))
            _quietly(killer.close)
        thread.join(timeout=10)
        _quietly(session.rollback)
        _quietly(session.close)


@contextlib.contextmanager
def idle_in_transaction(db: SampleDatabase, seconds: float) -> Iterator[None]:
    """Transação aberta, com uma linha alterada, e a sessão parada."""
    session = open_session(db, "idle")
    session.execute("UPDATE products SET stock = stock WHERE id = 1")
    try:
        yield
    finally:
        _quietly(session.rollback)
        _quietly(session.close)


SCENARIOS = {"lock": lock, "long": long_query, "idle": idle_in_transaction}


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m testenv.scenarios", description=__doc__)
    parser.add_argument("scenario", choices=sorted(SCENARIOS))
    parser.add_argument("--engine", choices=["postgresql", "mysql"], default="postgresql")
    parser.add_argument("--seconds", type=float, default=120.0)
    args = parser.parse_args(argv)
    db = database(args.engine)
    if not db.is_up():
        print(
            f"{db.engine} não responde em {db.host}:{db.port}. Suba o ambiente:\n"
            "  docker compose -f testenv/compose.yaml up -d --wait",
            file=sys.stderr,
        )
        return 2
    with SCENARIOS[args.scenario](db, args.seconds):
        print(
            f"cenário '{args.scenario}' ativo em {db.engine} por {args.seconds:.0f}s (Ctrl+C sai)"
        )
        with contextlib.suppress(KeyboardInterrupt):
            time.sleep(args.seconds)
    print("cenário encerrado, tudo desfeito")
    return 0


if __name__ == "__main__":
    sys.exit(main())
