"""Único lugar onde os comandos da ponte são registrados.

Para expor uma função nova à interface: registre aqui com `@registry.command("area.acao")`,
receba parâmetros nomeados e devolva dados serializáveis em JSON. Depois declare o mesmo
comando em `ui/src/bridge/commands.ts`, com os tipos de parâmetros e resultado.
Erros esperados: levante `BridgeError` com um código estável.
"""

from __future__ import annotations

import base64
import binascii
import contextlib
import datetime as dt
import functools
import logging
import platform
import re
import time
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from dataclasses import replace
from typing import Any, TypedDict, cast

from dbcheckup import APP_NAME, __version__
from dbcheckup.accesslog import AccessLog, read_access_log
from dbcheckup.bridge.errors import BridgeError, ErrorCode
from dbcheckup.bridge.registry import CommandRegistry
from dbcheckup.clients import Clients, read_clients
from dbcheckup.connections import (
    ConnectionInput,
    ConnectionRecord,
    ConnectionStore,
    ConnectionStoreError,
    SecretStore,
)
from dbcheckup.dbaccess import (
    CommandSession,
    ConnectionParams,
    DbAccessError,
    ErrorKind,
    ServerVersion,
    ServerVersionDict,
    Session,
    open_session,
    own_session_pids,
    probe,
)
from dbcheckup.diagnostics import Finding, RuleError, dbprogress, progress, run_rules
from dbcheckup.editor import (
    DEFAULT_MAX_ROWS,
    MAX_ROWS_LIMIT,
    MAX_TEXT_CHARS,
    ROW_LIMIT_CHOICES,
    EditorPrefs,
    EditorTexts,
    StatementError,
    StatementResult,
    classify,
    run_statements,
    write_statements,
)
from dbcheckup.editor.edit import (
    Changes,
    EditError,
    EditInfo,
    Engine,
    TableMeta,
    TableRef,
    build_statements,
    edit_info,
    expects_one_row,
    parse_single_table,
    read_table_meta,
)
from dbcheckup.interventions import (
    InterventionError,
    InterventionInfo,
    InterventionLog,
    LogEntry,
    NewLogEntry,
    all_interventions,
    get_intervention,
    render_sql,
    render_statements,
)
from dbcheckup.interventions.actions import (
    KEEP_DAYS_RANGE,
    LIMIT_RANGE,
    ActionsPrefs,
    export_markdown,
)
from dbcheckup.interventions.catalog import info as intervention_info
from dbcheckup.interventions.log import INTERVENTION_KINDS, KINDS
from dbcheckup.interventions.maintenance import (
    MAINTENANCE,
    Kind,
    MaintenanceReport,
)
from dbcheckup.interventions.maintenance import compare as maintenance_compare
from dbcheckup.interventions.maintenance import read_state as read_maintenance_state
from dbcheckup.inventory import (
    Inventory,
    UsageSnapshots,
    apply_mysql_usage,
    apply_usage,
    read_inventory,
)
from dbcheckup.limits import (
    LimitError,
    LimitsStore,
    ParamDef,
    Texts,
    app_params,
    merge_params,
    rule_param_defs,
)
from dbcheckup.live import SessionOpener, live_connections
from dbcheckup.queries import (
    DEFAULT_LIMIT,
    SORTS,
    CompareResult,
    HeavyQueriesResult,
    SnapshotInfo,
    SnapshotStore,
    collect,
    compare,
    live_point,
    read_heavy_queries,
)
from dbcheckup.report import TABS as REPORT_TABS
from dbcheckup.report import ReportInput, build_report, save_report
from dbcheckup.rules import (
    InvalidPackageError,
    PackageError,
    PackageInfo,
    PackageNotNewerError,
    RulesSelection,
    get_catalog,
    import_package,
    rule_applies,
    select_rules,
)
from dbcheckup.sampling import (
    INTERVAL_RANGE,
    MAX_ROWS_RANGE,
    RETENTION_RANGE,
    ClientHistory,
    ClientKey,
    HistoryStats,
    Sampler,
    SamplerStatus,
    SampleStore,
    SamplingSettings,
    SessionSample,
    client_host,
    get_settings,
    sampler_manager,
    set_settings,
)
from dbcheckup.schema import ErPositions, SchemaView, read_schema
from dbcheckup.server import (
    ErrorLogResult,
    LocalPeak,
    ObjectsResult,
    ServerInfo,
    SettingState,
    UserLimitsInfo,
    UserSnapshots,
    UsersResult,
    read_error_log,
    read_objects,
    read_server,
    read_setting,
    read_user_limits,
    read_users,
)
from dbcheckup.settings import SUPPORTED_LANGUAGES, SettingsStore
from dbcheckup.storage import get_database

registry = CommandRegistry()
settings_store = SettingsStore()


class AppInfo(TypedDict):
    name: str
    version: str
    platform: str


class Pong(TypedDict):
    message: str


class Settings(TypedDict):
    language: str | None
    supported_languages: list[str]


@registry.command("app.info")
def app_info() -> AppInfo:
    return {"name": APP_NAME, "version": __version__, "platform": platform.system()}


@registry.command("app.ping")
def app_ping(message: str = "pong") -> Pong:
    return {"message": message}


@registry.command("settings.get")
def settings_get() -> Settings:
    return {
        "language": settings_store.get_language(),
        "supported_languages": list(SUPPORTED_LANGUAGES),
    }


@registry.command("settings.set_language")
def settings_set_language(language: str) -> Settings:
    if language not in SUPPORTED_LANGUAGES:
        raise BridgeError(
            "unsupported_language",
            f"Idioma não suportado: {language}",
            {"supported": list(SUPPORTED_LANGUAGES)},
        )
    settings_store.set_language(language)
    return settings_get()


# --- Conexões ---------------------------------------------------------------------------


class ConnectionForm(TypedDict, total=False):
    name: str
    engine: str
    host: str
    port: int | str | None
    username: str
    database: str


class VaultStatus(TypedDict):
    available: bool
    backend: str


def connection_store() -> ConnectionStore:
    return ConnectionStore(get_database(), SecretStore())


@contextmanager
def _connection_errors() -> Iterator[None]:
    try:
        yield
    except ConnectionStoreError as exc:
        details = {"field": exc.field} if exc.field else None
        raise BridgeError(exc.code, exc.message, details) from None


def _form(data: object) -> ConnectionForm:
    if not isinstance(data, dict):
        raise BridgeError(ErrorCode.INVALID_PARAMS, "Os dados da conexão precisam ser um objeto.")
    return cast(ConnectionForm, data)


@registry.command("vault.status")
def vault_status() -> VaultStatus:
    secrets = SecretStore()
    return {"available": secrets.available(), "backend": secrets.backend_name}


@registry.command("connections.list")
def connections_list() -> list[ConnectionRecord]:
    return connection_store().all()


@registry.command("connections.get")
def connections_get(id: int) -> ConnectionRecord:
    with _connection_errors():
        return connection_store().get(id)


@registry.command("connections.create")
def connections_create(
    connection: ConnectionForm, password: str | None = None, save_password: bool = True
) -> ConnectionRecord:
    with _connection_errors():
        return connection_store().create(_form(connection), password, save_password=save_password)


@registry.command("connections.update")
def connections_update(
    id: int,
    connection: ConnectionForm,
    password: str | None = None,
    save_password: bool = True,
) -> ConnectionRecord:
    with _connection_errors():
        record = connection_store().update(
            id, _form(connection), password, save_password=save_password
        )
    # dados mudaram: a amostragem e a conexão ligada com os dados antigos param
    sampler_manager().stop(id)
    live_connections().close(id)
    return record


@registry.command("connections.delete")
def connections_delete(id: int) -> None:
    sampler_manager().stop(id)
    live_connections().close(id)
    EditorTexts(settings_store).delete(id)
    ErPositions(settings_store).delete(id)
    with _connection_errors():
        connection_store().delete(id)


@registry.command("connections.set_safe_mode")
def connections_set_safe_mode(id: int, enabled: bool, confirmed: bool = False) -> ConnectionRecord:
    """Liga ou desliga o modo seguro da conexão. Desligar exige `confirmed=True` (ADR-008)."""
    if not isinstance(enabled, bool):
        raise BridgeError(ErrorCode.INVALID_PARAMS, "enabled precisa ser true ou false.")
    if not enabled and confirmed is not True:
        raise BridgeError(
            "confirmation_required",
            "Desligar o modo seguro precisa de confirmação.",
        )
    started = time.monotonic()
    with _connection_errors():
        record = connection_store().set_safe_mode(id, enabled)
    _log_action(
        "safe_mode:on" if enabled else "safe_mode:off",
        "Modo seguro ligado" if enabled else "Modo seguro desligado",
        connection=record,
        started=started,
    )
    return record


_logger = logging.getLogger(__name__)


def _log_action(  # noqa: PLR0913
    action_id: str,
    text: str,
    *,
    connection: ConnectionRecord | None = None,
    status: str = "ok",
    result: str = "",
    started: float | None = None,
    duration_ms: int | None = None,
) -> None:
    """Põe no histórico de ações uma ação que não é SQL: modo seguro, configuração.

    Falha ao gravar o histórico nunca derruba a ação do usuário.
    """
    try:
        InterventionLog(get_database()).record(
            {
                "connection_id": connection["id"] if connection else None,
                "connection_name": connection["name"] if connection else "",
                "intervention_id": action_id,
                "sql": text,
                "status": status,
                "result": result,
                "duration_ms": (
                    duration_ms if started is None else int((time.monotonic() - started) * 1000)
                ),
            }
        )
    except Exception:
        _logger.exception("não consegui registrar a ação %s no histórico", action_id)


# --- Conectar e detectar versão --------------------------------------------------------


class TestResult(TypedDict):
    version: ServerVersionDict
    rules: RulesSelection


class OpenResult(TypedDict):
    connection: ConnectionRecord
    version: ServerVersionDict
    rules: RulesSelection


def connection_params(item: ConnectionInput, password: str, *, read_only: bool) -> ConnectionParams:
    """Parâmetros da sessão. `read_only` vem do modo seguro da conexão (ADR-008)."""
    return ConnectionParams(
        engine=item.engine,
        host=item.host,
        port=item.port,
        username=item.username,
        password=password,
        database=item.database,
        read_only=read_only,
    )


