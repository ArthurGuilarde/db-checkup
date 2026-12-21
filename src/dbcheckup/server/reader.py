"""Limites e conexões do servidor: só leitura, sem julgamento além dos avisos de risco.

Mostra, no MySQL e no PostgreSQL, os tempos limite configurados (parada, execução, espera por
trava, rede), o `max_connections`, o uso agora e o pico. Cada limite diz o valor, a unidade e se
"sem limite" é arriscado. A frase de QUANDO cada limite vale está na interface (ela é texto).

Pico de conexões: o MySQL guarda (`Max_used_connections`, com a data); o PostgreSQL não guarda e o
pico vem do histórico local do app, que só conta com o app aberto.
"""

from __future__ import annotations

import datetime as dt
from decimal import Decimal
from typing import Any, Literal, NotRequired, TypedDict

from dbcheckup.dbaccess import DbAccessError, ErrorKind, Session

Unit = Literal["ms", "s", "count"]
Group = Literal["idle", "execution", "lock", "network", "connections"]

DEFAULT_WARN_PCT = 80


class Text(TypedDict):
    pt: str
    en: str


class ServerLimit(TypedDict):
    name: str
    group: Group
    unit: Unit
    #: valor como número na unidade acima; None quando o servidor devolveu texto
    value: int | None
    #: valor como o servidor mostra (texto)
    raw: str
    #: 0 (ou desligado) significa sem limite
    unlimited: bool
    #: código de aviso quando "sem limite" (ou um valor enorme) é arriscado, senão None
    risk: str | None
    #: quando a mudança só vale depois de reiniciar o servidor (PostgreSQL: contexto postmaster)
    needs_restart: bool
    #: a mudança já foi gravada e espera o reinício (pg_settings.pending_restart)
    pending_restart: bool
    #: de onde veio o valor (PostgreSQL: default, configuration file, ...); MySQL: vazio
    source: str
    #: valor de fábrica do servidor (texto), quando se sabe
    default: str
    #: o valor lido é o da sessão do app (tempo limite dela), não o do servidor
    session_override: bool
    #: frase de QUANDO o limite vale (pt e en)
    when: Text


class ConnectionUsage(TypedDict):
    max: int | None
    current: int | None
    #: current / max em %, uma casa
    percent: float | None
    #: % a partir da qual a tela avisa (Configurações)
    warn_percent: int
    near_limit: bool
    #: PostgreSQL: conexões reservadas a superusuários (superuser_reserved_connections)
    reserved: int | None
    #: MySQL: max_user_connections global (0 = sem limite)
    per_user_max: int | None
    peak: int | None
    #: quando o pico aconteceu (ISO 8601 UTC) ou, no histórico local, quando foi visto
    peak_at: str | None
    #: server (guardado pelo servidor) | history (histórico local do app) | none
    peak_source: str
    #: início do período que o pico cobre (início do servidor ou da primeira amostra)
    peak_since: str | None
    #: PostgreSQL: o app não tem amostras ainda
    peak_note: str | None


class Override(TypedDict):
    """Valor diferente do global, por usuário, por banco ou pelos dois (PostgreSQL)."""

    #: role | database | role_database | account (MySQL)
    scope: str
    role: str
    database: str
    name: str
    value: str


class ServerInfo(TypedDict):
    engine: str
    limits: list[ServerLimit]
    connections: ConnectionUsage
    overrides: list[Override]
    #: o usuário da conexão consegue ler os limites por usuário (mysql.user)
    overrides_readable: bool
    #: início do servidor (ISO 8601 UTC), quando se sabe
    started_at: str | None


class NotReadOnlyError(Exception):
    """A leitura só roda em sessão somente leitura."""


def _text(value: Any) -> str:
    if isinstance(value, bytes):
        return value.decode("utf-8", "replace")
    return "" if value is None else str(value)


def _int(value: Any) -> int | None:
    if isinstance(value, bool) or value is None:
        return None
    if isinstance(value, int | Decimal):
        return int(value)
    try:
        return int(float(str(value)))
    except ValueError:
        return None


def _iso(moment: dt.datetime) -> str:
    return moment.astimezone(dt.UTC).isoformat(timespec="seconds")


