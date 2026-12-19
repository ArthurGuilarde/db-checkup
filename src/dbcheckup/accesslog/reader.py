"""Leitura do log de acesso por banco.

PostgreSQL: `log_connections` liga o registro das conexões. O app lê o arquivo de log atual
(`pg_current_logfile()` + `pg_read_file`), o que só funciona com `logging_collector` ligado e
destino `stderr`, `csvlog` ou `jsonlog`, e com permissão: superusuário, ou `pg_monitor`
(achar o arquivo) mais `pg_read_server_files` (ler o arquivo). Lê só o fim do arquivo
(`TAIL_BYTES`). Com mais de um destino, o preferido é jsonlog, depois csvlog, depois stderr.

MySQL: o general log (`general_log`) registra conexões (e todas as consultas). O app só o lê
quando `log_output` inclui `TABLE` (tabela `mysql.general_log`, com permissão de SELECT nela).
Um plugin de audit ativo também registra acessos, mas em arquivo próprio: o app só avisa.
"""

from __future__ import annotations

import csv
import datetime as dt
import io
import json
import re
from decimal import Decimal
from typing import Any, TypedDict
from zoneinfo import ZoneInfo

from dbcheckup.dbaccess import DbAccessError, ErrorKind, Session

MAX_ENTRIES = 300
TAIL_BYTES = 1024 * 1024


class Reason:
    """Por que os acessos não aparecem (código estável, a interface traduz)."""

    LOGGING_OFF = "logging_off"  # o servidor não registra conexões
    NO_LOG_FILE = "no_log_file"  # PG: logging_collector desligado (log vai para a saída padrão)
    UNSUPPORTED_FORMAT = "unsupported_format"  # PG: log_destination sem stderr, csvlog nem jsonlog
    PERMISSION_DENIED = "permission_denied"  # sem permissão para ler o log
    LOG_TO_FILE = "log_to_file"  # MySQL: general log só em arquivo (log_output sem TABLE)
    AUDIT_PLUGIN = "audit_plugin"  # MySQL: só o plugin de audit registra, em arquivo próprio


class AccessEntry(TypedDict):
    # ISO 8601 em UTC quando o horário do log tem fuso conhecido; senão, o texto do log como veio.
    # A interface mostra no fuso deste computador, como os demais horários do app.
    at: str
    event: str  # connect | disconnect | auth_failed
    user: str
    client: str
    database: str
    application: str
    pid: str


class AccessLog(TypedDict):
    engine: str
    enabled: bool
    readable: bool
    reason: str | None
    # configurações que decidem o registro, como o banco as mostra (nomes técnicos)
    settings: dict[str, str]
    source: str | None
    # PG: formato lido (stderr | csvlog | jsonlog) e os destinos configurados em
    # `log_destination`; no MySQL, vazios
    format: str | None
    destinations: list[str]
    entries: list[AccessEntry]
    truncated: bool


class NotReadOnlyError(Exception):
    """A leitura do log só roda em sessão somente leitura."""


def _utc_iso(moment: dt.datetime) -> str:
    return moment.astimezone(dt.UTC).isoformat(timespec="milliseconds")


_ZONE_UTC = {"UTC", "GMT", "Z", "UCT"}
_ZONE_OFFSET = re.compile(r"^(?P<sign>[+-])(?P<h>\d\d)(?::?(?P<m>\d\d))?$")


def pg_log_time(text: str, log_timezone: str = "") -> str:
    """Horário do prefixo `%m` ("2026-12-15 11:43:00.000 UTC", "... -03") em ISO UTC.

    Abreviações que não são UTC nem deslocamento numérico (ex.: CET) usam `log_timezone`. Sem
    como saber o fuso, devolve o texto como veio.
    """
    parts = text.split(" ")
    if len(parts) < 2:  # noqa: PLR2004
        return text
    try:
        naive = dt.datetime.fromisoformat(f"{parts[0]}T{parts[1]}")
    except ValueError:
        return text
    zone = parts[2] if len(parts) > 2 else ""  # noqa: PLR2004
    if zone.upper() in _ZONE_UTC:
        return _utc_iso(naive.replace(tzinfo=dt.UTC))
    if m := _ZONE_OFFSET.match(zone):
        minutes = int(m["h"]) * 60 + int(m["m"] or 0)
        offset = dt.timedelta(minutes=minutes if m["sign"] == "+" else -minutes)
        return _utc_iso(naive.replace(tzinfo=dt.timezone(offset)))
    try:
        return _utc_iso(naive.replace(tzinfo=ZoneInfo(log_timezone)))
    except (ValueError, KeyError, OSError):  # fuso desconhecido (ou sem base de fusos)
        return text


def _text(value: Any) -> str:
    if isinstance(value, bytes):
        return value.decode("utf-8", "replace")
    return "" if value is None else str(value)