def _probe(item: ConnectionInput, password: str, *, read_only: bool = True) -> ServerVersion:
    params = connection_params(item, password, read_only=read_only)
    try:
        return probe(params)
    except DbAccessError as exc:
        # o código diz o que houve; o detalhe traz a mensagem técnica do driver
        raise BridgeError(exc.kind, exc.message, {"detail": exc.detail}) from None


@registry.command("connections.test")
def connections_test(
    connection: ConnectionForm,
    password: str | None = None,
    id: int | None = None,
) -> TestResult:
    """Testa os dados do formulário (salvos ou não). Sem senha, usa a do cofre da conexão `id`."""
    with _connection_errors():
        item = ConnectionInput.parse(_form(connection))
        if password is None and id is not None:
            password = connection_store().password(id)
    version = _probe(item, password or "")
    return {"version": version.to_dict(), "rules": select_rules(version)}


def _saved_connection(
    store: ConnectionStore, id: int, password: str | None
) -> tuple[ConnectionRecord, ConnectionInput, str]:
    """Conexão salva + senha: a digitada, a da conexão ligada ou a do cofre.

    Sem nenhuma: `password_required`.
    """
    with _connection_errors():
        record = store.get(id)
        if password is None:
            password = live_connections().password(id)
        if password is None:
            password = store.password(id)
    if password is None:
        raise BridgeError(
            "password_required",
            "Digite a senha: ela não está guardada no cofre.",
            {"vault_available": store.secrets.available()},
        )
    return record, ConnectionInput.parse(record), password


@registry.command("connections.open")
def connections_open(id: int, password: str | None = None) -> OpenResult:
    """Conecta numa conexão salva, grava a versão detectada e diz qual pacote de regras usa."""
    store = connection_store()
    record, item, password = _saved_connection(store, id, password)
    version = _probe(item, password, read_only=record["safe_mode"])
    store.record_server_version(id, version.version)
    _start_sampling(id, item, password)
    # a conexão fica ligada (senha só em memória) até Desconectar ou fechar o app
    read_params = connection_params(item, password, read_only=True)
    live_connections().open(id, password, _live_opener(read_params))
    return {
        "connection": store.get(id),
        "version": version.to_dict(),
        "rules": select_rules(version),
    }


@registry.command("connections.close")
def connections_close(id: int) -> CloseResult:
    """Desliga a conexão no app: apaga a senha da memória e para a amostragem."""
    was_live = live_connections().close(id)
    return {"id": id, "sampling_stopped": sampler_manager().stop(id), "was_live": was_live}


class CloseResult(TypedDict):
    id: int
    sampling_stopped: bool
    was_live: bool


class LiveStatus(TypedDict):
    live: list[int]


@registry.command("connections.live")
def connections_live() -> LiveStatus:
    """Conexões ligadas neste processo. Ao abrir o app, nenhuma."""
    return {"live": live_connections().ids()}


def _live_opener(base: ConnectionParams) -> SessionOpener:
    """Abre as sessões da conexão ligada: a de leitura das abas e a do editor SQL."""

    def opener(password: str, read_only: bool, timeout_ms: int | None) -> Session:
        params = replace(base, password=password, read_only=read_only)
        if timeout_ms is not None:
            params = replace(params, statement_timeout_ms=timeout_ms)
        return open_session(params)

    return opener


def _drop_connection(id: int, detail: str) -> BridgeError:
    """O banco derrubou a sessão do app: desliga a conexão e devolve o erro para a interface."""
    live_connections().drop(id, detail)
    sampler_manager().stop(id)
    return BridgeError(
        ErrorKind.CONNECTION_LOST,
        "O banco encerrou a conexão do app: conecte de novo.",
        {"id": id, "detail": detail},
    )


# --- Configurações: limites ajustáveis ----------------------------------------


class LimitItem(TypedDict):
    id: str
    group: str
    label: Texts
    explanation: Texts
    unit: str
    default: float
    min: float
    max: float
    source_kind: str
    global_value: float | None
    override_value: float | None
    value: float
    source: str


class LimitsResult(TypedDict):
    connection_id: int | None
    limits: list[LimitItem]


def limits_store() -> LimitsStore:
    return LimitsStore(get_database(), settings_store)


def all_limit_params() -> list[ParamDef]:
    """Limites do app mais os declarados pelas regras do pacote ativo."""
    package = get_catalog().active
    rules = package.rules if package else []
    return merge_params(app_params(), rule_param_defs(rules))


def _limit_param(param_id: str) -> ParamDef:
    for p in all_limit_params():
        if p["id"] == param_id:
            return p
    raise BridgeError(ErrorCode.INVALID_PARAMS, f"Limite desconhecido: {param_id}")


def _limits_result(connection_id: int | None) -> LimitsResult:
    store = limits_store()
    params = all_limit_params()
    effective = store.effective(params, connection_id)
    glob = store.global_values()
    conn = store.connection_values(connection_id) if connection_id is not None else {}
    items: list[LimitItem] = []
    for p in params:
        items.append(
            {
                "id": p["id"],
                "group": p["group"],
                "label": p["label"],
                "explanation": p["explanation"],
                "unit": p["unit"],
                "default": float(p["default"]),
                "min": float(p["min"]),
                "max": float(p["max"]),
                "source_kind": p["source"],
                "global_value": glob.get(p["id"]),
                "override_value": conn.get(p["id"]),
                "value": effective[p["id"]]["value"],
                "source": effective[p["id"]]["source"],
            }
        )
    return {"connection_id": connection_id, "limits": items}


def _check_connection(connection_id: int | None) -> None:
    if connection_id is None:
        return
    try:
        connection_store().get(connection_id)
    except ConnectionStoreError as exc:
        raise BridgeError(exc.code, str(exc)) from None


@registry.command("limits.list")
def limits_list(connection_id: int | None = None) -> LimitsResult:
    """Os limites com o valor efetivo (global ou da conexão) e de onde ele vem."""
    _check_connection(connection_id)
    return _limits_result(connection_id)


@registry.command("limits.set")
def limits_set(id: str, value: float | None, connection_id: int | None = None) -> LimitsResult:
    """Muda um limite, global ou da conexão. `value` vazio volta ao padrão (ou ao global)."""
    _check_connection(connection_id)
    param = _limit_param(id)
    store = limits_store()
    try:
        if value is None:
            if connection_id is None:
                store.clear_global(id)
            else:
                store.clear_connection(connection_id, id)
        elif connection_id is None:
            store.set_global(param, value)
        else:
            store.set_connection(connection_id, param, value)
    except LimitError as exc:
        raise BridgeError(ErrorCode.INVALID_PARAMS, str(exc)) from None
    _log_action(
        f"setting:limit:{id}",
        f"Limite {id}: " + ("voltou ao padrão" if value is None else f"{value:g}"),
        connection=connection_store().get(connection_id) if connection_id is not None else None,
    )
    return _limits_result(connection_id)


# --- Histórico por amostragem -----------------------------------------------------------


def _sampling_settings() -> SamplingSettings:
    return get_settings(settings_store)


def _start_sampling(id: int, item: ConnectionInput, password: str) -> None:
    """Liga a amostragem de clientes da conexão, sempre em sessão somente leitura."""
    params = connection_params(item, password, read_only=True)
    sampler_manager().start(
        Sampler(id, lambda: open_session(params), SampleStore(get_database()), _sampling_settings)
    )


def _sampling_status(id: int) -> SamplerStatus:
    sampler = sampler_manager().get(id)
    if sampler:
        return sampler.status()
    settings = _sampling_settings()
    return {
        "running": False,
        "interval_seconds": settings["interval_seconds"],
        "retention_days": settings["retention_days"],
        "started_at": None,
        "last_sample_at": None,
        "samples": 0,
        "last_error": None,
    }


class SamplingSettingsResult(TypedDict):
    interval_seconds: int
    retention_days: int
    max_rows: int
    interval_range: list[int]
    retention_range: list[int]
    max_rows_range: list[int]


def _settings_result() -> SamplingSettingsResult:
    return {
        **_sampling_settings(),
        "interval_range": list(INTERVAL_RANGE),
        "retention_range": list(RETENTION_RANGE),
        "max_rows_range": list(MAX_ROWS_RANGE),
    }


@registry.command("sampling.settings")
def sampling_settings() -> SamplingSettingsResult:
    return _settings_result()


@registry.command("sampling.set_settings")
def sampling_set_settings(
    interval_seconds: int | None = None,
    retention_days: int | None = None,
    max_rows: int | None = None,
) -> SamplingSettingsResult:
    """Muda intervalo, guarda e limite de linhas; vale na próxima rodada das amostragens."""
    try:
        set_settings(
            settings_store,
            interval_seconds=interval_seconds,
            retention_days=retention_days,
            max_rows=max_rows,
        )
    except ValueError as exc:
        raise BridgeError(ErrorCode.INVALID_PARAMS, str(exc)) from None
    changed = {
        "intervalo (s)": interval_seconds,
        "guarda (dias)": retention_days,
        "limite de linhas": max_rows,
    }
    _log_action(
        "setting:history",
        "Histórico de clientes: "
        + ", ".join(f"{name} = {value}" for name, value in changed.items() if value is not None),
    )
    return _settings_result()


class HistoryStatsResult(HistoryStats):
    #: nome de cada conexão com histórico (a conexão pode ter sido apagada: nome vazio)
    names: dict[str, str]


def _history_stats() -> HistoryStatsResult:
    stats = SampleStore(get_database()).stats(_sampling_settings()["max_rows"])
    names = {
        str(c["connection_id"]): next(
            (r["name"] for r in connection_store().all() if r["id"] == c["connection_id"]), ""
        )
        for c in stats["connections"]
    }
    return {**stats, "names": names}


@registry.command("history.stats")
def history_stats() -> HistoryStatsResult:
    """Tamanho do histórico de clientes guardado no banco local, por conexão."""
    return _history_stats()


class HistoryClearResult(TypedDict):
    deleted: int
    stats: HistoryStatsResult


@registry.command("history.clear")
def history_clear(connection_id: int | None = None) -> HistoryClearResult:
    """Apaga o histórico de uma conexão (ou de todas, sem `connection_id`)."""
    started = time.monotonic()
    deleted = SampleStore(get_database()).clear(connection_id)
    _log_action(
        "setting:history_clear",
        f"Histórico de clientes apagado: {deleted} linhas",
        connection=connection_store().get(connection_id) if connection_id is not None else None,
        started=started,
    )
    return {"deleted": deleted, "stats": _history_stats()}