# --- Catálogo dos limites ------------------------------------------------------------------------

# (nome, grupo, unidade, 0 = sem limite?, risco quando sem limite ou enorme)
_MYSQL: tuple[tuple[str, Group, Unit, bool, str | None], ...] = (
    ("wait_timeout", "idle", "s", False, "long_idle"),
    ("interactive_timeout", "idle", "s", False, "long_idle"),
    ("max_execution_time", "execution", "ms", True, None),
    ("net_read_timeout", "network", "s", False, None),
    ("net_write_timeout", "network", "s", False, None),
    ("lock_wait_timeout", "lock", "s", False, None),
    ("innodb_lock_wait_timeout", "lock", "s", False, None),
    ("max_connections", "connections", "count", False, None),
    ("max_user_connections", "connections", "count", True, None),
)

_PG: tuple[tuple[str, Group, Unit, bool, str | None], ...] = (
    ("idle_session_timeout", "idle", "ms", True, "idle_unlimited"),
    ("idle_in_transaction_session_timeout", "idle", "ms", True, "idle_in_transaction_unlimited"),
    ("statement_timeout", "execution", "ms", True, None),
    ("lock_timeout", "lock", "ms", True, None),
    # 0 aqui não é "sem limite": é "usar o padrão do sistema operacional"
    ("tcp_keepalives_idle", "network", "s", False, None),
    ("tcp_keepalives_interval", "network", "s", False, None),
    ("tcp_keepalives_count", "network", "count", False, None),
    ("max_connections", "connections", "count", False, None),
)

_WHEN: dict[str, Text] = {
    # MySQL
    "wait_timeout": {
        "pt": "Vale só para sessão parada (sem comando rodando) de um programa comum: passado "
        "esse tempo sem pedir nada, o servidor derruba a conexão.",
        "en": "Only for an idle session (no statement running) from a regular program: after "
        "this long without a request, the server drops the connection.",
    },
    "interactive_timeout": {
        "pt": "Vale só para sessão parada de um cliente interativo (como o terminal mysql): "
        "passado esse tempo sem pedir nada, o servidor derruba a conexão.",
        "en": "Only for an idle session of an interactive client (like the mysql terminal): "
        "after this long without a request, the server drops the connection.",
    },
    "max_execution_time": {
        "pt": "Vale só para comandos SELECT: um SELECT que passar desse tempo é interrompido. "
        "INSERT, UPDATE e DELETE não são afetados. 0 = sem limite.",
        "en": "Only for SELECT statements: a SELECT that runs longer than this is stopped. "
        "INSERT, UPDATE and DELETE are not affected. 0 = no limit.",
    },
    "net_read_timeout": {
        "pt": "Vale enquanto o servidor espera dados do cliente no meio de um comando (rede "
        "lenta ou cliente travado): passado o tempo, a conexão cai.",
        "en": "While the server waits for data from the client in the middle of a statement "
        "(slow network or stuck client): after this long, the connection drops.",
    },
    "net_write_timeout": {
        "pt": "Vale enquanto o servidor envia dados ao cliente (resultado grande, cliente "
        "lento): passado o tempo sem conseguir escrever, a conexão cai.",
        "en": "While the server sends data to the client (large result, slow client): after "
        "this long unable to write, the connection drops.",
    },
    "lock_wait_timeout": {
        "pt": "Vale para esperar um metadata lock (ALTER TABLE, DROP, consultas que usam a "
        "tabela): passado o tempo, o comando desiste com erro.",
        "en": "When waiting for a metadata lock (ALTER TABLE, DROP, queries using the table): "
        "after this long, the statement gives up with an error.",
    },
    "innodb_lock_wait_timeout": {
        "pt": "Vale para esperar o lock de uma linha (UPDATE e DELETE que esbarram noutra "
        "transação): passado o tempo, o comando desiste com erro.",
        "en": "When waiting for a row lock (UPDATE and DELETE that hit another transaction): "
        "after this long, the statement gives up with an error.",
    },
    "max_connections": {
        "pt": "Máximo de sessões ao mesmo tempo: a conexão seguinte é recusada até alguma sair.",
        "en": "Maximum sessions at the same time: the next connection is refused until one leaves.",
    },
    "max_user_connections": {
        "pt": "Máximo de sessões ao mesmo tempo por conta de usuário (0 = sem limite); cada "
        "conta pode ter o seu próprio valor.",
        "en": "Maximum simultaneous sessions per user account (0 = no limit); each account "
        "can have its own value.",
    },
    # PostgreSQL
    "idle_session_timeout": {
        "pt": "Vale só para sessão parada fora de transação: passado o tempo sem pedir nada, "
        "o servidor encerra a sessão. 0 = sem limite.",
        "en": "Only for an idle session outside a transaction: after this long without a "
        "request, the server ends the session. 0 = no limit.",
    },
    "idle_in_transaction_session_timeout": {
        "pt": "Vale só para sessão parada com transação aberta (segura locks e impede o "
        "VACUUM): passado o tempo, o servidor encerra a sessão. 0 = sem limite.",
        "en": "Only for an idle session with an open transaction (holds locks and blocks "
        "VACUUM): after this long, the server ends the session. 0 = no limit.",
    },
    "statement_timeout": {
        "pt": "Vale para qualquer comando em execução: o que passar desse tempo é cancelado. "
        "0 = sem limite.",
        "en": "For any running statement: one that runs longer than this is cancelled. "
        "0 = no limit.",
    },
    "lock_timeout": {
        "pt": "Vale para esperar um lock de tabela ou linha: passado o tempo, o comando desiste "
        "com erro. 0 = sem limite.",
        "en": "When waiting for a table or row lock: after this long, the statement gives up "
        "with an error. 0 = no limit.",
    },
    "tcp_keepalives_idle": {
        "pt": "Segundos de silêncio até o servidor testar se o cliente ainda está lá (conexão "
        "morta). 0 = padrão do sistema operacional.",
        "en": "Seconds of silence before the server checks the client is still there (dead "
        "connection). 0 = operating system default.",
    },
    "tcp_keepalives_interval": {
        "pt": "Segundos entre um teste de keepalive e o seguinte quando o cliente não "
        "responde. 0 = padrão do sistema operacional.",
        "en": "Seconds between one keepalive probe and the next when the client does not "
        "answer. 0 = operating system default.",
    },
    "tcp_keepalives_count": {
        "pt": "Quantos testes de keepalive sem resposta até considerar a conexão morta. "
        "0 = padrão do sistema operacional.",
        "en": "How many unanswered keepalive probes before the connection is considered dead. "
        "0 = operating system default.",
    },
}