# --- PostgreSQL ---------------------------------------------------------------------------------

_PG_SETTINGS = """
SELECT name, setting FROM pg_catalog.pg_settings
WHERE name IN ('log_connections', 'log_disconnections', 'logging_collector', 'log_destination',
               'log_line_prefix', 'log_timezone')
"""

# prefixo padrão do PostgreSQL 17: '%m [%p] ' → "2026-12-15 11:41:06.123 UTC [123] LOG:  ..."
_PG_PREFIX = re.compile(
    r"^(?P<at>\d{4}-\d\d-\d\d \d\d:\d\d:\d\d(?:\.\d+)?(?: \S+)?) \[(?P<pid>\d+)\]"
)
_PG_RECEIVED = re.compile(r"connection received: host=(?P<host>\S+)")
_PG_AUTHORIZED = re.compile(r"connection authorized: (?P<rest>.*)$")
_PG_DISCONNECT = re.compile(r"disconnection: session time: \S+ (?P<rest>.*)$")
# conexão recusada: senha errada, usuário ou banco inexistente, sem entrada no pg_hba.conf, sem
# permissão de login. Com autenticação trust o PG grava "connection authorized" ANTES de recusar
# (o FATAL vem depois, no mesmo pid): a entrada de conexão desse pid vira recusada.
_PG_REFUSED = (
    re.compile(r'FATAL:\s+password authentication failed for user "(?P<user>[^"]*)"'),
    re.compile(r'FATAL:\s+role "(?P<user>[^"]*)" does not exist'),
    re.compile(r'FATAL:\s+role "(?P<user>[^"]*)" is not permitted to log in'),
    re.compile(r'FATAL:\s+database "(?P<database>[^"]*)" does not exist'),
    re.compile(
        r'FATAL:\s+no pg_hba\.conf entry for host "[^"]*", user "(?P<user>[^"]*)"'
        r'(?:, database "(?P<database>[^"]*)")?'
    ),
)
_PG_KV = re.compile(r"(\w+)=(\S+)")


def _kv(text: str) -> dict[str, str]:
    # application_name pode ter espaços e vem por último
    values = dict(_PG_KV.findall(text))
    if "application_name=" in text:
        values["application_name"] = text.split("application_name=", 1)[1].strip()
    return values


def _pg_refused(line: str) -> dict[str, str] | None:
    for pattern in _PG_REFUSED:
        if m := pattern.search(line):
            return {k: v for k, v in m.groupdict().items() if v}
    return None


def parse_postgres_log(text: str, log_timezone: str = "") -> list[AccessEntry]:
    """Acessos do log do PostgreSQL (prefixo padrão), do mais novo para o mais velho."""
    hosts: dict[str, str] = {}
    entries: list[AccessEntry] = []
    pending: dict[str, AccessEntry] = {}  # conexão autorizada que ainda pode ser recusada
    for line in text.splitlines():
        prefix = _PG_PREFIX.match(line)
        at, pid = (pg_log_time(prefix["at"], log_timezone), prefix["pid"]) if prefix else ("", "")
        if m := _PG_RECEIVED.search(line):
            hosts[pid] = m["host"]
            pending.pop(pid, None)  # pid reaproveitado por uma conexão nova
            continue
        event = ""
        values: dict[str, str] = {}
        if m := _PG_AUTHORIZED.search(line):
            event, values = "connect", _kv(m["rest"])
        elif m := _PG_DISCONNECT.search(line):
            event, values = "disconnect", _kv(m["rest"])
        elif refused := _pg_refused(line):
            if (earlier := pending.pop(pid, None)) is not None:
                earlier["event"] = "auth_failed"
                earlier["at"] = at or earlier["at"]
                continue
            event, values = "auth_failed", refused
        if not event:
            continue
        entry: AccessEntry = {
            "at": at,
            "event": event,
            "user": values.get("user", ""),
            "client": values.get("host") or hosts.get(pid, ""),
            "database": values.get("database", ""),
            "application": values.get("application_name", ""),
            "pid": pid,
        }
        entries.append(entry)
        if event == "connect":
            pending[pid] = entry
        else:
            pending.pop(pid, None)
    entries.reverse()
    return entries


# --- csvlog e jsonlog -------------------------------------------------------------------
# Cada registro vira uma linha do formato stderr ("<hora> [<pid>] <gravidade>:  <mensagem>") e passa
# pelo mesmo analisador: os três formatos entregam os mesmos campos.

PG_READABLE_FORMATS = ("jsonlog", "csvlog", "stderr")  # do preferido para o último
_CSV_MIN_COLUMNS = 14  # até a mensagem; a versão do PG só acrescenta colunas no fim