class HistoryCompactResult(TypedDict):
    expired: int
    compacted: int
    trimmed: int
    vacuumed: bool
    stats: HistoryStatsResult


@registry.command("history.compact")
def history_compact() -> HistoryCompactResult:
    """Roda já a retenção, a compactação e o limite de linhas, e devolve o espaço ao disco."""
    settings = _sampling_settings()
    store = SampleStore(get_database())
    done = store.maintain(dt.datetime.now(dt.UTC), settings["retention_days"], settings["max_rows"])
    if not done["vacuumed"]:
        store.db.vacuum()
    return {**done, "vacuumed": True, "stats": _history_stats()}


@registry.command("sampling.status")
def sampling_status(id: int) -> SamplerStatus:
    return _sampling_status(id)


HISTORY_HOURS = (1, 6, 24, 168)


@registry.command("clients.history")
def clients_history(
    id: int, user: str, application: str, client: str, hours: int = 1
) -> ClientHistory:
    """Linha do tempo de um cliente (usuário + programa + origem) nas últimas `hours` horas."""
    if hours not in HISTORY_HOURS:
        raise BridgeError(
            ErrorCode.INVALID_PARAMS,
            f"hours precisa ser um de {HISTORY_HOURS}",
            {"hours": HISTORY_HOURS},
        )
    with _connection_errors():
        connection_store().get(id)
    until = dt.datetime.now(dt.UTC).replace(microsecond=0)
    return SampleStore(get_database()).history(
        id,
        ClientKey(user, application, client_host(client)),
        since=until - dt.timedelta(hours=hours),
        until=until,
    )


class SessionHistory(TypedDict):
    """Visão aberta do histórico de um cliente: uma linha por sessão e leitura."""

    connection_id: int
    since: str
    until: str
    rows: list[SessionSample]
    truncated: bool


@registry.command("clients.history_sessions")
def clients_history_sessions(  # noqa: PLR0913, PLR0917
    id: int,
    user: str,
    application: str,
    client: str,
    hours: int = 1,
    pid: int | None = None,
    start: str | None = None,
    end: str | None = None,
) -> SessionHistory:
    """Leituras por sessão de um cliente; `pid` filtra uma sessão e `start`/`end` um ponto."""
    if hours not in HISTORY_HOURS:
        raise BridgeError(
            ErrorCode.INVALID_PARAMS,
            f"hours precisa ser um de {HISTORY_HOURS}",
            {"hours": HISTORY_HOURS},
        )
    if pid is not None and (isinstance(pid, bool) or not isinstance(pid, int)):
        raise BridgeError(ErrorCode.INVALID_PARAMS, "pid precisa ser um inteiro.")
    with _connection_errors():
        connection_store().get(id)
    until = dt.datetime.now(dt.UTC).replace(microsecond=0)
    since = until - dt.timedelta(hours=hours)
    try:
        if start is not None:
            since = max(since, dt.datetime.fromisoformat(start))
        if end is not None:
            until = min(until, dt.datetime.fromisoformat(end))
    except ValueError:
        raise BridgeError(ErrorCode.INVALID_PARAMS, "start e end precisam ser datas ISO.") from None
    rows, truncated = SampleStore(get_database()).session_samples(
        id, ClientKey(user, application, client_host(client)), since=since, until=until, pid=pid
    )
    return {
        "connection_id": id,
        "since": since.isoformat(),
        "until": until.isoformat(),
        "rows": rows,
        "truncated": truncated,
    }


# --- Pacote de regras -------------------------------------------------------------------


class RulesStatus(TypedDict):
    active: PackageInfo | None
    builtin: PackageInfo | None
    imported: PackageInfo | None
    errors: list[PackageError]


@registry.command("rules.import")
def rules_import(content_base64: str) -> RulesStatus:
    """Importa o pacote de regras baixado do site.

    Recebe os bytes do arquivo em base64, para o SHA-256 bater com o publicado no site.
    """
    try:
        data = base64.b64decode(content_base64, validate=True)
    except (TypeError, ValueError, binascii.Error):
        raise BridgeError(ErrorCode.INVALID_PARAMS, "content_base64 inválido.") from None
    try:
        import_package(data)
    except InvalidPackageError as exc:
        raise BridgeError(
            "invalid_rules_package",
            "O arquivo não é um pacote de regras válido.",
            {"errors": exc.errors[:20]},
        ) from None
    except PackageNotNewerError as exc:
        raise BridgeError(
            "rules_package_not_newer",
            str(exc),
            {"offered": exc.offered, "current": exc.current},
        ) from None
    return rules_status()


@registry.command("rules.status")
def rules_status() -> RulesStatus:
    """Pacote de regras em uso (versão e data), os disponíveis e os recusados."""
    catalog = get_catalog()
    active = catalog.active
    return {
        "active": active.info() if active else None,
        "builtin": catalog.builtin.info() if catalog.builtin else None,
        "imported": catalog.imported.info() if catalog.imported else None,
        "errors": list(catalog.errors),
    }


class CompareEntry(TypedDict):
    rule_id: str
    title: dict[str, str]
    technical_term: str
    sql: str
    suggestion: dict[str, str]
    suggested_sql: str | None
    suggested_kind: str | None
    versions: dict[str, str | None]


class CompareSide(TypedDict):
    engine: str
    target: str


class CompareAction(TypedDict):
    id: str
    area: str
    title: dict[str, str]
    #: lado ("engine-target") -> como fazer nesse lado, ou None se o pacote não cobre
    sides: dict[str, CompareEntry | None]


class RulesCompare(TypedDict):
    package_version: str | None
    sides: list[CompareSide]
    actions: list[CompareAction]


@registry.command("rules.compare")
def rules_compare() -> RulesCompare:
    """Tabela comparativa: cada ação dos diagnósticos e como fazê-la em cada banco e versão.

    Sai só do pacote de regras em uso. A ação é o id da regra sem o banco (`locks.blocked`), então
    ações que existem só num banco aparecem com o outro lado vazio.
    """
    package = get_catalog().active
    if package is None:
        return {"package_version": None, "sides": [], "actions": []}
    sides: list[CompareSide] = [
        {"engine": target["engine"], "target": target["version"]}
        for target in package.info()["targets"]
    ]
    actions: dict[str, CompareAction] = {}
    for rule in package.rules:
        action_id = rule["id"].split(".", 1)[1]
        action = actions.setdefault(
            action_id,
            {"id": action_id, "area": rule["area"], "title": rule["title"], "sides": {}},
        )
        for side in sides:
            if not rule_applies(rule, side["engine"], side["target"]):
                continue
            suggested = rule.get("suggested_sql")
            action["sides"][f"{side['engine']}-{side['target']}"] = {
                "rule_id": rule["id"],
                "title": rule["title"],
                "technical_term": rule["technical_term"],
                "sql": rule["query"]["sql"],
                "suggestion": rule["suggestion"],
                "suggested_sql": suggested["sql"] if suggested else None,
                "suggested_kind": suggested["kind"] if suggested else None,
                "versions": {"min": rule["versions"]["min"], "max": rule["versions"].get("max")},
            }
    for action in actions.values():
        for side in sides:
            action["sides"].setdefault(f"{side['engine']}-{side['target']}", None)
    return {
        "package_version": package.version,
        "sides": sides,
        "actions": sorted(actions.values(), key=lambda a: (a["area"], a["id"])),
    }


# --- Diagnóstico ------------------------------------------------------------------------

AREAS = (
    "indexes",
    "tables",
    "locks",
    "clients",
    "logs",
    "queries",
    "config",
    "replication",
    "disk",
)


class DiagnosticsResult(TypedDict):
    connection: ConnectionRecord
    version: ServerVersionDict
    rules: RulesSelection
    area: str | None
    language: str
    findings: list[Finding]
    errors: list[RuleError]
    rules_run: int
    duration_ms: int
    cancelled: bool


class _DiagnosticContext(TypedDict):
    session: Session
    version: ServerVersion
    selection: RulesSelection
    rules: list[dict[str, Any]]
    language: str
    limits: dict[str, float]


@contextmanager
def _diagnostic_session(id: int, password: str | None) -> Iterator[_DiagnosticContext]:
    """Sessão somente leitura numa conexão salva, com as regras da versão detectada.

    Com a conexão ligada usa a sessão dela, sem pedir senha; uma queda pelo banco desliga
    a conexão (`connection_lost`). Sem conexão ligada, abre uma sessão só para esta leitura.
    """
    live = live_connections().get(id) if password is None else None
    if live is None:
        with _one_shot_session(id, password) as session, _session_context(id, session) as ctx:
            yield ctx
        return
    try:
        with live.reading() as session, _session_context(id, session) as ctx:
            yield ctx
    except DbAccessError as exc:
        if exc.kind == ErrorKind.CONNECTION_LOST:
            raise _drop_connection(id, exc.detail) from None
        raise BridgeError(exc.kind, exc.message, {"detail": exc.detail}) from None
    except BridgeError as exc:
        if exc.code == ErrorKind.CONNECTION_LOST:
            detail = exc.details.get("detail", "") if exc.details else ""
            raise _drop_connection(id, str(detail)) from None
        raise


@contextmanager
def _one_shot_session(id: int, password: str | None) -> Iterator[Session]:
    store = connection_store()
    _, item, password = _saved_connection(store, id, password)
    # diagnóstico é sempre só leitura, com ou sem modo seguro (ADR-008)
    params = connection_params(item, password, read_only=True)
    try:
        session = open_session(params)
    except DbAccessError as exc:
        raise BridgeError(exc.kind, exc.message, {"detail": exc.detail}) from None
    try:
        yield session
    finally:
        session.close()


@contextmanager
def _session_context(id: int, session: Session) -> Iterator[_DiagnosticContext]:
    version = session.server_version
    connection_store().record_server_version(id, version.version)
    catalog = get_catalog()
    selection = catalog.select(version)
    rules = catalog.rules_for(version.engine, selection["target"]) if selection["target"] else []
    yield {
        "session": session,
        "version": version,
        "selection": selection,
        "rules": rules,
        "language": settings_store.get_language() or "pt",
        "limits": {
            pid: eff["value"]
            for pid, eff in limits_store().effective(all_limit_params(), id).items()
        },
    }


