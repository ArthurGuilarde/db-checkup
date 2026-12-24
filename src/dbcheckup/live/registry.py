"""Registro, em memória, das conexões ligadas e da sessão de leitura de cada uma."""

from __future__ import annotations

import datetime as dt
import logging
import threading
import time
from collections.abc import Callable, Iterator
from contextlib import AbstractContextManager, contextmanager
from dataclasses import dataclass, field

from dbcheckup.dbaccess import DbAccessError, ErrorKind, Session

log = logging.getLogger(__name__)

SessionOpener = Callable[[str, bool, "int | None"], Session]
"""Abre uma sessão com a senha, `read_only` e o tempo limite (ms; None = padrão) dados."""

READ_SLOT = "read"

# manter a conexão ligada viva enquanto o app está aberto
#: parada há mais que isto, a sessão é conferida (ping) antes de ser usada
CHECK_IDLE_S = 30.0
#: intervalo do ping sem limite de sessão parada no servidor (e teto, por causa de NAT e firewall)
KEEPALIVE_MAX_S = 240.0
KEEPALIVE_MIN_S = 2.0
#: de quanto em quanto tempo a thread de manutenção olha as sessões
KEEPER_TICK_S = 2.0


def keepalive_interval(session: Session | None) -> float:
    """De quanto em quanto tempo pingar a sessão: metade do limite de sessão parada do servidor
    (`wait_timeout` no MySQL, `idle_session_timeout` no PostgreSQL), no máximo 4 minutos."""
    limit = getattr(session, "idle_limit_s", None)
    if not isinstance(limit, int | float) or limit <= 0:
        return KEEPALIVE_MAX_S
    return max(KEEPALIVE_MIN_S, min(KEEPALIVE_MAX_S, float(limit) / 2))


def _ping(session: Session) -> None:
    ping = getattr(session, "ping", None)
    if callable(ping):
        ping()