LONG_IDLE_SECONDS = 86_400  # mais de 1 dia parada: avisa (o padrão do MySQL é 8 h)

EDITABLE_MYSQL = (
    "wait_timeout",
    "interactive_timeout",
    "max_execution_time",
    "net_read_timeout",
    "net_write_timeout",
    "lock_wait_timeout",
    "innodb_lock_wait_timeout",
    "max_connections",
)
EDITABLE_PG = (
    "idle_session_timeout",
    "idle_in_transaction_session_timeout",
    "statement_timeout",
    "lock_timeout",
    "max_connections",
)


def _limit(  # noqa: PLR0913
    spec: tuple[str, Group, Unit, bool, str | None],
    raw: str,
    *,
    needs_restart: bool = False,
    pending_restart: bool = False,
    source: str = "",
    default: str = "",
) -> ServerLimit:
    name, group, unit, zero_unlimited, risk_code = spec
    value = _int(raw)
    unlimited = zero_unlimited and value == 0
    risk: str | None = None
    if risk_code == "long_idle":
        if value is not None and value > LONG_IDLE_SECONDS:
            risk = risk_code
    elif unlimited:
        risk = risk_code
    return {
        "name": name,
        "group": group,
        "unit": unit,
        "value": value,
        "raw": raw,
        "unlimited": unlimited,
        "risk": risk,
        "needs_restart": needs_restart,
        "pending_restart": pending_restart,
        "source": source,
        "default": default,
        "session_override": source in ("client", "session", "override"),
        "when": _WHEN[name],
    }


# --- PostgreSQL ----------------------------------------------------------------------------------

_PG_SETTINGS = """
SELECT name, setting, context, pending_restart, source, boot_val
FROM pg_catalog.pg_settings
WHERE name IN ({names}, 'superuser_reserved_connections')
"""