@registry.command("progress.get")
def progress_get(run_id: str) -> progress.ProgressInfo | None:
    """Andamento de um diagnóstico que a interface iniciou com `run_id`."""
    return progress.get(run_id)


@registry.command("progress.cancel")
def progress_cancel(run_id: str) -> bool:
    """Pede para o diagnóstico parar antes da próxima regra; False se já terminou."""
    return progress.cancel(run_id)


@registry.command("diagnostics.run")
def diagnostics_run(
    id: int, area: str | None = None, password: str | None = None
) -> DiagnosticsResult:
    """Roda as regras da versão detectada (de uma área ou todas) em sessão somente leitura."""
    if area is not None and area not in AREAS:
        raise BridgeError(ErrorCode.INVALID_PARAMS, f"Área desconhecida: {area}", {"areas": AREAS})
    with _diagnostic_session(id, password) as ctx:
        rules = ctx["rules"]
        if area is not None:
            rules = [r for r in rules if r["area"] == area]
        result = run_rules(ctx["session"], rules, language=ctx["language"], limits=ctx["limits"])
    return {
        "connection": connection_store().get(id),
        "version": ctx["version"].to_dict(),
        "rules": ctx["selection"],
        "area": area,
        "language": ctx["language"],
        **result,
    }


# --- Índices e tabelas ------------------------------------------------------------------


class TablesIndexesResult(TypedDict):
    connection: ConnectionRecord
    version: ServerVersionDict
    rules: RulesSelection
    language: str
    read_at: str
    inventory: Inventory
    # limites efetivos da conexão (inatividade, fragmentação...) para os selos da tela
    limits: dict[str, float]
    findings: list[Finding]
    errors: list[RuleError]
    rules_run: int
    duration_ms: int
    cancelled: bool


@registry.command("inventory.tables_indexes")
def inventory_tables_indexes(id: int, password: str | None = None) -> TablesIndexesResult:
    """Tabelas e índices com tamanho e uso, mais os achados das áreas `tables` e `indexes`."""
    with _diagnostic_session(id, password) as ctx:
        try:
            inventory = read_inventory(ctx["session"])
            if inventory["engine"] == "mysql":
                # o MySQL só sabe do uso comparando leituras guardadas dos contadores
                apply_mysql_usage(
                    inventory, ctx["session"], UsageSnapshots(get_database(), id), ctx["limits"]
                )
            else:
                apply_usage(inventory, ctx["limits"])
        except DbAccessError as exc:
            raise BridgeError(exc.kind, exc.message, {"detail": exc.detail}) from None
        rules = [r for r in ctx["rules"] if r["area"] in ("tables", "indexes")]
        result = run_rules(ctx["session"], rules, language=ctx["language"], limits=ctx["limits"])
    return {
        "connection": connection_store().get(id),
        "version": ctx["version"].to_dict(),
        "rules": ctx["selection"],
        "language": ctx["language"],
        "read_at": dt.datetime.now(dt.UTC).isoformat(timespec="seconds"),
        "inventory": inventory,
        "limits": ctx["limits"],
        **result,
    }


# --- Esquema para o diagrama ER --------------------------------------------------------


class SchemaResult(TypedDict):
    connection: ConnectionRecord
    version: ServerVersionDict
    read_at: str
    schema: SchemaView


@registry.command("schema.read")
def schema_read(id: int, password: str | None = None) -> SchemaResult:
    """Tabelas, colunas, chaves, relações (com cardinalidade), índices e DDL do banco."""
    with _diagnostic_session(id, password) as ctx:
        try:
            schema = read_schema(ctx["session"])
        except DbAccessError as exc:
            raise BridgeError(exc.kind, exc.message, {"detail": exc.detail}) from None
    return {
        "connection": connection_store().get(id),
        "version": ctx["version"].to_dict(),
        "read_at": dt.datetime.now(dt.UTC).isoformat(timespec="seconds"),
        "schema": schema,
    }


class ErPositionsResult(TypedDict):
    id: int
    positions: dict[str, list[float]]


@registry.command("er.get_positions")
def er_get_positions(id: int) -> ErPositionsResult:
    """Posições que o usuário deu às tabelas do diagrama desta conexão."""
    positions = ErPositions(settings_store).get(id)
    return {"id": id, "positions": {k: list(v) for k, v in positions.items()}}


@registry.command("er.save_positions")
def er_save_positions(id: int, positions: dict[str, Any]) -> ErPositionsResult:
    if not isinstance(positions, dict):
        raise BridgeError(ErrorCode.INVALID_PARAMS, "positions precisa ser um objeto.")
    try:
        saved = ErPositions(settings_store).save(id, positions)
    except ValueError as exc:
        raise BridgeError(ErrorCode.INVALID_PARAMS, str(exc)) from None
    return {"id": id, "positions": {k: list(v) for k, v in saved.items()}}


# --- Clientes conectados ----------------------------------------------------------------


class ClientsResult(TypedDict):
    connection: ConnectionRecord
    version: ServerVersionDict
    rules: RulesSelection
    language: str
    read_at: str
    clients: Clients
    sampling: SamplerStatus
    findings: list[Finding]
    errors: list[RuleError]
    rules_run: int
    duration_ms: int
    cancelled: bool


@registry.command("clients.list")
def clients_list(id: int, password: str | None = None) -> ClientsResult:
    """Sessões conectadas agora, mais os achados da área `clients` (ligados pela coluna `pid`)."""
    with _diagnostic_session(id, password) as ctx:
        try:
            clients = read_clients(ctx["session"])
        except DbAccessError as exc:
            raise BridgeError(exc.kind, exc.message, {"detail": exc.detail}) from None
        record = connection_store().get(id)
        own = own_session_pids(record["host"], record["port"])
        for session in clients["sessions"]:
            session["own"] = session["pid"] in own
        rules = [r for r in ctx["rules"] if r["area"] == "clients"]
        result = run_rules(ctx["session"], rules, language=ctx["language"], limits=ctx["limits"])
    return {
        "connection": connection_store().get(id),
        "version": ctx["version"].to_dict(),
        "rules": ctx["selection"],
        "language": ctx["language"],
        "read_at": dt.datetime.now(dt.UTC).isoformat(timespec="seconds"),
        "clients": clients,
        "sampling": _sampling_status(id),
        **result,
    }


# --- Logs de acesso ---------------------------------------------------------------------


class AccessLogResult(TypedDict):
    connection: ConnectionRecord
    version: ServerVersionDict
    rules: RulesSelection
    language: str
    read_at: str
    access_log: AccessLog
    findings: list[Finding]
    errors: list[RuleError]
    rules_run: int
    duration_ms: int
    cancelled: bool


@registry.command("logs.access")
def logs_access(id: int, password: str | None = None) -> AccessLogResult:
    """Se o servidor registra os acessos e, quando o app consegue ler, os mais recentes."""
    with _diagnostic_session(id, password) as ctx:
        try:
            access_log = read_access_log(ctx["session"])
        except DbAccessError as exc:
            raise BridgeError(exc.kind, exc.message, {"detail": exc.detail}) from None
        rules = [r for r in ctx["rules"] if r["area"] == "logs"]
        result = run_rules(ctx["session"], rules, language=ctx["language"], limits=ctx["limits"])
    return {
        "connection": connection_store().get(id),
        "version": ctx["version"].to_dict(),
        "rules": ctx["selection"],
        "language": ctx["language"],
        "read_at": dt.datetime.now(dt.UTC).isoformat(timespec="seconds"),
        "access_log": access_log,
        **result,
    }


# --- Servidor: limites, conexões e pico -------------------------------------------------


class ServerResult(TypedDict):
    connection: ConnectionRecord
    version: ServerVersionDict
    rules: RulesSelection
    language: str
    read_at: str
    server: ServerInfo
    #: limites do app em uso (Configurações), para a tela mostrar de onde vem o aviso
    limits: dict[str, float]


def _local_peak(connection_id: int) -> LocalPeak | None:
    found = SampleStore(get_database()).peak_sessions(connection_id)
    if found is None:
        return None
    peak, at, since = found
    return {"peak": peak, "at": at, "since": since}


@contextmanager
def _server_view(id: int, password: str | None, engine: str) -> Iterator[Session | None]:
    """PostgreSQL: sessão sem o tempo limite do app, para ler os limites do servidor.

    A sessão de leitura das abas impõe o próprio `statement_timeout`; sem esta, a tela mostraria o
    do app no lugar do configurado no servidor. Se não abrir, a tela usa a sessão de leitura e
    marca o valor como o da sessão (`session_override`).
    """
    if engine != "postgresql":
        yield None
        return
    session: Session | None = None
    try:
        _, item, secret = _saved_connection(connection_store(), id, password)
        params = replace(connection_params(item, secret, read_only=True), inherit_timeouts=True)
        session = open_session(params)
    except (BridgeError, DbAccessError):
        session = None
    try:
        yield session
    finally:
        if session is not None:
            session.close()


@registry.command("server.info")
def server_info(id: int, password: str | None = None) -> ServerResult:
    """Limites de tempo e de conexões do servidor, uso agora e pico (só leitura)."""
    with _diagnostic_session(id, password) as ctx:
        engine = ctx["version"].engine
        with _server_view(id, password, engine) as server_view:
            try:
                info = read_server(
                    ctx["session"],
                    local_peak=_local_peak(id) if engine == "postgresql" else None,
                    warn_percent=int(ctx["limits"].get("connections_warn_pct", 80)),
                    server_view=server_view,
                )
            except DbAccessError as exc:
                raise BridgeError(exc.kind, exc.message, {"detail": exc.detail}) from None
    return {
        "connection": connection_store().get(id),
        "version": ctx["version"].to_dict(),
        "rules": ctx["selection"],
        "language": ctx["language"],
        "read_at": dt.datetime.now(dt.UTC).isoformat(timespec="seconds"),
        "server": info,
        "limits": ctx["limits"],
    }


# --- Usuários e atividade --------------------------------------------------------------


class UsersTabResult(TypedDict):
    connection: ConnectionRecord
    version: ServerVersionDict
    rules: RulesSelection
    language: str
    read_at: str
    users: UsersResult
    limits: dict[str, float]