@dataclass
class _Slot:
    read_only: bool
    timeout_ms: int | None
    session: Session | None = None
    lock: threading.RLock = field(default_factory=threading.RLock)
    #: última vez (time.monotonic) que a sessão falou com o servidor
    last_used: float = field(default_factory=time.monotonic)
    #: um comando está rodando nesta sessão agora
    busy: bool = False
    #: ligado quando o comando foi para segundo plano. A sessão deixa de ser do slot (o
    #: próximo uso abre outra) e é fechada por quem está rodando o comando, quando ele termina
    detach: threading.Event | None = None

    @property
    def detached(self) -> bool:
        return self.detach is not None and self.detach.is_set()

    def acquire(self) -> bool:
        """Espera a vez na sessão. False se ela saiu do slot (segundo plano): não esperar."""
        while not self.detached:
            if self.lock.acquire(timeout=0.1):
                if not self.detached:
                    return True
                self.lock.release()
        return False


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

        Abre a sessão na primeira leitura (ou depois de um tempo limite que a fechou). Parada há
        algum tempo, a sessão é conferida antes e trocada se o banco a encerrou. Uma queda
        no meio da leitura (`CONNECTION_LOST`) sobe para quem chamou, que tenta religar
        (`revive`) e só desliga a conexão quando não consegue.
        """
        return self.using(READ_SLOT, read_only=True)

    @contextmanager
    def using(
        self,
        name: str,
        *,
        read_only: bool,
        timeout_ms: int | None = None,
        detach: threading.Event | None = None,
    ) -> Iterator[Session]:
        """Uma sessão nomeada da conexão (ex.: a do editor SQL), aberta na primeira vez.

        Cada nome tem a própria sessão e o próprio lock: o editor não espera as abas. Pedir o
        mesmo nome com outro `read_only` ou tempo limite troca a sessão.

        `detach`: quando quem chamou liga o evento, a sessão sai do slot com o comando
        rodando; o nome passa a ter outra sessão, e esta é fechada ao sair daqui.
        """
        while True:
            with self._lock:
                slot = self._slots.get(name)
                if (
                    slot is None
                    or slot.detached
                    or (slot.read_only, slot.timeout_ms) != (read_only, timeout_ms)
                ):
                    if slot is not None and not slot.detached:
                        _close_quietly(slot, self.id)
                    slot = _Slot(read_only, timeout_ms)
                    self._slots[name] = slot
            if slot.acquire():
                break
        try:
            self._ready(slot)
            assert slot.session is not None
            slot.busy = True
            slot.detach = detach
            try:
                yield slot.session
            except DbAccessError as exc:
                # a sessão perdida sai do slot; quem chamou decide se religa (revive) ou desliga
                if exc.kind == ErrorKind.CONNECTION_LOST or _is_closed(slot.session):
                    _close_quietly(slot, self.id)
                raise
            finally:
                slot.busy = False
                slot.last_used = time.monotonic()
                if slot.detached:
                    _close_quietly(slot, self.id)
                else:
                    slot.detach = None
        finally:
            slot.lock.release()

    def _ready(self, slot: _Slot) -> None:
        """Deixa uma sessão viva no slot: abre, ou confere com um ping a que ficou parada.

        uma sessão que o servidor encerrou por ociosidade (ou que a rede perdeu) é trocada
        por outra antes do comando, sem erro para quem chamou.
        """
        if slot.session is not None and _is_closed(slot.session):
            _close_quietly(slot, self.id)
        check_after = min(CHECK_IDLE_S, keepalive_interval(slot.session))
        if slot.session is not None and time.monotonic() - slot.last_used >= check_after:
            try:
                _ping(slot.session)
            except DbAccessError:
                log.info("sessão parada da conexão %s caiu: abrindo outra", self.id)
                _close_quietly(slot, self.id)
        if slot.session is None:
            slot.session = self.opener(self.password, slot.read_only, slot.timeout_ms)
            slot.last_used = time.monotonic()

    def revive(self) -> bool:
        """Depois de uma queda no meio de um comando, abre outra sessão de leitura.

        Prova que o servidor responde e que a senha em memória ainda vale; a sessão nova fica no
        slot das abas. Nada é repetido sozinho (o comando pode ter sido escrita). False quando
        não dá para abrir (servidor fora, senha trocada): aí a conexão é desligada.
        """
        with self._lock:
            slot = self._slots.get(READ_SLOT)
            if slot is None or (slot.read_only, slot.timeout_ms) != (True, None):
                if slot is not None:
                    _close_quietly(slot, self.id)
                slot = _Slot(True, None)
                self._slots[READ_SLOT] = slot
        with slot.lock:
            _close_quietly(slot, self.id)
            try:
                slot.session = self.opener(self.password, True, None)
            except DbAccessError:
                log.info("conexão %s: não foi possível abrir outra sessão depois da queda", self.id)
                return False
            slot.last_used = time.monotonic()
        log.info("conexão %s: sessão caiu durante um comando; outra foi aberta", self.id)
        return True

    def keepalive(self, now: float | None = None) -> int:
        """Pinga as sessões paradas há mais da metade do limite do servidor.

        Sessão ocupada (comando rodando) fica de fora; a que não responde é fechada, e o próximo
        uso abre outra. Devolve quantas sessões foram pingadas.
        """
        with self._lock:
            slots = list(self._slots.values())
        pinged = 0
        for slot in slots:
            if not slot.lock.acquire(blocking=False):
                continue
            try:
                session = slot.session
                if session is None or slot.busy:
                    continue
                moment = time.monotonic() if now is None else now
                if _is_closed(session):
                    _close_quietly(slot, self.id)
                    continue
                if moment - slot.last_used < keepalive_interval(session):
                    continue
                try:
                    _ping(session)
                    pinged += 1
                    slot.last_used = time.monotonic()
                except DbAccessError:
                    log.info("ping da conexão %s falhou: a sessão será aberta de novo", self.id)
                    _close_quietly(slot, self.id)
            finally:
                slot.lock.release()
        return pinged

    def busy_sessions(self, names: tuple[str, ...]) -> list[Session]:
        """As sessões desses slots que estão rodando um comando agora (para o Parar)."""
        with self._lock:
            slots = [self._slots[n] for n in names if n in self._slots]
        return [s.session for s in slots if s.busy and not s.detached and s.session is not None]

    def reopen(self, name: str = READ_SLOT) -> None:
        """Fecha a sessão nomeada; o próximo uso abre outra.

        Depois de uma intervenção que muda configuração lida só no início da sessão (ex.:
        `log_connections` no PostgreSQL), a leitura seguinte já vê o valor novo.
        """
        with self._lock:
            slot = self._slots.get(name)
        if slot is not None and slot.acquire():
            try:
                _close_quietly(slot, self.id)
            finally:
                slot.lock.release()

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
            # a sessão com comando em segundo plano não é derrubada ao desligar
            if slot.acquire():
                try:
                    _close_quietly(slot, self.id)
                finally:
                    slot.lock.release()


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
        self._keeper: threading.Thread | None = None
        self._keeper_stop = threading.Event()
        #: False nos testes que não querem a thread de manutenção
        self.keeper_enabled = True

    def keepalive(self, now: float | None = None) -> int:
        """Uma passada de manutenção em todas as conexões ligadas."""
        with self._lock:
            items = list(self._live.values())
        total = 0
        for live in items:
            try:
                total += live.keepalive(now)
            except Exception:
                log.debug("falha na manutenção da conexão %s", live.id, exc_info=True)
        return total

    def _start_keeper(self) -> None:
        with self._lock:
            if not self.keeper_enabled or (self._keeper is not None and self._keeper.is_alive()):
                return
            self._keeper_stop.clear()
            self._keeper = threading.Thread(
                target=self._keeper_loop, name="dbcheckup-keepalive", daemon=True
            )
            self._keeper.start()

    def _keeper_loop(self) -> None:
        while not self._keeper_stop.wait(KEEPER_TICK_S):
            self.keepalive()

    def stop_keeper(self) -> None:
        self._keeper_stop.set()
        keeper = self._keeper
        self._keeper = None
        if keeper is not None and keeper is not threading.current_thread():
            keeper.join(timeout=KEEPER_TICK_S * 2)

    def open(self, connection_id: int, password: str, opener: SessionOpener) -> LiveConnection:
        """Liga (ou religa, com a senha nova) a conexão."""
        live = LiveConnection(connection_id, password, opener)
        with self._lock:
            old = self._live.pop(connection_id, None)
            self._live[connection_id] = live
            self._dropped.pop(connection_id, None)
        if old:
            old.close()
        self._start_keeper()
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