_PG_USAGE = """
SELECT count(*) FILTER (WHERE backend_type = 'client backend') FROM pg_catalog.pg_stat_activity
"""

_PG_OVERRIDES = """
SELECT coalesce(r.rolname, ''), coalesce(d.datname, ''), cfg
FROM pg_catalog.pg_db_role_setting s
CROSS JOIN LATERAL unnest(s.setconfig) AS cfg
LEFT JOIN pg_catalog.pg_roles r ON r.oid = s.setrole
LEFT JOIN pg_catalog.pg_database d ON d.oid = s.setdatabase
ORDER BY 1, 2, 3
"""


_PG_ROLE_CONN_LIMIT = """
SELECT rolname, rolconnlimit FROM pg_catalog.pg_roles WHERE rolconnlimit >= 0 ORDER BY 1
"""


def _pg_limits(session: Session) -> tuple[list[ServerLimit], int | None]:
    names = ", ".join(f"'{spec[0]}'" for spec in _PG)
    rows = session.fetch_all(_PG_SETTINGS.format(names=names))
    by_name = {_text(r[0]): r for r in rows}
    reserved_row = by_name.get("superuser_reserved_connections")
    reserved = _int(reserved_row[1]) if reserved_row else None
    limits: list[ServerLimit] = []
    for spec in _PG:
        row = by_name.get(spec[0])
        if row is None:  # versão sem esse parâmetro (ex.: idle_session_timeout antes do PG 14)
            continue
        limits.append(
            _limit(
                spec,
                _text(row[1]),
                needs_restart=_text(row[2]) == "postmaster",
                pending_restart=bool(row[3]),
                source=_text(row[4]),
                default=_text(row[5]),
            )
        )
    return limits, reserved


def _pg_overrides(session: Session) -> list[Override]:
    wanted = {spec[0] for spec in _PG}
    found: list[Override] = []
    for role, database, config in session.fetch_all(_PG_OVERRIDES):
        name, _, value = _text(config).partition("=")
        if name not in wanted:
            continue
        scope = "role_database" if role and database else "role" if role else "database"
        found.append(
            {
                "scope": scope,
                "role": _text(role),
                "database": _text(database),
                "name": name,
                "value": value,
            }
        )
    try:  # o limite de conexões do papel (ALTER ROLE ... CONNECTION LIMIT)
        for role, limit in session.fetch_all(_PG_ROLE_CONN_LIMIT):
            found.append(
                {
                    "scope": "role",
                    "role": _text(role),
                    "database": "",
                    "name": "connection_limit",
                    "value": _text(limit),
                }
            )
    except DbAccessError as exc:
        if exc.kind not in (ErrorKind.QUERY_FAILED, ErrorKind.PERMISSION_DENIED):
            raise
    return found


# --- MySQL ---------------------------------------------------------------------------------------

_MY_VARIABLES = "SHOW GLOBAL VARIABLES WHERE Variable_name IN ({names})"
_MY_STATUS = """
SHOW GLOBAL STATUS WHERE Variable_name IN
  ('Threads_connected', 'Max_used_connections', 'Max_used_connections_time', 'Uptime')
"""
_MY_ACCOUNT_LIMITS = """
SELECT `User`, `Host`, max_user_connections, max_connections, max_questions, max_updates
FROM mysql.user
WHERE max_user_connections > 0 OR max_connections > 0 OR max_questions > 0 OR max_updates > 0
ORDER BY `User`, `Host`
"""


def _my_limits(session: Session) -> list[ServerLimit]:
    names = ", ".join(f"'{spec[0]}'" for spec in _MYSQL)
    rows = session.fetch_all(_MY_VARIABLES.format(names=names))
    values = {_text(r[0]).lower(): _text(r[1]) for r in rows}
    return [_limit(spec, values[spec[0]]) for spec in _MYSQL if spec[0] in values]