@registry.command("users.list")
def users_list(id: int, password: str | None = None) -> UsersTabResult:
    """Contas com atividade nos últimos dias (limite de Configurações) e quantas interações."""
    with _diagnostic_session(id, password) as ctx:
        try:
            users = read_users(
                ctx["session"],
                UserSnapshots(get_database(), id),
                history_seen=SampleStore(get_database()).users_seen(id),
                limit_days=int(ctx["limits"].get("user_inactivity_days", 60)),
            )
        except DbAccessError as exc:
            raise BridgeError(exc.kind, exc.message, {"detail": exc.detail}) from None
    return {
        "connection": connection_store().get(id),
        "version": ctx["version"].to_dict(),
        "rules": ctx["selection"],
        "language": ctx["language"],
        "read_at": dt.datetime.now(dt.UTC).isoformat(timespec="seconds"),
        "users": users,
        "limits": ctx["limits"],
    }


@registry.command("users.error_log")
def users_error_log(
    id: int, user: str | None = None, thread_id: int | None = None, password: str | None = None
) -> ErrorLogResult:
    """Conexões que o servidor derrubou, por usuário ou pelo número da sessão (MySQL 8.0.22+)."""
    with _diagnostic_session(id, password) as ctx:
        try:
            return read_error_log(ctx["session"], user=user or None, thread_id=thread_id)
        except DbAccessError as exc:
            raise BridgeError(exc.kind, exc.message, {"detail": exc.detail}) from None


@registry.command("users.limits")
def users_limits(id: int, user: str, host: str = "", password: str | None = None) -> UserLimitsInfo:
    """Os limites próprios de um usuário (MySQL: da conta `user@host`) ao lado dos do servidor."""
    with _diagnostic_session(id, password) as ctx:
        try:
            return read_user_limits(ctx["session"], user, host)
        except DbAccessError as exc:
            raise BridgeError(exc.kind, exc.message, {"detail": exc.detail}) from None


@registry.command("users.objects")
def users_objects(id: int, password: str | None = None) -> ObjectsResult:
    """Bancos, schemas e tabelas por usuário, com a origem (exato ou aproximado) e o período."""
    with _diagnostic_session(id, password) as ctx:
        try:
            return read_objects(ctx["session"])
        except DbAccessError as exc:
            raise BridgeError(exc.kind, exc.message, {"detail": exc.detail}) from None


@registry.command("queries.top")
def queries_top(  # noqa: PLR0913, PLR0917
    id: int,
    sort: str = "total_time",
    limit: int = DEFAULT_LIMIT,
    table: str | None = None,
    include_system: bool = False,
    password: str | None = None,
) -> HeavyQueriesResult:
    """As top N consultas mais pesadas (acumulado desde o reset das estatísticas), com filtro."""
    if sort not in SORTS:
        raise BridgeError("invalid_params", f"ordenação desconhecida: {sort}")
    with _diagnostic_session(id, password) as ctx:
        try:
            return read_heavy_queries(
                ctx["session"], sort=sort, limit=limit, table=table, include_system=include_system
            )
        except DbAccessError as exc:
            raise BridgeError(exc.kind, exc.message, {"detail": exc.detail}) from None


@registry.command("queries.snapshot")
def queries_snapshot(id: int, password: str | None = None) -> SnapshotInfo:
    """Guarda no SQLite local uma leitura do ranking (só texto normalizado e contagens)."""
    with _diagnostic_session(id, password) as ctx:
        try:
            result = collect(ctx["session"])
        except DbAccessError as exc:
            raise BridgeError(exc.kind, exc.message, {"detail": exc.detail}) from None
    if not result["available"]:
        raise BridgeError(
            "queries_unavailable",
            "Sem pg_stat_statements ou digest ligado não há o que guardar.",
            {"reason": result["reason"]},
        )
    return SnapshotStore(get_database(), id).save(result)


@registry.command("queries.snapshots")
def queries_snapshots(id: int) -> list[SnapshotInfo]:
    """Os snapshots guardados da conexão, do mais novo para o mais antigo."""
    return SnapshotStore(get_database(), id).list()


@registry.command("queries.snapshot_delete")
def queries_snapshot_delete(id: int, snapshot_id: int) -> bool:
    return SnapshotStore(get_database(), id).delete(snapshot_id)


@registry.command("queries.compare")
def queries_compare(  # noqa: PLR0913, PLR0917
    id: int,
    from_id: int,
    to_id: int | None = None,
    sort: str = "total_time",
    limit: int = DEFAULT_LIMIT,
    table: str | None = None,
    password: str | None = None,
) -> CompareResult:
    """O que mais pesou entre um snapshot e outro (ou agora, com `to_id` vazio)."""
    if sort not in SORTS:
        raise BridgeError("invalid_params", f"ordenação desconhecida: {sort}")
    store = SnapshotStore(get_database(), id)
    before = store.load(from_id)
    if before is None:
        raise BridgeError("snapshot_not_found", "Esse snapshot não existe mais.", {"id": from_id})
    if to_id is not None:
        after = store.load(to_id)
        if after is None:
            raise BridgeError("snapshot_not_found", "Esse snapshot não existe mais.", {"id": to_id})
        with _connection_errors():
            engine = connection_store().get(id)["engine"]
    else:
        with _diagnostic_session(id, password) as ctx:
            try:
                live = collect(ctx["session"])
            except DbAccessError as exc:
                raise BridgeError(exc.kind, exc.message, {"detail": exc.detail}) from None
        if not live["available"]:
            raise BridgeError(
                "queries_unavailable",
                "Sem pg_stat_statements ou digest ligado não há leitura de agora.",
                {"reason": live["reason"]},
            )
        after = live_point(live)
        engine = live["engine"]
    return compare(engine, before, after, to_now=to_id is None, sort=sort, limit=limit, table=table)


# --- Relatório por aba ------------------------------------------------------------------


class ReportResult(TypedDict):
    filename: str
    markdown: str
    html: str
    title: str
    #: a leitura da aba falhou (ex.: sem permissão) e o relatório diz o que ficou de fora
    partial: bool
    #: o usuário cancelou durante a leitura: nada foi montado nem deve ser gravado
    cancelled: bool


class ReportSaved(TypedDict):
    path: str | None
    cancelled: bool


# erros que o relatório não engole: a interface precisa pedir a senha ou refazer a conexão
_REPORT_RAISE = {"password_required", ErrorKind.CONNECTION_LOST}


def _read_tab(tab: str, id: int, password: str | None) -> dict[str, Any]:
    if tab in ("overview", "locks"):
        return dict(diagnostics_run(id, None if tab == "overview" else tab, password))
    readers = {
        "tables-indexes": inventory_tables_indexes,
        "clients": clients_list,
        "server": server_info,
        "users": users_list,
    }
    return dict(readers.get(tab, logs_access)(id, password))


@registry.command("report.build")
def report_build(id: int, tab: str, password: str | None = None) -> ReportResult:
    """Relatório da aba em Markdown e HTML imprimível, só com o que o usuário da conexão leu.

    Se a leitura da aba falha por permissão, o relatório sai mesmo assim, dizendo o que ficou sem
    ler. Falta de senha e queda da conexão voltam como erro, para a interface tratar.
    """
    if tab not in REPORT_TABS:
        raise BridgeError(
            ErrorCode.INVALID_PARAMS, f"Aba desconhecida: {tab}", {"tabs": REPORT_TABS}
        )
    record = connection_store().get(id)
    result: dict[str, Any] | None = None
    read_error: dict[str, str] | None = None
    progress.set_stage("read")
    try:
        result = _read_tab(tab, id, password)
    except BridgeError as exc:
        if exc.code in _REPORT_RAISE:
            raise
        read_error = {"code": exc.code, "message": exc.message}
        # o que ainda dá para ler: os achados da área, sem a lista que falhou
        area = {"tables-indexes": "tables", "clients": "clients", "access-log": "logs"}.get(tab)
        if area is not None:
            try:
                result = dict(diagnostics_run(id, area, password))
            except BridgeError as inner:
                if inner.code in _REPORT_RAISE:
                    raise
    run = progress.current()
    if run is not None and run.cancelled:
        return {
            "filename": "",
            "markdown": "",
            "html": "",
            "title": "",
            "partial": False,
            "cancelled": True,
        }
    extra: dict[str, Any] = {}
    if tab == "users" and result is not None:
        try:  # o log de erros é um complemento: sem ele o relatório sai só com as contas
            extra["error_log"] = dict(users_error_log(id, password=password))
        except BridgeError as exc:
            if exc.code in _REPORT_RAISE:
                raise
    progress.set_stage("format")
    language = str(result["language"]) if result and "language" in result else _report_language()
    built = build_report(
        ReportInput(
            tab=tab,
            language=language,
            generated_at=dt.datetime.now(dt.UTC).isoformat(timespec="seconds"),
            connection=dict(record),
            result=result,
            read_error=read_error,
            app_version=f"{APP_NAME} {__version__}",
            extra=extra,
        )
    )
    partial = read_error is not None or bool(result and result.get("errors"))
    return {**built, "partial": partial, "cancelled": False}


def _report_language() -> str:
    return str(settings_get().get("language") or "pt")


@registry.command("report.save")
def report_save(filename: str, content: str) -> ReportSaved:
    """Abre o "Salvar como" do sistema e grava o relatório; `cancelled` se o usuário desistir."""
    path = save_report(content, filename)
    return {"path": path, "cancelled": path is None}


# --- Intervenções -----------------------------------------------------------------------


class InterventionPreview(TypedDict):
    connection: ConnectionRecord
    intervention: InterventionInfo
    sql: str
    safe_mode: bool
    # bloqueada enquanto o modo seguro estiver ligado (ADR-008)
    blocked: bool


class InterventionStep(TypedDict):
    sql: str
    # resposta do banco ao comando (linhas devolvidas, ou "ok")
    result: str
    duration_ms: int


class SettingChange(TypedDict):
    name: str
    unit: str
    before: str | None
    after: str | None
    #: PostgreSQL: o valor novo foi gravado, mas só vale depois do reinício
    pending_restart: bool
    #: `server` (limite do servidor) ou `user` (limite de um usuário)
    scope: str


class InterventionRun(TypedDict):
    status: str
    result: str
    entry: LogEntry
    # o que aconteceu no banco, comando a comando
    steps: list[InterventionStep]
    duration_ms: int
    # o que a manutenção mudou na tabela, antes e depois; None nas outras intervenções
    maintenance: MaintenanceReport | None
    # o limite do servidor que a intervenção mudou, antes e depois; None nas outras
    change: SettingChange | None