def _synthetic(at: str, pid: str, severity: str, message: str) -> str:
    return f"{at} [{pid}] {severity}:  {' '.join(message.split())}"


def csvlog_to_lines(text: str) -> list[str]:
    """Registros do csvlog (aspas, vírgulas e quebras de linha dentro da mensagem)."""
    lines: list[str] = []
    try:
        for row in csv.reader(io.StringIO(text)):
            if len(row) < _CSV_MIN_COLUMNS or not row[0][:4].isdigit():
                continue  # linha cortada ou fora do formato
            lines.append(_synthetic(row[0], row[3], row[11], row[13]))
    except csv.Error:
        pass  # trecho cortado no meio de um campo entre aspas: fica o que já foi lido
    return lines


def jsonlog_to_lines(text: str) -> list[str]:
    """Registros do jsonlog: um objeto JSON por linha."""
    lines: list[str] = []
    for raw in text.splitlines():
        try:
            record = json.loads(raw)
        except ValueError:
            continue
        if not isinstance(record, dict) or "message" not in record:
            continue
        lines.append(
            _synthetic(
                str(record.get("timestamp", "")),
                str(record.get("pid", "")),
                str(record.get("error_severity", "LOG")),
                str(record.get("message", "")),
            )
        )
    return lines


def parse_postgres_csvlog(text: str, log_timezone: str = "") -> list[AccessEntry]:
    """Acessos do csvlog do PostgreSQL, do mais novo para o mais velho."""
    return parse_postgres_log("\n".join(csvlog_to_lines(text)), log_timezone)


def parse_postgres_jsonlog(text: str, log_timezone: str = "") -> list[AccessEntry]:
    """Acessos do jsonlog do PostgreSQL, do mais novo para o mais velho."""
    return parse_postgres_log("\n".join(jsonlog_to_lines(text)), log_timezone)


_PG_PARSERS = {
    "stderr": parse_postgres_log,
    "csvlog": parse_postgres_csvlog,
    "jsonlog": parse_postgres_jsonlog,
}


def _pg_destinations(value: str) -> list[str]:
    return [d.strip().lower() for d in value.split(",") if d.strip()]


def log_connections_enabled(value: str) -> bool:
    """O `log_connections` do PostgreSQL grava as conexões autorizadas?

    Até a 17 é booleano ("on"/"off"). Da 18 em diante é uma lista separada por vírgula
    (receipt, authentication, authorization, setup_durations, all; vazio = desligado), e "on"
    é apelido de receipt,authentication,authorization. O leitor interpreta as linhas
    "connection authorized", então só vale "on", "authorization" ou "all".
    """
    items = {i.strip().lower() for i in value.split(",") if i.strip()}
    return bool(items & {"on", "true", "yes", "1", "authorization", "all"})


def _pg(session: Session) -> AccessLog:
    settings = {_text(r[0]): _text(r[1]) for r in session.fetch_all(_PG_SETTINGS)}
    enabled = log_connections_enabled(settings.get("log_connections", ""))
    result: AccessLog = {
        "engine": "postgresql",
        "enabled": enabled,
        "readable": False,
        "reason": None,
        "settings": settings,
        "source": None,
        "format": None,
        "destinations": _pg_destinations(settings.get("log_destination", "")),
        "entries": [],
        "truncated": False,
    }
    if not enabled:
        result["reason"] = Reason.LOGGING_OFF
        return result
    if settings.get("logging_collector") != "on":
        result["reason"] = Reason.NO_LOG_FILE
        return result
    candidates = [f for f in PG_READABLE_FORMATS if f in result["destinations"]]
    if not candidates:
        result["reason"] = Reason.UNSUPPORTED_FORMAT
        return result
    try:
        path, chosen = "", ""
        for candidate in candidates:  # o servidor só tem arquivo do formato que já gravou
            rows = session.fetch_all("SELECT pg_catalog.pg_current_logfile(%s)", (candidate,))
            if rows and rows[0][0] is not None and _text(rows[0][0]):
                path, chosen = _text(rows[0][0]), candidate
                break
        if not path:
            result["reason"] = Reason.NO_LOG_FILE
            return result
        size_rows = session.fetch_all("SELECT size FROM pg_catalog.pg_stat_file(%s)", (path,))
        size = int(size_rows[0][0]) if size_rows else 0
        start = max(0, size - TAIL_BYTES)
        content = session.fetch_all(
            "SELECT pg_catalog.pg_read_file(%s, %s, %s)", (path, start, TAIL_BYTES)
        )
    except DbAccessError as exc:
        if exc.kind != ErrorKind.PERMISSION_DENIED:
            raise
        result["reason"] = Reason.PERMISSION_DENIED
        return result
    text = _text(content[0][0]) if content else ""
    if start > 0:  # a primeira linha pode ter vindo cortada
        text = text.split("\n", 1)[1] if "\n" in text else ""
    entries = _PG_PARSERS[chosen](text, settings.get("log_timezone", ""))
    result["readable"] = True
    result["source"] = path
    result["format"] = chosen
    result["entries"] = entries[:MAX_ENTRIES]
    result["truncated"] = len(entries) > MAX_ENTRIES or start > 0
    return result


