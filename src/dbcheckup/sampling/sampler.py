"""Thread de amostragem por conexão ligada."""

from __future__ import annotations

import datetime as dt
import logging
import threading
from collections.abc import Callable
from typing import Protocol, TypedDict

from dbcheckup.clients import ClientSession, read_clients
from dbcheckup.dbaccess import DbAccessError, Session
from dbcheckup.sampling.store import SampleStore, SamplingSettings

log = logging.getLogger(__name__)

# a cada tantas rodadas (30 s => 1 h) roda a compactação e o limite de tamanho
MAINTENANCE_EVERY = 120


class Tracker(Protocol):
    """Quem pega carona na rodada da amostragem, com a mesma sessão (acompanhar consulta)."""

    def collect(
        self, session: Session, now: dt.datetime, sessions: list[ClientSession]
    ) -> None: ...

    def maintain(
        self, now: dt.datetime, retention_days: int, max_rows: int, *, full: bool = False
    ) -> None: ...


class SamplerStatus(TypedDict):
    running: bool
    interval_seconds: int
    retention_days: int
    started_at: str | None
    last_sample_at: str | None
    samples: int
    last_error: str | None


def _now() -> dt.datetime:
    return dt.datetime.now(dt.UTC)


def _iso(moment: dt.datetime | None) -> str | None:
    return moment.isoformat(timespec="seconds") if moment else None


class Sampler:
    """Lê os clientes a cada intervalo, grava e limpa as amostras velhas, até `stop()`.

    A sessão fica aberta entre as leituras; se cair, é reaberta na próxima rodada. O intervalo e
    a guarda são lidos a cada rodada, então mudar a preferência vale sem reiniciar.
    """

    def __init__(  # noqa: PLR0913
        self,
        connection_id: int,
        opener: Callable[[], Session],
        store: SampleStore,
        settings: Callable[[], SamplingSettings],
        *,
        now: Callable[[], dt.datetime] = _now,
        tracker: Tracker | None = None,
    ) -> None:
        self.connection_id = connection_id
        self.tracker = tracker
        self._opener = opener
        self._store = store
        self._settings = settings
        self._now = now
        self._stop = threading.Event()
        self._session: Session | None = None
        self._thread: threading.Thread | None = None
        self.started_at: dt.datetime | None = None
        self.last_sample_at: dt.datetime | None = None
        self.samples = 0
        self.last_error: str | None = None

    def start(self) -> None:
        self.started_at = self._now()
        self._thread = threading.Thread(
            target=self._run, name=f"sampler-{self.connection_id}", daemon=True
        )
        self._thread.start()

    def stop(self, timeout: float = 5.0) -> None:
        self._stop.set()
        if self._thread and self._thread is not threading.current_thread():
            self._thread.join(timeout)

    @property
    def running(self) -> bool:
        return bool(self._thread and self._thread.is_alive() and not self._stop.is_set())

    def sample_once(self) -> None:
        """Uma rodada: lê, grava e limpa. Erros do banco ficam em `last_error`."""
        settings = self._settings()
        try:
            if self._session is None:
                self._session = self._opener()
            clients = read_clients(self._session)
        except DbAccessError as exc:
            self.last_error = exc.kind
            log.info("amostragem da conexão %s falhou: %s", self.connection_id, exc.detail)
            self._close_session()
            return
        now = self._now()
        self._store.record(self.connection_id, now, clients["sessions"])
        # retenção a cada rodada (barata); compactação e limite de linhas de tempos em tempos
        self._store.purge(now, settings["retention_days"])
        if self.samples % MAINTENANCE_EVERY == 0:
            self._store.maintain(now, settings["retention_days"], settings["max_rows"])
        self._track(now, clients["sessions"], settings)
        self.last_sample_at = now
        self.samples += 1
        self.last_error = None

    def _track(
        self, now: dt.datetime, sessions: list[ClientSession], settings: SamplingSettings
    ) -> None:
        """A coleta do acompanhamento nunca derruba nem atrasa o histórico de clientes."""
        if self.tracker is None or self._session is None:
            return
        try:
            self.tracker.collect(self._session, now, sessions)
            self.tracker.maintain(
                now,
                settings["retention_days"],
                settings["max_rows"],
                full=self.samples % MAINTENANCE_EVERY == 0,
            )
        except Exception:
            log.exception("coleta do acompanhamento da conexão %s falhou", self.connection_id)

    def status(self) -> SamplerStatus:
        settings = self._settings()
        return {
            "running": self.running,
            "interval_seconds": settings["interval_seconds"],
            "retention_days": settings["retention_days"],
            "started_at": _iso(self.started_at),
            "last_sample_at": _iso(self.last_sample_at),
            "samples": self.samples,
            "last_error": self.last_error,
        }

    def _close_session(self) -> None:
        if self._session is not None:
            try:
                self._session.close()
            except Exception:
                log.debug("falha ao fechar a sessão de amostragem", exc_info=True)
        self._session = None

    def _run(self) -> None:
        try:
            while not self._stop.is_set():
                try:
                    self.sample_once()
                except Exception:
                    # nada derruba a thread: registra e tenta na próxima rodada
                    log.exception("amostragem da conexão %s falhou", self.connection_id)
                    self.last_error = "sampling_failed"
                    self._close_session()
                self._stop.wait(self._settings()["interval_seconds"])
        finally:
            self._close_session()


class SamplerManager:
    """Uma amostragem por conexão ligada."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._samplers: dict[int, Sampler] = {}

    def start(self, sampler: Sampler) -> None:
        """Troca a amostragem da conexão pela nova (ligar de novo usa a senha nova)."""
        with self._lock:
            old = self._samplers.pop(sampler.connection_id, None)
            self._samplers[sampler.connection_id] = sampler
        if old:
            old.stop()
        sampler.start()

    def stop(self, connection_id: int) -> bool:
        with self._lock:
            sampler = self._samplers.pop(connection_id, None)
        if sampler:
            sampler.stop()
        return sampler is not None

    def stop_all(self) -> None:
        with self._lock:
            samplers = list(self._samplers.values())
            self._samplers.clear()
        for sampler in samplers:
            sampler.stop()

    def get(self, connection_id: int) -> Sampler | None:
        with self._lock:
            return self._samplers.get(connection_id)

    def running_ids(self) -> list[int]:
        with self._lock:
            return sorted(self._samplers)


_manager = SamplerManager()


def sampler_manager() -> SamplerManager:
    return _manager