@contextmanager
def _intervention_errors() -> Iterator[None]:
    try:
        yield
    except InterventionError as exc:
        raise BridgeError(exc.code, exc.message, exc.details or None) from None


def _prepare(
    id: int, intervention: str, params: dict[str, Any] | None
) -> tuple[ConnectionRecord, InterventionInfo, str]:
    with _connection_errors():
        record = connection_store().get(id)
    with _intervention_errors():
        item = get_intervention(intervention)
        if item.engine != record["engine"]:
            raise InterventionError(
                "intervention_wrong_engine",
                "Esta intervenção é de outro banco.",
                {"engine": item.engine, "connection_engine": record["engine"]},
            )
        if params is not None and not isinstance(params, dict):
            raise InterventionError("invalid_params", "params precisa ser um objeto.")
        sql = render_sql(item, params or {})
        if item.session_param is not None:
            pid = int(str((params or {})[item.session_param]).strip())
            if pid in own_session_pids(record["host"], record["port"]):
                raise InterventionError(
                    "own_session",
                    "Essa sessão é do próprio app: ele não cancela nem encerra a própria sessão.",
                    {"pid": pid},
                )
    return record, intervention_info(item), sql


@registry.command("interventions.list")
def interventions_list(engine: str | None = None) -> list[InterventionInfo]:
    return [intervention_info(i) for i in all_interventions(engine)]


@registry.command("interventions.preview")
def interventions_preview(
    id: int, intervention: str, params: dict[str, Any] | None = None
) -> InterventionPreview:
    """O comando exato, os textos e se a intervenção está bloqueada pelo modo seguro."""
    record, info, sql = _prepare(id, intervention, params)
    return {
        "connection": record,
        "intervention": info,
        "sql": sql,
        "safe_mode": record["safe_mode"],
        "blocked": record["safe_mode"],
    }


def _result_text(rows: list[tuple[Any, ...]]) -> str:
    if not rows:
        return "ok"
    return "; ".join(", ".join("NULL" if v is None else str(v) for v in row) for row in rows[:20])


def _watch_database(
    record: ConnectionRecord, item: ConnectionInput, password: str, session: Any
) -> contextlib.AbstractContextManager[None]:
    """Andamento real do comando que `session` vai rodar, lido do banco por outra sessão."""
    if progress.current() is None:
        return contextlib.nullcontext()
    engine = record["engine"]
    try:
        target = dbprogress.backend_id(session, engine)
    except DbAccessError:
        return contextlib.nullcontext()
    params_ro = connection_params(item, password, read_only=True)
    return dbprogress.watch(engine, lambda: open_session(params_ro), target)


def _maintenance_state(
    record: ConnectionRecord,
    item: ConnectionInput,
    password: str,
    target: tuple[str, str],
) -> dict[str, str | int | None] | None:
    """Estado da tabela antes ou depois da manutenção; None se não deu para ler."""
    try:
        reader = open_session(connection_params(item, password, read_only=True))
    except DbAccessError:
        return None
    try:
        return read_maintenance_state(reader, record["engine"], target[0], target[1])
    finally:
        reader.close()


def _maintenance_report(
    kind: Kind | None,
    engine: str,
    target: tuple[str, str],
    before: dict[str, str | int | None] | None,
    read_after: Callable[[], dict[str, str | int | None] | None],
) -> MaintenanceReport | None:
    if kind is None:
        return None
    return maintenance_compare(kind, engine, target, before, read_after())


def _setting_state(
    record: ConnectionRecord,
    item: ConnectionInput,
    password: str,
    name: str,
    account: tuple[str, str] | None = None,
) -> SettingState | None:
    """Valor do limite agora, por uma sessão só de leitura; None se não deu para ler.

    Com `account` (usuário, host), o valor é o do usuário: texto vazio quando ele não tem o seu e
    segue o do servidor.
    """
    try:
        params = replace(connection_params(item, password, read_only=True), inherit_timeouts=True)
        reader = open_session(params)
    except DbAccessError:
        return None
    try:
        if account is not None:
            info = read_user_limits(reader, *account)
            found = next((lim for lim in info["limits"] if lim["name"] == name), None)
            if found is None:
                return None
            return {
                "value": found["user_value"] or "",
                "pending_restart": False,
                "unit": found["unit"],
            }
        return read_setting(reader, record["engine"], name)
    except DbAccessError:
        return None
    finally:
        reader.close()


def _setting_change(
    name: str,
    before: SettingState | None,
    read_after: Callable[[], SettingState | None],
    scope: str = "server",
) -> SettingChange:
    after = read_after()
    # o PostgreSQL recarrega a configuração de forma assíncrona: dá alguns instantes
    for _ in range(6):
        if before is None or after is None or after["value"] != before["value"]:
            break
        if after["pending_restart"]:
            break
        time.sleep(0.25)
        after = read_after()
    state = after or before
    return {
        "name": name,
        "unit": state["unit"] if state else "",
        "before": before["value"] if before else None,
        "after": after["value"] if after else None,
        "pending_restart": bool(after and after["pending_restart"]),
        "scope": scope,
    }


def _observe_changes(  # noqa: PLR0913, PLR0917
    record: ConnectionRecord,
    item: ConnectionInput,
    password: str,
    setting: str | None,
    intervention_id: str,
    params: dict[str, Any] | None,
    user_setting: str | None = None,
) -> Callable[[], tuple[MaintenanceReport | None, SettingChange | None]]:
    """Lê o que a intervenção vai mudar (tabela ou limite do servidor) e devolve quem compara."""
    kind = MAINTENANCE.get(intervention_id)
    target = (str((params or {}).get("schema", "")), str((params or {}).get("table", "")))
    read_state = functools.partial(_maintenance_state, record, item, password, target)
    state_before = read_state() if kind is not None else None
    read_now = functools.partial(_setting_state, record, item, password, setting or "")
    setting_before = read_now() if setting else None
    account = (
        (
            str((params or {}).get("role") or (params or {}).get("user") or ""),
            str((params or {}).get("host", "")),
        )
        if user_setting
        else None
    )
    read_user = functools.partial(
        _setting_state, record, item, password, user_setting or "", account
    )
    user_before = read_user() if user_setting else None

    def compare() -> tuple[MaintenanceReport | None, SettingChange | None]:
        report = _maintenance_report(kind, record["engine"], target, state_before, read_state)
        change = _setting_change(setting, setting_before, read_now) if setting else None
        if user_setting:
            change = _setting_change(user_setting, user_before, read_user, "user")
        return report, change

    return compare


@registry.command("interventions.run")
def interventions_run(
    id: int,
    intervention: str,
    params: dict[str, Any] | None = None,
    confirmed: bool = False,
    password: str | None = None,
) -> InterventionRun:
    """Roda a intervenção (modo seguro desligado e `confirmed=True`) e registra o resultado."""
    record, info, sql = _prepare(id, intervention, params)
    if record["safe_mode"]:
        raise BridgeError(
            "safe_mode_on",
            "O modo seguro está ligado: desligue-o na conexão para rodar intervenções.",
            {"connection": record["name"]},
        )
    if confirmed is not True:
        raise BridgeError(
            "confirmation_required", "Confirme a intervenção depois de ver o comando.", {"sql": sql}
        )
    store = connection_store()
    _, item, password = _saved_connection(store, id, password)
    log = InterventionLog(get_database())
    params_rw = connection_params(item, password, read_only=False)
    declared = get_intervention(intervention)
    timeout_ms = declared.timeout_ms
    # cada comando roda sozinho, em autocommit (ALTER SYSTEM, VACUUM… não aceitam transação)
    statements = render_statements(declared, params or {})
    if timeout_ms is not None:
        params_rw = replace(params_rw, statement_timeout_ms=timeout_ms)
    try:
        session = open_session(params_rw)
    except DbAccessError as exc:
        raise BridgeError(exc.kind, exc.message, {"detail": exc.detail}) from None

    steps: list[InterventionStep] = []
    started = time.monotonic()

    def entry_for(status: str, result: str) -> NewLogEntry:
        return {
            "connection_id": id,
            "connection_name": record["name"],
            "intervention_id": info["id"],
            "sql": sql,
            "status": status,
            "result": result,
            "duration_ms": int((time.monotonic() - started) * 1000),
        }

    tracked = progress.current()
    stack = contextlib.ExitStack()
    stack.enter_context(_watch_database(record, item, password, session))
    compare = _observe_changes(
        record, item, password, declared.setting, info["id"], params, declared.user_setting
    )
    try:
        rows: list[tuple[Any, ...]] = []
        for number, statement in enumerate(statements, start=1):
            t0 = time.monotonic()
            if tracked is not None:
                tracked.begin_command(statement, number, len(statements))
            answer = session.fetch_all(statement)
            rows = answer or rows
            steps.append(
                {
                    "sql": statement,
                    "result": _result_text(answer),
                    "duration_ms": int((time.monotonic() - t0) * 1000),
                }
            )
    except DbAccessError as exc:
        entry = log.record(entry_for("error", f"{exc.kind}: {exc.detail or exc.message}"))
        raise BridgeError(
            exc.kind,
            exc.message,
            {
                "detail": exc.detail,
                "log_id": entry["id"],
                # o que já tinha rodado antes do erro (os comandos rodam em autocommit)
                "steps": steps,
                "failed_sql": statements[len(steps)],
            },
        ) from None
    finally:
        stack.close()
        session.close()
    entry = log.record(entry_for("ok", _result_text(rows)))
    report, change = compare()
    live = live_connections().get(id)
    if live is not None:
        # a próxima leitura das abas abre outra sessão e já vê o que a intervenção mudou
        live.reopen()
    return {
        "status": "ok",
        "result": entry["result"],
        "entry": entry,
        "steps": steps,
        "duration_ms": int((time.monotonic() - started) * 1000),
        "maintenance": report,
        "change": change,
    }


@registry.command("interventions.log")
def interventions_log(id: int | None = None, limit: int = 100) -> list[LogEntry]:
    """Intervenções executadas (mais novas primeiro), de uma conexão ou de todas."""
    return InterventionLog(get_database()).recent(
        id, max(1, min(int(limit), 500)), kinds=INTERVENTION_KINDS
    )


# --- Histórico de ações ----------------------------------------------------------------