# --- MySQL --------------------------------------------------------------------------------------

_MY_SETTINGS = """
SELECT @@global.general_log, @@global.log_output, @@global.general_log_file,
       (SELECT GROUP_CONCAT(plugin_name) FROM information_schema.plugins
         WHERE plugin_status = 'ACTIVE' AND LOWER(plugin_name) LIKE '%audit%')
"""

_MY_ENTRIES = f"""
SELECT UNIX_TIMESTAMP(event_time), user_host, thread_id, command_type, argument
FROM mysql.general_log
WHERE command_type IN ('Connect', 'Quit')
ORDER BY event_time DESC
LIMIT {MAX_ENTRIES + 1}
"""

# argumento do Connect: "user@host on database using TCP/IP"; falha: "Access denied for user ..."
_MY_CONNECT = re.compile(r"^(?P<user>[^@\s]*)@(?P<host>\S*) on (?P<db>\S*)")
_MY_DENIED = re.compile(r"Access denied for user '(?P<user>[^']*)'@'(?P<host>[^']*)'")
_MY_USER_HOST = re.compile(r"^(?P<user>[^\[\s]*)\[[^\]]*\] @ (?P<name>\S*) ?\[(?P<ip>[^\]]*)\]")


def parse_mysql_connect(argument: str) -> tuple[str, str, str, str]:
    """(evento, usuário, origem, banco) de uma linha Connect do general log."""
    if m := _MY_DENIED.search(argument):
        return "auth_failed", m["user"], m["host"], ""
    if m := _MY_CONNECT.match(argument):
        return "connect", m["user"], m["host"], m["db"]
    return "connect", "", "", ""


def _my_time(value: Any) -> str:
    """`UNIX_TIMESTAMP(event_time)`: instante exato, qualquer que seja o fuso do servidor."""
    if isinstance(value, int | float | Decimal) and not isinstance(value, bool):
        return _utc_iso(dt.datetime.fromtimestamp(float(value), dt.UTC))
    return _text(value)


def _my_entry(row: tuple[Any, ...]) -> AccessEntry:
    user_host, thread, command, argument = (_text(v) for v in row[1:])
    at = _my_time(row[0])
    user, client = "", ""
    if m := _MY_USER_HOST.match(user_host.strip()):
        user, client = m["user"], m["ip"] or m["name"]
    if command == "Connect":
        event, arg_user, arg_host, database = parse_mysql_connect(argument)
        user, client = arg_user or user, arg_host or client
    else:
        event, database = "disconnect", ""
    return {
        "at": at,
        "event": event,
        "user": user,
        "client": client,
        "database": database,
        "application": "",
        "pid": thread,
    }


def _mysql(session: Session) -> AccessLog:
    general, output, path, audit = (_text(v) for v in session.fetch_all(_MY_SETTINGS)[0])
    general_on = general in ("1", "ON")
    settings = {"general_log": "ON" if general_on else "OFF", "log_output": output}
    if path:
        settings["general_log_file"] = path
    if audit:
        settings["audit_plugins"] = audit
    result: AccessLog = {
        "engine": "mysql",
        "enabled": general_on or bool(audit),
        "readable": False,
        "reason": None,
        "settings": settings,
        "source": None,
        "format": None,
        "destinations": [],
        "entries": [],
        "truncated": False,
    }
    if not general_on:
        result["reason"] = Reason.AUDIT_PLUGIN if audit else Reason.LOGGING_OFF
        return result
    if "TABLE" not in output.upper().split(","):
        result["reason"] = Reason.LOG_TO_FILE
        return result
    try:
        rows = session.fetch_all(_MY_ENTRIES)
    except DbAccessError as exc:
        if exc.kind != ErrorKind.PERMISSION_DENIED:
            raise
        result["reason"] = Reason.PERMISSION_DENIED
        return result
    result["readable"] = True
    result["source"] = "mysql.general_log"
    result["entries"] = [_my_entry(r) for r in rows[:MAX_ENTRIES]]
    result["truncated"] = len(rows) > MAX_ENTRIES
    return result


def read_access_log(session: Session) -> AccessLog:
    """Estado do log de acesso e, quando legível, os acessos recentes (mais novos primeiro)."""
    if not session.read_only:
        raise NotReadOnlyError("A leitura do log só roda em sessão somente leitura.")
    if session.server_version.engine == "postgresql":
        return _pg(session)
    return _mysql(session)