def _my_overrides(session: Session) -> tuple[list[Override], bool]:
    try:
        rows = session.fetch_all(_MY_ACCOUNT_LIMITS)
    except DbAccessError as exc:
        if exc.kind != ErrorKind.PERMISSION_DENIED:
            raise
        return [], False
    found: list[Override] = []
    labels = ("max_user_connections", "max_connections_per_hour", "max_questions", "max_updates")
    for row in rows:
        account = f"{_text(row[0])}@{_text(row[1])}"
        for name, value in zip(labels, row[2:], strict=True):
            if _int(value):
                found.append(
                    {
                        "scope": "account",
                        "role": account,
                        "database": "",
                        "name": name,
                        "value": str(_int(value)),
                    }
                )
    return found, True


def _my_peak_time(session: Session, text: str) -> str | None:
    """`Max_used_connections_time` vem no fuso do servidor: o servidor converte para o instante."""
    if not text:
        return None
    rows = session.fetch_all("SELECT UNIX_TIMESTAMP(%s)", (text,))
    if not rows or rows[0][0] is None:
        return None
    return _iso(dt.datetime.fromtimestamp(float(rows[0][0]), dt.UTC))


# --- Um limite, antes e depois de uma intervenção --------------------------------------


class SettingState(TypedDict):
    value: str
    #: PostgreSQL: o valor novo já foi gravado e espera o reinício
    pending_restart: bool
    unit: str


def unit_of(name: str) -> str:
    """Unidade do limite (`ms`, `s` ou `count`); vazio se não for um dos limites do catálogo."""
    for spec in (*_PG, *_MYSQL):
        if spec[0] == name:
            return spec[2]
    return ""


def read_setting(session: Session, engine: str, name: str) -> SettingState | None:
    """Valor de um limite agora (só leitura); None se o servidor não tem esse limite."""
    if engine == "postgresql":
        rows = session.fetch_all(
            "SELECT setting, pending_restart FROM pg_catalog.pg_settings WHERE name = %s", (name,)
        )
        if not rows:
            return None
        return {
            "value": _text(rows[0][0]),
            "pending_restart": bool(rows[0][1]),
            "unit": unit_of(name),
        }
    rows = session.fetch_all("SHOW GLOBAL VARIABLES WHERE Variable_name = %s", (name,))
    if not rows:
        return None
    return {"value": _text(rows[0][1]), "pending_restart": False, "unit": unit_of(name)}


# --- Leitura -------------------------------------------------------------------------------------


class LocalPeak(TypedDict):
    peak: int
    at: str
    since: str


def _usage(
    maximum: int | None,
    current: int | None,
    warn_percent: int,
    *,
    reserved: int | None = None,
    per_user_max: int | None = None,
) -> ConnectionUsage:
    percent = round(current * 100 / maximum, 1) if maximum and current is not None else None
    return {
        "max": maximum,
        "current": current,
        "percent": percent,
        "warn_percent": warn_percent,
        "near_limit": percent is not None and percent >= warn_percent,
        "reserved": reserved,
        "per_user_max": per_user_max,
        "peak": None,
        "peak_at": None,
        "peak_source": "none",
        "peak_since": None,
        "peak_note": None,
    }


def _max_of(limits: list[ServerLimit], name: str) -> int | None:
    return next((lim["value"] for lim in limits if lim["name"] == name), None)


def read_server(
    session: Session,
    *,
    local_peak: LocalPeak | None = None,
    warn_percent: int = DEFAULT_WARN_PCT,
    server_view: Session | None = None,
) -> ServerInfo:
    """Limites, uso e pico de conexões. `local_peak` é o pico do histórico local (PostgreSQL).

    `server_view` (PostgreSQL): sessão aberta sem o tempo limite do app (`inherit_timeouts`), que
    mostra o `statement_timeout` do servidor e não o da própria sessão de leitura.
    """
    if not session.read_only:
        raise NotReadOnlyError("A leitura do servidor só roda em sessão somente leitura.")
    if session.server_version.engine == "postgresql":
        return _read_pg(session, local_peak, warn_percent, server_view or session)
    return _read_mysql(session, warn_percent)