class ActionsList(TypedDict):
    entries: list[LogEntry]
    #: quantas ações a tela mostra e por quantos dias elas ficam (Configurações)
    limit: int
    keep_days: int
    limit_range: list[int]
    keep_days_range: list[int]
    kinds: list[str]
    #: total que bate com o filtro (pode passar do que a tela mostra)
    total: int


def _actions_filters(connection_id: int | None, kind: str | None) -> None:
    _check_connection(connection_id)
    if kind is not None and kind not in KINDS:
        raise BridgeError(
            ErrorCode.INVALID_PARAMS, "Tipo de ação desconhecido.", {"kinds": list(KINDS)}
        )


@registry.command("actions.list")
def actions_list(connection_id: int | None = None, kind: str | None = None) -> ActionsList:
    """As últimas ações do usuário no app (padrão 30), com filtro por conexão e por tipo."""
    _actions_filters(connection_id, kind)
    prefs = ActionsPrefs(settings_store)
    history = InterventionLog(get_database())
    history.prune(prefs.keep_days())
    return {
        "entries": history.recent(connection_id, prefs.limit(), kind),
        "limit": prefs.limit(),
        "keep_days": prefs.keep_days(),
        "limit_range": list(LIMIT_RANGE),
        "keep_days_range": list(KEEP_DAYS_RANGE),
        "kinds": list(KINDS),
        "total": history.count(connection_id, kind),
    }


@registry.command("actions.set_settings")
def actions_set_settings(limit: int | None = None, keep_days: int | None = None) -> ActionsList:
    """Muda quantas ações a tela mostra e por quantos dias ficam guardadas."""
    try:
        ActionsPrefs(settings_store).set(limit, keep_days)
    except ValueError as exc:
        raise BridgeError(ErrorCode.INVALID_PARAMS, str(exc)) from None
    _log_action(
        "setting:actions",
        "Histórico de ações: "
        + ", ".join(
            f"{name} = {value}"
            for name, value in (("mostrar", limit), ("guardar (dias)", keep_days))
            if value is not None
        ),
    )
    return actions_list()


class ActionsExport(TypedDict):
    filename: str
    markdown: str


@registry.command("actions.export")
def actions_export(connection_id: int | None = None, kind: str | None = None) -> ActionsExport:
    """A lista de ações (com o mesmo filtro da tela) em Markdown, para salvar com report.save."""
    _actions_filters(connection_id, kind)
    entries = InterventionLog(get_database()).recent(
        connection_id, ActionsPrefs(settings_store).limit(), kind
    )
    stamp = dt.datetime.now().strftime("%Y%m%d-%H%M")
    return {
        "filename": f"historico-de-acoes-{stamp}.md",
        "markdown": export_markdown(entries, _report_language()),
    }


# --- Executar o comando sugerido de um achado ------------------------------------------

MAX_FINDING_STATEMENTS = 10


class FindingPreview(TypedDict):
    connection: ConnectionRecord
    statements: list[str]
    # "read": só lê (sessão somente leitura); "write": altera o banco
    kind: str
    safe_mode: bool
    # escrita bloqueada enquanto o modo seguro estiver ligado (ADR-008)
    blocked: bool


class FindingRun(TypedDict):
    kind: str
    results: list[StatementResult]
    steps: list[InterventionStep]
    duration_ms: int
    max_rows: int
    entry: LogEntry | None


def _finding_statements(statements: object, rule_id: object = "") -> list[str]:
    items = _statements(statements)
    if len(items) > MAX_FINDING_STATEMENTS:
        raise BridgeError(
            ErrorCode.INVALID_PARAMS,
            f"No máximo {MAX_FINDING_STATEMENTS} comandos por achado.",
            {"max": MAX_FINDING_STATEMENTS},
        )
    if any("<" in s and re.search(r"<[a-z_ ]+>", s) for s in items):
        raise BridgeError(
            "sql_incomplete",
            "O comando tem um trecho <entre sinais> para você preencher: use o editor SQL.",
        )
    if not isinstance(rule_id, str):
        raise BridgeError(ErrorCode.INVALID_PARAMS, "rule_id precisa ser um texto.")
    return items


def _finding_kind(items: list[str]) -> str:
    return "write" if write_statements(items) else "read"


@registry.command("findings.preview")
def findings_preview(id: int, statements: list[str]) -> FindingPreview:
    """Os comandos exatos do achado, se só leem ou alteram o banco e se o modo seguro barra."""
    items = _finding_statements(statements)
    with _connection_errors():
        record = connection_store().get(id)
    kind = _finding_kind(items)
    return {
        "connection": record,
        "statements": items,
        "kind": kind,
        "safe_mode": record["safe_mode"],
        "blocked": record["safe_mode"] and kind == "write",
    }


@registry.command("findings.run")
def findings_run(
    id: int,
    statements: list[str],
    rule_id: str = "",
    confirmed: bool = False,
    password: str | None = None,
) -> FindingRun:
    """Roda o comando sugerido de um achado depois da confirmação.

    Só leitura: sessão somente leitura, resultado em grade. Escrita: modo seguro desligado, uma
    sessão que escreve em autocommit (como as intervenções) e registro em `intervention_log`.
    """
    items = _finding_statements(statements, rule_id)
    preview = findings_preview(id, items)
    record = preview["connection"]
    kind = preview["kind"]
    if preview["blocked"]:
        raise BridgeError(
            "safe_mode_on",
            "O modo seguro está ligado: desligue-o na conexão para rodar comandos que alteram.",
            {"connection": record["name"]},
        )
    if confirmed is not True:
        raise BridgeError(
            "confirmation_required",
            "Confirme depois de ver o comando.",
            {"statements": items},
        )
    rows = EditorPrefs(settings_store, DEFAULT_MAX_ROWS).max_rows()
    store = connection_store()
    _, item, password = _saved_connection(store, id, password)
    read_only = kind == "read"
    params = connection_params(item, password, read_only=read_only)
    params = replace(params, statement_timeout_ms=EDITOR_TIMEOUT_MS)
    try:
        session = open_session(params)
    except DbAccessError as exc:
        raise BridgeError(exc.kind, exc.message, {"detail": exc.detail}) from None
    watcher = _watch_database(record, item, password, session)
    try:
        with watcher:
            run = run_statements(cast(CommandSession, session), items, rows)
    except DbAccessError as exc:
        raise BridgeError(exc.kind, exc.message, {"detail": exc.detail}) from None
    finally:
        session.close()
    results = run["results"]
    steps: list[InterventionStep] = [
        {
            "sql": r["sql"],
            "result": (
                "ok"
                if r["error"] is None and not r["row_count"]
                else f"{r['row_count']}"
                if r["error"] is None
                else (r["error"]["detail"] or r["error"]["message"])
            ),
            "duration_ms": r["duration_ms"],
        }
        for r in results
    ]
    entry: LogEntry | None = None
    if kind == "write":
        failed = next((r for r in results if r["error"] is not None), None)
        text = (
            f"{failed['error']['code']}: {failed['error']['detail'] or failed['error']['message']}"
            if failed is not None and failed["error"] is not None
            else "; ".join(s["result"] for s in steps)
        )
        entry = InterventionLog(get_database()).record(
            {
                "connection_id": id,
                "connection_name": record["name"],
                "intervention_id": f"finding:{rule_id or 'sugestao'}",
                "sql": "\n".join(items),
                "status": "error" if failed is not None else "ok",
                "result": text,
                "duration_ms": run["duration_ms"],
            }
        )
        live = live_connections().get(id)
        if live is not None:
            live.reopen()
    return {
        "kind": kind,
        "results": results,
        "steps": steps,
        "duration_ms": run["duration_ms"],
        "max_rows": rows,
        "entry": entry,
    }


# --- Editor SQL ------------------------------------------------------------------

EDITOR_SLOT = "editor"
# com o modo seguro desligado o editor usa outra sessão, que pode escrever
EDITOR_WRITE_SLOT = "editor-write"
# o editor roda o que o usuário escreveu: mais tempo que as leituras do diagnóstico (15 s)
EDITOR_TIMEOUT_MS = 60_000
MAX_EDITOR_STATEMENTS = 100


class EditorRunResult(TypedDict):
    results: list[StatementResult]
    duration_ms: int
    stopped: bool
    read_only: bool
    max_rows: int


def _statements(statements: object) -> list[str]:
    if not isinstance(statements, list) or not statements:
        raise BridgeError(ErrorCode.INVALID_PARAMS, "statements precisa ser uma lista não vazia.")
    if len(statements) > MAX_EDITOR_STATEMENTS:
        raise BridgeError(
            ErrorCode.INVALID_PARAMS,
            f"No máximo {MAX_EDITOR_STATEMENTS} comandos por vez.",
            {"max": MAX_EDITOR_STATEMENTS},
        )
    if not all(isinstance(s, str) and s.strip() for s in statements):
        raise BridgeError(ErrorCode.INVALID_PARAMS, "Cada comando precisa ser um texto não vazio.")
    return [str(s) for s in statements]


def _safe_mode_refusal(sql: str) -> StatementError | None:
    if classify(sql).kind == "read":
        return None
    return {
        "code": "safe_mode_write",
        "message": "Modo seguro ligado: comando de escrita não enviado ao banco.",
        "detail": "",
    }


