"""Thread de escuta por conjunto de tabelas.

Igual à amostragem de clientes: com a conexão ligada, a cada intervalo lê quem toca as
tabelas do conjunto e grava no banco local. Intervalo, guarda e limite de linhas são os mesmos
do histórico de clientes (preferências `sampling.*`).
"""

from __future__ import annotations

import datetime as dt
import logging
import threading
from collections.abc import Callable
from typing import TypedDict

from dbcheckup.dbaccess import DbAccessError, Session
from dbcheckup.listen.io import IoCounters, deltas, read_io
from dbcheckup.listen.reading import collect
from dbcheckup.listen.store import ListenSet, ListenStore
from dbcheckup.sampling import SamplingSettings

log = logging.getLogger(__name__)


class ListenerStatus(TypedDict):
    set_id: int
    running: bool
    started_at: str | None
    last_read_at: str | None
    reads: int
    events: int
    io_rows: int
    notes: list[str]
    last_error: str | None


def _now() -> dt.datetime:
    return dt.datetime.now(dt.UTC)


def _iso(moment: dt.datetime | None) -> str | None:
    return moment.isoformat(timespec="seconds") if moment else None


class Listener:
    def __init__(
        self,
        listen_set: ListenSet,
        opener: Callable[[], Session],
        store: ListenStore,
        settings: Callable[[], SamplingSettings],
        *,
        now: Callable[[], dt.datetime] = _now,
    ) -> None:
        self.set = listen_set
        self._opener = opener
        self._store = store
        self._settings = settings
        self._now = now
        self._stop = threading.Event()
        self._session: Session | None = None
        self._thread: threading.Thread | None = None
        self.started_at: dt.datetime | None = None
        self.last_read_at: dt.datetime | None = None
        self.reads = 0
        self.events = 0
        self.io_rows = 0
        self._io: dict[str, IoCounters] | None = None
        self.notes: list[str] = []
        self.last_error: str | None = None

    def start(self) -> None:
        self.started_at = self._now()
        self._thread = threading.Thread(
            target=self._run, name=f"listener-{self.set['id']}", daemon=True
        )
        self._thread.start()

    def stop(self, timeout: float = 5.0) -> None:
        self._stop.set()
        if self._thread and self._thread is not threading.current_thread():
            self._thread.join(timeout)

    @property
    def running(self) -> bool:
        return bool(self._thread and self._thread.is_alive() and not self._stop.is_set())

    def read_once(self) -> None:
        """Uma rodada: lê, grava e limpa. Erros do banco ficam em `last_error`."""
        settings = self._settings()
        try:
            if self._session is None:
                self._session = self._opener()
            found = collect(self._session, self.set["tables"])
        except DbAccessError as exc:
            self.last_error = exc.kind
            log.info("escuta %s falhou: %s", self.set["id"], exc.detail)
            self._close_session()
            return
        now = self._now()
        notes = list(found["notes"])
        notes += self._read_io(now)
        self.events += self._store.record(self.set["id"], now, found["events"])
        self._store.purge(now, settings["retention_days"])
        self._store.enforce_limit(settings["max_rows"])
        self.notes = notes
        self.last_read_at = now
        self.reads += 1
        self.last_error = None

    def _read_io(self, now: dt.datetime) -> list[str]:
        """Grava quanto cada tabela leu e escreveu desde a leitura anterior."""
        assert self._session is not None
        try:
            after = read_io(self._session, self.set["tables"])
        except DbAccessError:
            self._io = None
            return ["io_unavailable"]
        self.io_rows += self._store.record_io(self.set["id"], now, deltas(self._io, after))
        self._io = after
        return []

    def status(self) -> ListenerStatus:
        return {
            "set_id": self.set["id"],
            "running": self.running,
            "started_at": _iso(self.started_at),
            "last_read_at": _iso(self.last_read_at),
            "reads": self.reads,
            "events": self.events,
            "io_rows": self.io_rows,
            "notes": self.notes,
            "last_error": self.last_error,
        }

    def _close_session(self) -> None:
        if self._session is not None:
            try:
                self._session.close()
            except Exception:
                log.debug("falha ao fechar a sessão da escuta", exc_info=True)
        self._session = None

    def _run(self) -> None:
        try:
            while not self._stop.is_set():
                try:
                    self.read_once()
                except Exception:
                    log.exception("escuta %s falhou", self.set["id"])
                    self.last_error = "listen_failed"
                    self._close_session()
                self._stop.wait(self._settings()["interval_seconds"])
        finally:
            self._close_session()


class ListenerManager:
    """Uma escuta por conjunto ligado."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._listeners: dict[int, Listener] = {}

    def start(self, listener: Listener) -> None:
        with self._lock:
            old = self._listeners.pop(listener.set["id"], None)
            self._listeners[listener.set["id"]] = listener
        if old:
            old.stop()
        listener.start()

    def stop(self, set_id: int) -> bool:
        with self._lock:
            listener = self._listeners.pop(set_id, None)
        if listener:
            listener.stop()
        return listener is not None

    def stop_connection(self, connection_id: int) -> int:
        """Para todas as escutas da conexão (Desconectar, editar, apagar). Devolve quantas."""
        with self._lock:
            ids = [i for i, x in self._listeners.items() if x.set["connection_id"] == connection_id]
        return sum(self.stop(i) for i in ids)

    def stop_all(self) -> None:
        with self._lock:
            listeners = list(self._listeners.values())
            self._listeners.clear()
        for listener in listeners:
            listener.stop()

    def get(self, set_id: int) -> Listener | None:
        with self._lock:
            return self._listeners.get(set_id)

    def running_ids(self) -> list[int]:
        with self._lock:
            return sorted(self._listeners)


_manager = ListenerManager()


def listener_manager() -> ListenerManager:
    return _manager