def _read_pg(
    session: Session, local_peak: LocalPeak | None, warn_percent: int, settings_session: Session
) -> ServerInfo:
    limits, reserved = _pg_limits(settings_session)
    rows = session.fetch_all(_PG_USAGE)
    current = _int(rows[0][0]) if rows else None
    usage = _usage(_max_of(limits, "max_connections"), current, warn_percent, reserved=reserved)
    if local_peak is not None:
        usage["peak"] = max(local_peak["peak"], current or 0)
        usage["peak_at"] = local_peak["at"]
        usage["peak_source"] = "history"
        usage["peak_since"] = local_peak["since"]
    else:
        usage["peak_note"] = "no_history"
    return {
        "engine": "postgresql",
        "limits": limits,
        "connections": usage,
        "overrides": _pg_overrides(session),
        "overrides_readable": True,
        "started_at": None,
    }


def _read_mysql(session: Session, warn_percent: int) -> ServerInfo:
    limits = _my_limits(session)
    status = {_text(r[0]): _text(r[1]) for r in session.fetch_all(_MY_STATUS)}
    usage = _usage(
        _max_of(limits, "max_connections"),
        _int(status.get("Threads_connected")),
        warn_percent,
        per_user_max=_max_of(limits, "max_user_connections"),
    )
    started: str | None = None
    uptime = _int(status.get("Uptime"))
    if uptime is not None:
        started = _iso(dt.datetime.now(dt.UTC) - dt.timedelta(seconds=uptime))
    usage["peak"] = _int(status.get("Max_used_connections"))
    usage["peak_source"] = "server" if usage["peak"] is not None else "none"
    usage["peak_since"] = started
    usage["peak_at"] = _my_peak_time(session, status.get("Max_used_connections_time", ""))
    overrides, readable = _my_overrides(session)
    return {
        "engine": "mysql",
        "limits": [lim for lim in limits if lim["name"] != "max_user_connections"],
        "connections": usage,
        "overrides": overrides,
        "overrides_readable": readable,
        "started_at": started,
    }


# --- Limites de tempo das sessões --------------------------------------------------------


class AppReference(TypedDict):
    """Limite do app usado quando o servidor não limita a sessão nesse estado."""

    #: id do limite em Configurações (ex.: long_query_seconds)
    param: str
    #: nome do limite como aparece em Configurações, no idioma do app
    label: str
    seconds: float


class SessionLimit(TypedDict):
    #: parâmetro do servidor que vale para sessões nesse estado
    name: str
    #: o limite em segundos; None quando o servidor não limita (0)
    seconds: float | None
    #: sem limite no servidor, a referência passa a ser este limite do app
    app_reference: NotRequired[AppReference]


class SessionLimits(TypedDict):
    """Limite do servidor por estado de sessão; None quando o servidor não tem o parâmetro."""

    active: SessionLimit | None
    idle: SessionLimit | None
    idle_in_transaction: SessionLimit | None


_SESSION_LIMIT_NAMES: dict[str, dict[str, str]] = {
    "postgresql": {
        "active": "statement_timeout",
        "idle": "idle_session_timeout",
        "idle_in_transaction": "idle_in_transaction_session_timeout",
    },
    # no MySQL a sessão parada, com ou sem transação, cai no wait_timeout
    "mysql": {
        "active": "max_execution_time",
        "idle": "wait_timeout",
        "idle_in_transaction": "wait_timeout",
    },
}


def read_session_limits(session: Session, settings_session: Session | None = None) -> SessionLimits:
    """Os limites de tempo do servidor que a aba Sessões usa de referência na Duração.

    `settings_session` (PostgreSQL): sessão sem o tempo limite do app, como na aba Servidor.
    """
    engine = session.server_version.engine
    if engine == "postgresql":
        limits = _pg_limits(settings_session or session)[0]
    else:
        limits = _my_limits(session)
    by_name = {limit["name"]: limit for limit in limits}

    def one(name: str) -> SessionLimit | None:
        limit = by_name.get(name)
        if limit is None:
            return None
        value = limit["value"]
        if limit["unlimited"] or value is None or value <= 0:
            return {"name": name, "seconds": None}
        return {"name": name, "seconds": value / 1000 if limit["unit"] == "ms" else float(value)}

    names = _SESSION_LIMIT_NAMES["postgresql" if engine == "postgresql" else "mysql"]
    return {
        "active": one(names["active"]),
        "idle": one(names["idle"]),
        "idle_in_transaction": one(names["idle_in_transaction"]),
    }