@registry.command("editor.run")
def editor_run(
    id: int, statements: list[str], max_rows: int | None = None, confirmed: bool = False
) -> EditorRunResult:
    """Roda os comandos na sessão do editor da conexão ligada, um por vez.

    Modo seguro ligado: sessão somente leitura e a escrita nem vai ao banco
    (`safe_mode_write`). Desligado: sessão que escreve; se algum comando é escrita, só roda com
    `confirmed=True` (senão `confirmation_required` com os comandos de escrita).
    """
    items = _statements(statements)
    if max_rows is None:
        max_rows = EditorPrefs(settings_store, DEFAULT_MAX_ROWS).max_rows()
    if not isinstance(max_rows, int) or isinstance(max_rows, bool):
        raise BridgeError(ErrorCode.INVALID_PARAMS, "max_rows precisa ser inteiro.")
    max_rows = max(1, min(max_rows, MAX_ROWS_LIMIT))
    with _connection_errors():
        record = connection_store().get(id)
    live = live_connections().get(id)
    if live is None:
        raise BridgeError("not_connected", "Conecte a conexão para usar o editor SQL.", {"id": id})
    safe = record["safe_mode"]
    writes = [] if safe else write_statements(items)
    if writes and confirmed is not True:
        raise BridgeError(
            "confirmation_required",
            "Há comandos que alteram o banco: confirme antes de rodar.",
            {"statements": [items[i] for i in writes], "indexes": writes},
        )
    slot = EDITOR_SLOT if safe else EDITOR_WRITE_SLOT
    try:
        with live.using(slot, read_only=safe, timeout_ms=EDITOR_TIMEOUT_MS) as session:
            run = run_statements(
                cast(CommandSession, session),
                items,
                max_rows,
                refuse=_safe_mode_refusal if safe else None,
            )
    except DbAccessError as exc:
        if exc.kind == ErrorKind.CONNECTION_LOST:
            raise _drop_connection(id, exc.detail) from None
        raise BridgeError(exc.kind, exc.message, {"detail": exc.detail}) from None
    write_sql = {items[i] for i in writes}
    executed = [r for r in run["results"] if r["sql"] in write_sql]
    if executed:
        # escrita do editor entra no histórico de ações (só os comandos que alteram o banco)
        failed = next((r["error"] for r in executed if r["error"] is not None), None)
        _log_action(
            "editor:sql",
            ";\n".join(items[i] for i in writes),
            connection=record,
            status="error" if failed is not None else "ok",
            result=(
                f"{failed['code']}: {failed['detail'] or failed['message']}"
                if failed is not None
                else "; ".join(f"{r['row_count']} linhas" for r in executed)
            ),
            duration_ms=run["duration_ms"],
        )
    return {**run, "read_only": safe, "max_rows": max_rows}


# --- Edição rápida na grade ------------------------------------------------------------

EDIT_META_SLOT = "editor-meta"


class EditApplyError(TypedDict):
    code: str
    message: str
    detail: str
    # posição do comando que falhou
    index: int


class EditApplied(TypedDict):
    ok: bool
    statements: list[str]
    results: list[StatementResult]
    duration_ms: int
    # com erro, nada foi gravado
    rolled_back: bool
    error: EditApplyError | None
    entry: LogEntry | None


class EditPreview(TypedDict):
    statements: list[str]
    schema: str
    table: str


def _edit_meta(id: int, schema: str | None, table: str) -> tuple[ConnectionRecord, TableMeta]:
    with _connection_errors():
        record = connection_store().get(id)
    live = live_connections().get(id)
    if live is None:
        raise BridgeError("not_connected", "Conecte a conexão para editar a grade.", {"id": id})
    engine = cast(Engine, record["engine"])
    try:
        with live.using(EDIT_META_SLOT, read_only=True, timeout_ms=EDITOR_TIMEOUT_MS) as session:
            return record, read_table_meta(session, engine, TableRef(schema, table))
    except DbAccessError as exc:
        if exc.kind == ErrorKind.CONNECTION_LOST:
            raise _drop_connection(id, exc.detail) from None
        raise BridgeError(exc.kind, exc.message, {"detail": exc.detail}) from None
    except EditError as exc:
        raise BridgeError(exc.code, exc.message) from None


@registry.command("editor.edit_info")
def editor_edit_info(id: int, sql: str, columns: list[str]) -> EditInfo:
    """Esta grade pode ser editada? SELECT de uma tabela, chave nas colunas, sem modo seguro."""
    if not isinstance(sql, str) or not isinstance(columns, list):
        raise BridgeError(ErrorCode.INVALID_PARAMS, "sql e columns são obrigatórios.")
    with _connection_errors():
        record = connection_store().get(id)
    empty: EditInfo = {
        "editable": False,
        "reason": "",
        "schema": "",
        "table": "",
        "key": [],
        "columns": [],
    }
    if record["safe_mode"]:
        return {**empty, "reason": "safe_mode"}
    engine = cast(Engine, record["engine"])
    try:
        ref = parse_single_table(sql, engine)
    except EditError as exc:
        return {**empty, "reason": exc.code}
    try:
        _, meta = _edit_meta(id, ref.schema, ref.name)
    except BridgeError as exc:
        if exc.code == "table_not_found":
            return {**empty, "reason": "table_not_found"}
        raise
    return edit_info(meta, [str(c) for c in columns])


def _edit_statements(
    id: int, schema: str, table: str, key: list[str], changes: Changes
) -> tuple[ConnectionRecord, list[str], TableMeta]:
    record, meta = _edit_meta(id, schema, table)
    if not isinstance(changes, dict) or not all(
        isinstance(changes.get(k), list) for k in ("updates", "inserts", "deletes")
    ):
        raise BridgeError(
            ErrorCode.INVALID_PARAMS, "changes precisa de updates, inserts e deletes."
        )
    try:
        statements = build_statements(cast(Engine, record["engine"]), meta, key, changes)
    except EditError as exc:
        raise BridgeError(exc.code, exc.message) from None
    return record, statements, meta


@registry.command("editor.edit_preview")
def editor_edit_preview(
    id: int, schema: str, table: str, key: list[str], changes: Changes
) -> EditPreview:
    """Os comandos exatos (UPDATE, INSERT, DELETE) das mudanças pendentes."""
    record, statements, meta = _edit_statements(id, schema, table, key, changes)
    if record["safe_mode"]:
        raise BridgeError("safe_mode_on", "O modo seguro está ligado: desligue-o para editar.")
    return {"statements": statements, "schema": meta["schema"], "table": meta["table"]}


@registry.command("editor.edit_apply")
def editor_edit_apply(  # noqa: PLR0913, PLR0917
    id: int,
    schema: str,
    table: str,
    key: list[str],
    changes: Changes,
    confirmed: bool = False,
    password: str | None = None,
) -> EditApplied:
    """Aplica as mudanças numa transação: se um comando falhar ou afetar ≠ 1 linha, nada grava."""
    record, statements, _ = _edit_statements(id, schema, table, key, changes)
    if record["safe_mode"]:
        raise BridgeError(
            "safe_mode_on",
            "O modo seguro está ligado: desligue-o na conexão para editar.",
            {"connection": record["name"]},
        )
    if confirmed is not True:
        raise BridgeError(
            "confirmation_required", "Confirme depois de ver a prévia.", {"statements": statements}
        )
    store = connection_store()
    _, item, password = _saved_connection(store, id, password)
    params = replace(
        connection_params(item, password, read_only=False), statement_timeout_ms=EDITOR_TIMEOUT_MS
    )
    try:
        session = open_session(params)
    except DbAccessError as exc:
        raise BridgeError(exc.kind, exc.message, {"detail": exc.detail}) from None
    writer = cast(CommandSession, session)
    begin = "BEGIN" if record["engine"] == "postgresql" else "START TRANSACTION"
    results: list[StatementResult] = []
    error: EditApplyError | None = None
    started = time.monotonic()
    try:
        writer.run(begin, 1)
        for index, sql in enumerate(statements):
            t0 = time.monotonic()
            try:
                answer = writer.run(sql, 1)
            except DbAccessError as exc:
                if exc.kind == ErrorKind.CONNECTION_LOST:
                    raise
                error = {
                    "code": exc.kind,
                    "message": exc.message,
                    "detail": exc.detail,
                    "index": index,
                }
                break
            affected = int(answer.row_count or 0)
            results.append(
                {
                    "sql": sql,
                    "columns": [],
                    "rows": [],
                    "row_count": affected,
                    "truncated": False,
                    "duration_ms": int((time.monotonic() - t0) * 1000),
                    "error": None,
                }
            )
            if expects_one_row(sql) and affected != 1:
                error = {
                    "code": "rows_mismatch",
                    "message": "Afetaria um número de linhas diferente de 1: nada foi gravado.",
                    "detail": str(affected),
                    "index": index,
                }
                break
        writer.run("ROLLBACK" if error else "COMMIT", 1)
    except DbAccessError as exc:
        # a sessão morreu no meio: o banco desfaz a transação aberta
        raise BridgeError(exc.kind, exc.message, {"detail": exc.detail}) from None
    finally:
        session.close()
    entry = InterventionLog(get_database()).record(
        {
            "connection_id": id,
            "connection_name": record["name"],
            "intervention_id": "editor:grid",
            "sql": ";\n".join(statements),
            "status": "error" if error else "ok",
            "result": (
                f"{error['code']}: {error['detail'] or error['message']}" if error else "ok"
            ),
            "duration_ms": int((time.monotonic() - started) * 1000),
        }
    )
    live = live_connections().get(id)
    if live is not None and error is None:
        live.reopen()
    return {
        "ok": error is None,
        "statements": statements,
        "results": results,
        "duration_ms": int((time.monotonic() - started) * 1000),
        "rolled_back": error is not None,
        "error": error,
        "entry": entry,
    }


class EditorSettings(TypedDict):
    max_rows: int
    choices: list[int]


@registry.command("editor.settings")
def editor_settings() -> EditorSettings:
    """Limite de linhas da grade do editor."""
    prefs = EditorPrefs(settings_store, DEFAULT_MAX_ROWS)
    return {"max_rows": prefs.max_rows(), "choices": list(ROW_LIMIT_CHOICES)}


@registry.command("editor.set_settings")
def editor_set_settings(max_rows: int) -> EditorSettings:
    prefs = EditorPrefs(settings_store, DEFAULT_MAX_ROWS)
    try:
        prefs.set_max_rows(max_rows)
    except ValueError as exc:
        raise BridgeError(
            ErrorCode.INVALID_PARAMS, str(exc), {"choices": list(ROW_LIMIT_CHOICES)}
        ) from None
    _log_action("setting:editor", f"Limite de linhas do editor: {max_rows}")
    return editor_settings()


class EditorText(TypedDict):
    id: int
    text: str


@registry.command("editor.get_text")
def editor_get_text(id: int) -> EditorText:
    """Texto do editor da conexão, guardado entre aberturas do app."""
    return {"id": id, "text": EditorTexts(settings_store).get(id)}


@registry.command("editor.save_text")
def editor_save_text(id: int, text: str) -> EditorText:
    if not isinstance(text, str):
        raise BridgeError(ErrorCode.INVALID_PARAMS, "text precisa ser um texto.")
    try:
        EditorTexts(settings_store).save(id, text)
    except ValueError as exc:
        raise BridgeError(ErrorCode.INVALID_PARAMS, str(exc), {"max": MAX_TEXT_CHARS}) from None
    return {"id": id, "text": text}
