"""Registro, em memória, das conexões ligadas e da sessão de leitura de cada uma."""

from __future__ import annotations

import datetime as dt
import logging
import threading
from collections.abc import Callable, Iterator
from contextlib import AbstractContextManager, contextmanager
from dataclasses import dataclass, field

from dbcheckup.dbaccess import DbAccessError, ErrorKind, Session

log = logging.getLogger(__name__)

SessionOpener = Callable[[str, bool, "int | None"], Session]
"""Abre uma sessão com a senha, `read_only` e o tempo limite (ms; None = padrão) dados."""

READ_SLOT = "read"


@dataclass
class _Slot:
    read_only: bool
    timeout_ms: int | None
    session: Session | None = None
    lock: threading.RLock = field(default_factory=threading.RLock)


@dataclass
class LiveConnection:
    id: int
    # senha só em memória: nunca vai para SQLite, arquivo ou log
    password: str = field(repr=False)
    opener: SessionOpener = field(repr=False)
    opened_at: dt.datetime = field(default_factory=lambda: dt.datetime.now(dt.UTC))
    _slots: dict[str, _Slot] = field(default_factory=dict, repr=False)
    _lock: threading.Lock = field(default_factory=threading.Lock, repr=False)

    def reading(self) -> AbstractContextManager[Session]:
        """A sessão somente leitura das abas, uma leitura por vez.

        Abre a sessão na primeira leitura (ou depois de um tempo limite que a fechou). Uma queda
        pelo banco (`CONNECTION_LOST`) sobe para quem chamou, que desliga a conexão.
        """
        return self.using(READ_SLOT, read_only=True)

    @contextmanager
    def using(
        self, name: str, *, read_only: bool, timeout_ms: int | None = None
    ) -> Iterator[Session]:
        """Uma sessão nomeada da conexão (ex.: a do editor SQL), aberta na primeira vez.

        Cada nome tem a própria sessão e o próprio lock: o editor não espera as abas. Pedir o
        mesmo nome com outro `read_only` ou tempo limite troca a sessão.
        """
        with self._lock:
            slot = self._slots.get(name)
            if slot is None or (slot.read_only, slot.timeout_ms) != (read_only, timeout_ms):
                if slot is not None:
                    _close_quietly(slot, self.id)
                slot = _Slot(read_only, timeout_ms)
                self._slots[name] = slot
        with slot.lock:
            if slot.session is not None and _is_closed(slot.session):
                _close_quietly(slot, self.id)
            if slot.session is None:
                slot.session = self.opener(self.password, read_only, timeout_ms)
            try:
                yield slot.session
            except DbAccessError:
                if _is_closed(slot.session):
                    _close_quietly(slot, self.id)
                raise

    def reopen(self, name: str = READ_SLOT) -> None:
        """Fecha a sessão nomeada; o próximo uso abre outra.

        Depois de uma intervenção que muda configuração lida só no início da sessão (ex.:
        `log_connections` no PostgreSQL), a leitura seguinte já vê o valor novo.
        """
        with self._lock:
            slot = self._slots.get(name)
        if slot is not None:
            with slot.lock:
                _close_quietly(slot, self.id)

    @property
    def backend_pid(self) -> int | None:
        """Id no servidor da sessão de leitura das abas."""
        slot = self._slots.get(READ_SLOT)
        session = slot.session if slot else None
        pid = getattr(session, "backend_pid", None) if session is not None else None
        return pid if isinstance(pid, int) else None

    def close(self) -> None:
        with self._lock:
            slots = list(self._slots.values())
            self._slots.clear()
            self.password = ""
        for slot in slots:
            with slot.lock:
                _close_quietly(slot, self.id)


def _close_quietly(slot: _Slot, connection_id: int) -> None:
    if slot.session is not None:
        try:
            slot.session.close()
        except Exception:
            log.debug("falha ao fechar a sessão da conexão %s", connection_id, exc_info=True)
    slot.session = None


def _is_closed(session: Session | None) -> bool:
    return session is None or bool(getattr(session, "closed", False))


class LiveConnections:
    """Conexões ligadas neste processo, por id da conexão salva."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._live: dict[int, LiveConnection] = {}
        self._dropped: dict[int, str] = {}

    def open(self, connection_id: int, password: str, opener: SessionOpener) -> LiveConnection:
        """Liga (ou religa, com a senha nova) a conexão."""
        live = LiveConnection(connection_id, password, opener)
        with self._lock:
            old = self._live.pop(connection_id, None)
            self._live[connection_id] = live
            self._dropped.pop(connection_id, None)
        if old:
            old.close()
        return live

    def close(self, connection_id: int) -> bool:
        """Desliga: fecha a sessão e apaga a senha da memória."""
        with self._lock:
            live = self._live.pop(connection_id, None)
            self._dropped.pop(connection_id, None)
        if live:
            live.close()
        return live is not None

    def drop(self, connection_id: int, detail: str) -> None:
        """O banco derrubou a conexão: desliga e guarda o motivo para a interface."""
        with self._lock:
            live = self._live.pop(connection_id, None)
            self._dropped[connection_id] = detail
        if live:
            live.close()
        log.info("conexão %s derrubada pelo banco", connection_id)

    def get(self, connection_id: int) -> LiveConnection | None:
        with self._lock:
            return self._live.get(connection_id)

    def password(self, connection_id: int) -> str | None:
        live = self.get(connection_id)
        return live.password if live else None

    def is_live(self, connection_id: int) -> bool:
        return self.get(connection_id) is not None

    def dropped(self, connection_id: int) -> str | None:
        with self._lock:
            return self._dropped.get(connection_id)

    def ids(self) -> list[int]:
        with self._lock:
            return sorted(self._live)

    def close_all(self) -> None:
        with self._lock:
            items = list(self._live.values())
            self._live.clear()
            self._dropped.clear()
        for live in items:
            live.close()


_registry = LiveConnections()


def live_connections() -> LiveConnections:
    return _registry


def is_connection_lost(exc: DbAccessError) -> bool:
    return exc.kind == ErrorKind.CONNECTION_LOST
