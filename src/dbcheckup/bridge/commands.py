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
from typing import Any, Literal, NotRequired, TypedDict, cast

from dbcheckup import APP_NAME, __version__
from dbcheckup.access.clone import ClonePlan, read_clone_plan
from dbcheckup.access.grants import AccessGrantsError, GrantsResult, read_grants
from dbcheckup.access.reconcile import ReconcilePlan, read_reconcile_plan
from dbcheckup.access.roles import AccessRolesResult, read_access_roles
from dbcheckup.accesslog import AccessLog, read_access_log
from dbcheckup.altertable import (
    CHECK_TIMEOUT_MS,
    DesignCheck,
    DesignError,
    DesignPlan,
    LeftoverIndex,
    Msg,
    Outcome,
    RunStep,
    Statement,
    TableDesign,
    TableInfo,
    build_plan,
    check_design,
    execute,
    leftover_index,
    msg,
    parse_changes,
    read_table,
    table_design,
)
from dbcheckup.altertable import Changes as DesignChanges
from dbcheckup.audit import (
    TABLES_RULE_SUFFIX,
    CriticalTables,
    QuestionState,
    build_readiness_report,
    evaluate,
)
from dbcheckup.audit import rollout as audit_rollout
from dbcheckup.audit import trail as audit_trail
from dbcheckup.bridge import cancel as cancelling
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
from dbcheckup.context import CounterContext, read_context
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
    Intervention,
    InterventionError,
    InterventionInfo,
    InterventionLog,
    LogEntry,
    NewLogEntry,
    all_interventions,
    get_intervention,
    mask_secrets,
    render_sql,
    render_statements,
    repeat_values,
    rest_of_value,
    secret_values,
)
from dbcheckup.interventions.access_many import (
    AccountImpact,
    read_account_impact,
    refuse_own_account,
)
from dbcheckup.interventions.access_users import OpenSession, read_user_sessions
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
    COUNTERS_MIN_AGE_DAYS,
    EDITOR_TIMEOUT_S,
    SESSION_DURATION_MARGIN_PCT,
    LimitError,
    LimitsStore,
    ParamDef,
    Texts,
    app_params,
    merge_params,
    rule_param_defs,
)
from dbcheckup.listen import (
    IoTotal,
    Listener,
    ListenerStatus,
    ListenSet,
    ListenSetError,
    ListenStore,
    Sources,
    StoredEvent,
    StoredIo,
    TimelineResult,
    bucket_seconds_for,
    build_listen_report,
    build_timeline,
    heavy_for_tables,
    listener_manager,
    probe_sources,
)
from dbcheckup.live import SessionOpener, live_connections
from dbcheckup.live.background import (
    BackgroundJob,
    BackgroundNotice,
    Job,
    background_runs,
    run_with_limit,
)
from dbcheckup.privileges import (
    Catalog,
    PrivilegeReport,
    catalog_for,
    check_privileges,
)
from dbcheckup.privileges import NotReadOnlyError as PrivilegesNotReadOnlyError
from dbcheckup.queries import (
    DEFAULT_LIMIT,
    MAX_LIMIT,
    SORTS,
    CompareResult,
    FullTextStore,
    HeavyQueriesResult,
    SnapshotInfo,
    SnapshotStore,
    collect,
    compare,
    live_point,
    read_heavy_queries,
)
from dbcheckup.report import TABS as REPORT_TABS
from dbcheckup.report import ReportInput, build_report, save_report, save_report_bytes
from dbcheckup.report import tabular as report_tabular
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
    SeenClient,
    SessionSample,
    client_host,
    get_settings,
    sampler_manager,
    set_settings,
)
from dbcheckup.schema import (
    Edge,
    ErPositions,
    SchemaNames,
    SchemaView,
    TableSelection,
    read_neighbors,
    read_schema,
    read_schema_names,
)
from dbcheckup.schema.sample import SAMPLE_TIMEOUT_MS, SampleError, TableSample, read_sample
from dbcheckup.server import (
    ErrorLogResult,
    GroupCheck,
    LocalPeak,
    NotReadOnlyError,
    ObjectsResult,
    ServerInfo,
    SessionLimits,
    SettingState,
    UserLimitsInfo,
    UserSnapshots,
    UsersResult,
    extract_tables,
    read_error_log,
    read_grant_state,
    read_group_check,
    read_objects,
    read_server,
    read_session_limits,
    read_setting,
    read_user_limits,
    read_users,
)
from dbcheckup.settings import SUPPORTED_LANGUAGES, SettingsStore
from dbcheckup.storage import get_database
from dbcheckup.tracking import (
    PERIOD_HOURS as TRACKING_HOURS,
)
from dbcheckup.tracking import (
    CollectorStatus,
    JoinSuggestion,
    PreviousCandidate,
    SourceStatus,
    Tracking,
    TrackingCollector,
    TrackingDetail,
    TrackingError,
    TrackingStore,
    VersionInput,
    build_detail,
    executions_csv,
    executions_from_samples,
    session_digest,
    suggest_join,
    suggest_previous,
    write_target,
)
from dbcheckup.tracking import probe_sources as tracking_probe_sources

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
    listener_manager().stop_connection(id)
    live_connections().close(id)
    return record


@registry.command("connections.delete")
def connections_delete(id: int) -> None:
    sampler_manager().stop(id)
    listener_manager().stop_connection(id)
    live_connections().close(id)
    EditorTexts(settings_store).delete(id)
    ErPositions(settings_store).delete(id)
    TableSelection(settings_store).delete(id)
    CriticalTables(settings_store).delete(id)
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
    # O que o usuário testado pode fazer; None quando a verificação não deu certo
    privileges: PrivilegeReport | None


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
    return {
        "version": version.to_dict(),
        "rules": select_rules(version),
        "privileges": _test_privileges(item, password or "", version),
    }


def _test_privileges(
    item: ConnectionInput, password: str, version: ServerVersion
) -> PrivilegeReport | None:
    """Privilégios do usuário testado: sessão só leitura aberta e fechada aqui, nada é
    gravado. Qualquer falha dá `None`: o teste da conexão continua valendo."""
    try:
        session = open_session(connection_params(item, password, read_only=True))
    except DbAccessError:
        return None
    try:
        return check_privileges(session, version.engine, version)
    except (DbAccessError, PrivilegesNotReadOnlyError):
        return None
    finally:
        session.close()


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
    listener_manager().stop_connection(id)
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
    """O banco derrubou a sessão do app no meio de um comando.

    O app abre outra sessão com a senha em memória e avisa para rodar de novo
    (`reconnected`, a conexão segue ligada). Só quando nem isso dá (servidor fora, senha trocada)
    desliga a conexão e devolve `connection_lost` para a interface pedir para conectar.
    """
    live = live_connections().get(id)
    if live is not None and live.revive():
        return BridgeError(
            ErrorKind.RECONNECTED,
            DbAccessError(ErrorKind.RECONNECTED).message,
            {"id": id, "detail": detail},
        )
    live_connections().drop(id, detail)
    sampler_manager().stop(id)
    listener_manager().stop_connection(id)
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
        Sampler(
            id,
            lambda: open_session(params),
            SampleStore(get_database()),
            _sampling_settings,
            # O acompanhamento de consultas pega carona na rodada, só se houver um ativo
            tracker=TrackingCollector(id, TrackingStore(get_database())),
        )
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
    # As execuções do acompanhamento seguem o histórico; os acompanhamentos ficam
    deleted += TrackingStore(get_database()).clear_executions(connection_id)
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
    now = dt.datetime.now(dt.UTC)
    done = store.maintain(now, settings["retention_days"], settings["max_rows"])
    tracking = TrackingStore(get_database())
    tracking.purge(now, settings["retention_days"])
    tracking.enforce_limit(settings["max_rows"])
    if not done["vacuumed"]:
        store.db.vacuum()
    return {**done, "vacuumed": True, "stats": _history_stats()}


@registry.command("sampling.status")
def sampling_status(id: int) -> SamplerStatus:
    return _sampling_status(id)


HISTORY_HOURS = (1, 6, 24, 168)


def _history_key(user: str, application: str | None, client: str | None) -> ClientKey:
    """Chave do histórico; programa e origem em None valem todos."""
    return ClientKey(user, application, None if client is None else client_host(client))


class HistoryClients(TypedDict):
    connection_id: int
    clients: list[SeenClient]


@registry.command("clients.history_clients")
def clients_history_clients(id: int) -> HistoryClients:
    """Quem aparece no histórico gravado da conexão, com ou sem sessão aberta agora."""
    with _connection_errors():
        connection_store().get(id)
    return {"connection_id": id, "clients": SampleStore(get_database()).clients_seen(id)}


@registry.command("clients.history")
def clients_history(
    id: int, user: str, application: str | None = None, client: str | None = None, hours: int = 1
) -> ClientHistory:
    """Linha do tempo de um cliente (usuário + programa + origem) nas últimas `hours` horas.

    Sem `application` e `client`, vale o usuário inteiro: todos os programas e origens.
    """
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
        _history_key(user, application, client),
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
    application: str | None = None,
    client: str | None = None,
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
        id, _history_key(user, application, client), since=since, until=until, pid=pid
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
    "audit",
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
    # Uptime, idade dos contadores e recursos ligados; None se não deu para ler
    context: CounterContext | None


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


def _counter_context(ctx: _DiagnosticContext) -> CounterContext | None:
    """Contexto dos contadores; falha de leitura não derruba o diagnóstico."""
    try:
        return read_context(
            ctx["session"],
            min_age_days=ctx["limits"].get(COUNTERS_MIN_AGE_DAYS, 7),
        )
    except Exception:  # contexto é auxiliar: nunca derruba o diagnóstico
        _logger.warning("Não foi possível ler o contexto dos contadores", exc_info=True)
        return None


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
        counters = _counter_context(ctx)
    return {
        "connection": connection_store().get(id),
        "version": ctx["version"].to_dict(),
        "rules": ctx["selection"],
        "area": area,
        "language": ctx["language"],
        "context": counters,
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
def schema_read(
    id: int, password: str | None = None, tables: list[str] | None = None
) -> SchemaResult:
    """Tabelas, colunas, chaves, relações (com cardinalidade), índices e DDL do banco.

    `tables`: só as tabelas marcadas, chave `schema.tabela`; sem ela lê todas.
    """
    if tables is not None and (
        not isinstance(tables, list) or not all(isinstance(n, str) for n in tables)
    ):
        raise BridgeError(ErrorCode.INVALID_PARAMS, "tables precisa ser uma lista de nomes.")
    with _diagnostic_session(id, password) as ctx:
        try:
            schema = read_schema(ctx["session"], set(tables) if tables else None)
        except DbAccessError as exc:
            raise BridgeError(exc.kind, exc.message, {"detail": exc.detail}) from None
    return {
        "connection": connection_store().get(id),
        "version": ctx["version"].to_dict(),
        "read_at": dt.datetime.now(dt.UTC).isoformat(timespec="seconds"),
        "schema": schema,
    }


class SchemaNamesResult(TypedDict):
    connection: ConnectionRecord
    read_at: str
    names: SchemaNames


@registry.command("schema.names")
def schema_names(id: int, password: str | None = None) -> SchemaNamesResult:
    """Só os nomes das tabelas por schema: a consulta leve da árvore de seleção."""
    with _diagnostic_session(id, password) as ctx:
        try:
            names = read_schema_names(ctx["session"])
        except DbAccessError as exc:
            raise BridgeError(exc.kind, exc.message, {"detail": exc.detail}) from None
    return {
        "connection": connection_store().get(id),
        "read_at": dt.datetime.now(dt.UTC).isoformat(timespec="seconds"),
        "names": names,
    }


class SchemaNeighborsResult(TypedDict):
    connection: ConnectionRecord
    read_at: str
    edges: list[Edge]


@registry.command("schema.neighbors")
def schema_neighbors(
    id: int, tables: list[str], password: str | None = None
) -> SchemaNeighborsResult:
    """Chaves estrangeiras que ligam as tabelas a outras: um salto da linhagem, leve."""
    if not isinstance(tables, list) or not all(isinstance(n, str) for n in tables):
        raise BridgeError(ErrorCode.INVALID_PARAMS, "tables precisa ser uma lista de nomes.")
    with _diagnostic_session(id, password) as ctx:
        try:
            edges = read_neighbors(ctx["session"], set(tables))
        except DbAccessError as exc:
            raise BridgeError(exc.kind, exc.message, {"detail": exc.detail}) from None
    return {
        "connection": connection_store().get(id),
        "read_at": dt.datetime.now(dt.UTC).isoformat(timespec="seconds"),
        "edges": edges,
    }


class ErSelectionResult(TypedDict):
    id: int
    tables: list[str]


@registry.command("er.get_selection")
def er_get_selection(id: int) -> ErSelectionResult:
    """Tabelas marcadas na árvore desta conexão. Chave: "schema.tabela"."""
    return {"id": id, "tables": TableSelection(settings_store).get(id)}


@registry.command("er.save_selection")
def er_save_selection(id: int, tables: list[str]) -> ErSelectionResult:
    if not isinstance(tables, list):
        raise BridgeError(ErrorCode.INVALID_PARAMS, "tables precisa ser uma lista.")
    try:
        saved = TableSelection(settings_store).save(id, tables)
    except ValueError as exc:
        raise BridgeError(ErrorCode.INVALID_PARAMS, str(exc)) from None
    return {"id": id, "tables": saved}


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
    # Limites de tempo do servidor por estado, referência do filtro de Duração; None se
    # não deu para ler
    session_limits: SessionLimits | None
    # Margem em % para mais e para menos em torno do limite (Configurações)
    duration_margin_pct: float
    findings: list[Finding]
    errors: list[RuleError]
    rules_run: int
    duration_ms: int
    cancelled: bool


#: limites de tempo do servidor lidos por conexão: (quando leu, limites). A aba Sessões
#: atualiza a cada poucos segundos; os limites mudam raramente e custam uma sessão a mais no PG
_SESSION_LIMITS_CACHE: dict[tuple[int, str, int], tuple[float, SessionLimits | None]] = {}
SESSION_LIMITS_TTL_S = 60.0


def _cached_session_limits(id: int, password: str | None, session: Session) -> SessionLimits | None:
    record = connection_store().get(id)
    key = (id, record["host"], record["port"])
    cached = _SESSION_LIMITS_CACHE.get(key)
    if cached is not None and time.monotonic() - cached[0] < SESSION_LIMITS_TTL_S:
        return cached[1]
    engine = session.server_version.engine
    found: SessionLimits | None
    try:
        with _server_view(id, password, engine) as server_view:
            found = read_session_limits(session, server_view)
    except (DbAccessError, LookupError, TypeError, ValueError):
        # sem a referência o filtro de Duração só oferece as faixas fixas
        found = None
    _SESSION_LIMITS_CACHE[key] = (time.monotonic(), found)
    return found


#: limite do app que serve de referência quando o servidor não limita a sessão no estado
#: (sessão parada não tem um: sem wait_timeout/idle_session_timeout ela continua de fora)
SESSION_APP_REFERENCES: dict[str, str] = {
    "active": "long_query_seconds",
    "idle_in_transaction": "idle_in_tx_seconds",
}


def with_app_references(
    limits: SessionLimits | None, values: dict[str, float], language: str
) -> SessionLimits | None:
    """Completa os estados sem limite no servidor com o limite do app equivalente.

    O limite do servidor, quando existe, continua valendo; o do app só entra no lugar do "sem
    limite", com o nome que ele tem em Configurações para a tela dizer de onde veio.
    """
    if limits is None:
        return None
    params = {p["id"]: p for p in all_limit_params()}
    out: SessionLimits = {
        "active": limits["active"],
        "idle": limits["idle"],
        "idle_in_transaction": limits["idle_in_transaction"],
    }
    for state, param_id in SESSION_APP_REFERENCES.items():
        key = cast(Literal["active", "idle_in_transaction"], state)
        limit = out[key]
        if limit is not None and limit["seconds"] is not None:
            continue
        param = params.get(param_id)
        seconds = values.get(param_id, float(param["default"]) if param else 0.0)
        if param is None or seconds <= 0:
            continue
        label = param["label"]["en" if language == "en" else "pt"]
        out[key] = {
            "name": limit["name"] if limit is not None else "",
            "seconds": None,
            "app_reference": {"param": param_id, "label": label, "seconds": float(seconds)},
        }
    return out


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
        session_limits = with_app_references(
            _cached_session_limits(id, password, ctx["session"]), ctx["limits"], ctx["language"]
        )
        margin = float(ctx["limits"].get(SESSION_DURATION_MARGIN_PCT, 20))
    return {
        "connection": connection_store().get(id),
        "version": ctx["version"].to_dict(),
        "rules": ctx["selection"],
        "language": ctx["language"],
        "read_at": dt.datetime.now(dt.UTC).isoformat(timespec="seconds"),
        "clients": clients,
        "sampling": _sampling_status(id),
        "session_limits": session_limits,
        "duration_margin_pct": margin,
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


# --- Permissões por recurso -------------------------------------------------------------


@registry.command("privileges.catalog")
def privileges_catalog(engine: str) -> Catalog:
    """Categorias de permissão e recursos do motor, sem precisar de conexão."""
    if engine not in ("postgresql", "mysql", "mariadb"):
        raise BridgeError("invalid_params", f"Motor desconhecido: {engine}")
    return catalog_for(engine)


class PrivilegesResult(TypedDict):
    connection: ConnectionRecord
    version: ServerVersionDict
    report: PrivilegeReport


@registry.command("privileges.check")
def privileges_check(id: int, password: str | None = None) -> PrivilegesResult:
    """O que o usuário da conexão pode fazer: verificações, recursos e nível (só leitura)."""
    with _diagnostic_session(id, password) as ctx:
        try:
            report = check_privileges(ctx["session"], ctx["version"].engine, ctx["version"])
        except DbAccessError as exc:
            raise BridgeError(exc.kind, exc.message, {"detail": exc.detail}) from None
    return {
        "connection": connection_store().get(id),
        "version": ctx["version"].to_dict(),
        "report": report,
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


@registry.command("access.roles")
def access_roles(id: int, password: str | None = None) -> AccessRolesResult:
    """Usuários e grupos da conexão: login, inativo, validade da senha e quem está em cada grupo."""
    with _diagnostic_session(id, password) as ctx:
        try:
            return read_access_roles(ctx["session"])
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


@registry.command("access.grants")
def access_grants(  # noqa: PLR0913, PLR0917
    id: int,
    name: str,
    host: str = "",
    database: str | None = None,
    schema: str | None = None,
    table: str | None = None,
    include_system: bool = False,
    limit: int | None = None,
    offset: int = 0,
    password: str | None = None,
) -> GrantsResult:
    """Permissões de um usuário ou grupo por objeto e a origem (leitura)."""
    with _diagnostic_session(id, password) as ctx:
        try:
            return read_grants(
                ctx["session"],
                name,
                host,
                database=database,
                schema=schema,
                table=table,
                include_system=include_system,
                limit=limit,
                offset=offset,
            )
        except AccessGrantsError as exc:
            raise BridgeError(exc.code, exc.message, exc.details) from None
        except DbAccessError as exc:
            raise BridgeError(exc.kind, exc.message, {"detail": exc.detail}) from None


@registry.command("access.reconcile_plan")
def access_reconcile_plan(
    id: int,
    group: str,
    model: str,
    schema: str | None = None,
    password: str | None = None,
) -> ReconcilePlan:
    """O que falta ao grupo nos objetos existentes e nas permissões padrão, e as intervenções
    de permissão que corrigem (leitura; no MySQL `applicable=false`)."""
    with _diagnostic_session(id, password) as ctx:
        try:
            return read_reconcile_plan(ctx["session"], group, schema, model)
        except AccessGrantsError as exc:
            raise BridgeError(exc.code, exc.message, exc.details) from None
        except DbAccessError as exc:
            raise BridgeError(exc.kind, exc.message, {"detail": exc.detail}) from None


@registry.command("access.clone_plan")
def access_clone_plan(  # noqa: PLR0913, PLR0917
    id: int,
    source: str,
    target: str,
    source_host: str = "",
    target_host: str = "",
    password: str | None = None,
) -> ClonePlan:
    """O que muda para o destino ficar com as permissões diretas da origem, as intervenções que
    fazem isso em ordem e os avisos do que não se clona (leitura)."""
    with _diagnostic_session(id, password) as ctx:
        try:
            return read_clone_plan(ctx["session"], source, source_host, target, target_host)
        except AccessGrantsError as exc:
            raise BridgeError(exc.code, exc.message, exc.details) from None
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
    schema: str | None = None,
) -> HeavyQueriesResult:
    """As top N consultas mais pesadas (acumulado desde o reset das estatísticas), com filtro de
    tabela e de banco/schema inteiro."""
    if sort not in SORTS:
        raise BridgeError("invalid_params", f"ordenação desconhecida: {sort}")
    texts = FullTextStore(get_database(), id)
    with _diagnostic_session(id, password) as ctx:
        try:
            result = read_heavy_queries(
                ctx["session"],
                sort=sort,
                limit=limit,
                table=table,
                include_system=include_system,
                schema=schema,
                saved=texts.load() if ctx["session"].server_version.engine == "mysql" else None,
            )
        except DbAccessError as exc:
            raise BridgeError(exc.kind, exc.message, {"detail": exc.detail}) from None
    # o texto inteiro pego agora fica guardado para quando o servidor só tiver o começo
    texts.save(result["queries"])
    return result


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
    schema: str | None = None,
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
    return compare(
        engine,
        before,
        after,
        to_now=to_id is None,
        sort=sort,
        limit=limit,
        table=table,
        schema=schema,
    )


# --- Acompanhar consulta -------------------------------------------------------


class TrackingSummary(TypedDict):
    id: int
    name: str
    mode: str
    snippet: str
    active: bool
    created_at: str
    versions: int
    executions: int
    pending_suggestions: int
    last_execution_at: str | None
    #: texto normalizado da versão atual
    current_sql: str


class TrackingListResult(TypedDict):
    trackings: list[TrackingSummary]
    #: a amostragem da conexão está rodando (a coleta pega carona nela)
    collecting: bool
    interval_seconds: int
    collector: CollectorStatus | None


@contextmanager
def _tracking_errors() -> Iterator[None]:
    try:
        yield
    except TrackingError as exc:
        raise BridgeError(exc.code, str(exc)) from None


def _tracking_store() -> TrackingStore:
    return TrackingStore(get_database())


def _tracking_of(id: int, tracking_id: int) -> Tracking:
    found = _tracking_store().get(tracking_id)
    if found is None or found["connection_id"] != id:
        raise BridgeError(
            "tracking_not_found", "Esse acompanhamento não existe mais.", {"id": tracking_id}
        )
    return found


def _tracking_list(id: int) -> TrackingListResult:
    store = _tracking_store()
    items: list[TrackingSummary] = []
    for t in store.for_connection(id):
        versions = store.versions(t["id"])
        current = next((v for v in reversed(versions) if v["role"] == "current"), None)
        last, _ = store.executions(t["id"], limit=1)
        items.append(
            {
                "id": t["id"],
                "name": t["name"],
                "mode": t["mode"],
                "snippet": t["snippet"],
                "active": t["active"],
                "created_at": t["created_at"],
                "versions": len(versions),
                "executions": sum(store.counts(t["id"]).values()),
                "pending_suggestions": len(store.suggestions(t["id"])),
                "last_execution_at": last[0]["ended_at"] if last else None,
                "current_sql": current["sql"] if current else "",
            }
        )
    sampler = sampler_manager().get(id)
    tracker = sampler.tracker if sampler else None
    return {
        "trackings": items,
        "collecting": bool(sampler and sampler.running),
        "interval_seconds": _sampling_settings()["interval_seconds"],
        "collector": tracker.status() if isinstance(tracker, TrackingCollector) else None,
    }


def _tracking_detail(id: int, tracking_id: int, hours: int = 168) -> TrackingDetail:
    if hours not in TRACKING_HOURS:
        raise BridgeError(ErrorCode.INVALID_PARAMS, f"hours precisa ser um de {TRACKING_HOURS}.")
    found = _tracking_of(id, tracking_id)
    with _connection_errors():
        engine = connection_store().get(id)["engine"]
    return build_detail(_tracking_store(), found, hours=hours, engine=engine)


def _version_input(data: object, field: str = "query") -> VersionInput:
    if not isinstance(data, dict) or not str(data.get("sql") or "").strip():
        raise BridgeError(
            ErrorCode.INVALID_PARAMS, f"{field} precisa ter o texto da consulta (sql)."
        )
    return cast(VersionInput, data)


def _import_history(id: int, tracking_id: int) -> None:
    """Traz para o acompanhamento as execuções que o histórico de sessões ainda guarda de cada
    versão (linha de base)."""
    store = _tracking_store()
    gap = max(90, 3 * _sampling_settings()["interval_seconds"])
    for version in store.versions(tracking_id):
        found = executions_from_samples(get_database(), id, version, gap_seconds=gap)
        if found:
            store.record_executions(id, tracking_id, found)
            store.touch_version(version["id"], found[-1]["ended_at"])


@registry.command("tracking.list")
def tracking_list(id: int) -> TrackingListResult:
    """Os acompanhamentos da conexão, com versões, execuções e se a coleta está rodando."""
    with _connection_errors():
        connection_store().get(id)
    return _tracking_list(id)


@registry.command("tracking.sources")
def tracking_sources(id: int, password: str | None = None) -> SourceStatus:
    """O que o servidor oferece para acompanhar consultas e o que falta ligar."""
    with _diagnostic_session(id, password) as ctx:
        try:
            return tracking_probe_sources(ctx["session"])
        except DbAccessError as exc:
            raise BridgeError(exc.kind, exc.message, {"detail": exc.detail}) from None


class PreviousCandidatesResult(TypedDict):
    candidates: list[PreviousCandidate]


def _previous_candidates(  # noqa: PLR0913, PLR0917
    session: Session,
    id: int,
    sql: str,
    tables: list[Any],
    digest: str | None,
    heavy: list[Any] | None = None,
) -> list[PreviousCandidate]:
    wanted = write_target(sql)
    names = [wanted[1]] if wanted else [t["name"] for t in tables if t.get("name")]
    if not names:
        return []
    current = heavy
    if current is None:
        try:
            read = read_heavy_queries(session, limit=MAX_LIMIT, table=names[0])
        except (DbAccessError, NotReadOnlyError):
            read = None
        current = read["queries"] if read and read["available"] else []
    snaps = SnapshotStore(get_database(), id)
    loaded = []
    for info in snaps.list():
        point = snaps.load(info["id"])
        if point is not None:
            loaded.append((info["id"], info["taken_at"], list(point[1].values())))
    return suggest_previous(sql, tables, digest, current, loaded)


@registry.command("tracking.previous_candidates")
def tracking_previous_candidates(
    id: int,
    sql: str,
    tables: list[dict[str, str]] | None = None,
    digest: str | None = None,
    password: str | None = None,
) -> PreviousCandidatesResult:
    """Sugestões de versão anterior para uma consulta: as outras da leitura de agora e dos
    snapshots que gravam ou leem as mesmas tabelas, primeiro as que gravam na mesma tabela."""
    refs = tables or [{"schema": s, "name": n} for s, n in extract_tables(sql)]
    with _diagnostic_session(id, password) as ctx:
        return {"candidates": _previous_candidates(ctx["session"], id, sql, refs, digest)}


@registry.command("tracking.create")
def tracking_create(  # noqa: PLR0913, PLR0917
    id: int,
    name: str,
    query: dict[str, Any],
    previous: dict[str, Any] | None = None,
    mode: str = "digest",
    snippet: str | None = None,
    join_tracking_id: int | None = None,
) -> TrackingDetail:
    """Cria o acompanhamento com `query` (da aba Consultas) como versão atual e `previous`, se
    vier, como versão anterior. Com `join_tracking_id`, a consulta entra como versão nova desse
    acompanhamento. As execuções que o histórico de sessões ainda guarda entram como linha de
    base."""
    with _connection_errors():
        connection_store().get(id)
    current = _version_input(query)
    older = _version_input(previous, "previous") if previous else None
    with _tracking_errors():
        store = _tracking_store()
        if join_tracking_id is not None:
            _tracking_of(id, join_tracking_id)
            store.add_version(join_tracking_id, current)
            tracking_id = join_tracking_id
        else:
            tracking_id = store.create(
                id, name, current, previous=older, mode=mode, snippet=snippet or ""
            )
    _import_history(id, tracking_id)
    return _tracking_detail(id, tracking_id)


class SessionInfo(TypedDict):
    digest: str | None
    #: statement_digest | query_id | text | None
    digest_source: str | None
    sql: str
    tables: list[dict[str, str]]
    #: a mesma consulta na aba Consultas, quando está lá
    query: dict[str, Any] | None
    #: acompanhamento ao qual a consulta parece uma versão nova
    join: JoinSuggestion | None
    candidates: list[PreviousCandidate]
    source: SourceStatus


def _session_info(ctx_session: Session, id: int, pid: int, query: str) -> SessionInfo:
    if not query.strip():
        raise BridgeError(ErrorCode.INVALID_PARAMS, "A sessão não tem consulta em execução.")
    try:
        read = read_heavy_queries(ctx_session, limit=MAX_LIMIT)
    except (DbAccessError, NotReadOnlyError):
        read = None
    heavy = read["queries"] if read and read["available"] else []
    found = session_digest(ctx_session, pid, query, heavy)
    match = found["match"]
    digest = found["digest"]
    join = suggest_join(_tracking_store(), id, found["sql"], found["tables"], digest)
    return {
        "digest": digest,
        "digest_source": found["source"],
        "sql": found["sql"],
        "tables": [{"schema": t["schema"], "name": t["name"]} for t in found["tables"]],
        "query": cast("dict[str, Any]", match) if match is not None else None,
        "join": join,
        "candidates": _previous_candidates(
            ctx_session, id, found["sql"], found["tables"], digest, heavy
        ),
        "source": tracking_probe_sources(ctx_session),
    }


@registry.command("tracking.session_info")
def tracking_session_info(
    id: int, pid: int, query: str, password: str | None = None
) -> SessionInfo:
    """O digest da consulta que a sessão `pid` roda (MySQL `STATEMENT_DIGEST` no 8.0+; PostgreSQL
    `query_id` no 14+; senão pelo texto normalizado), se ela parece versão nova de um
    acompanhamento existente e as sugestões de versão anterior."""
    with _diagnostic_session(id, password) as ctx:
        try:
            return _session_info(ctx["session"], id, pid, query)
        except DbAccessError as exc:
            raise BridgeError(exc.kind, exc.message, {"detail": exc.detail}) from None


@registry.command("tracking.create_from_session")
def tracking_create_from_session(  # noqa: PLR0913, PLR0917
    id: int,
    pid: int,
    query: str,
    name: str,
    mode: str = "digest",
    snippet: str | None = None,
    previous: dict[str, Any] | None = None,
    join_tracking_id: int | None = None,
    password: str | None = None,
) -> TrackingDetail:
    """Cria o acompanhamento a partir de uma sessão da aba Sessões (ou junta como versão nova)."""
    with _diagnostic_session(id, password) as ctx:
        try:
            info = _session_info(ctx["session"], id, pid, query)
        except DbAccessError as exc:
            raise BridgeError(exc.kind, exc.message, {"detail": exc.detail}) from None
    current: dict[str, Any] = dict(info["query"] or {})
    if not current:
        current = {
            "key": "",
            "digest": info["digest"],
            "schema": "",
            "sql": info["sql"],
            "tables": info["tables"],
        }
    return tracking_create(id, name, current, previous, mode, snippet or "", join_tracking_id)


@registry.command("tracking.add_version")
def tracking_add_version(id: int, tracking_id: int, query: dict[str, Any]) -> TrackingDetail:
    """Acrescenta uma versão nova (ela vira a atual e a atual vira a anterior)."""
    _tracking_of(id, tracking_id)
    with _tracking_errors():
        _tracking_store().add_version(tracking_id, _version_input(query))
    _import_history(id, tracking_id)
    return _tracking_detail(id, tracking_id)


@registry.command("tracking.remove_version")
def tracking_remove_version(id: int, tracking_id: int, version_id: int) -> TrackingDetail:
    _tracking_of(id, tracking_id)
    with _tracking_errors():
        _tracking_store().remove_version(tracking_id, version_id)
    return _tracking_detail(id, tracking_id)


def _suggestion_of(id: int, tracking_id: int, suggestion_id: int) -> VersionInput:
    _tracking_of(id, tracking_id)
    found = _tracking_store().suggestion(suggestion_id)
    if found is None or found["tracking_id"] != tracking_id:
        raise BridgeError(
            "suggestion_not_found", "Essa sugestão não existe mais.", {"id": suggestion_id}
        )
    return {
        "key": found["key"],
        "digest": found["digest"],
        "schema": found["schema"],
        "sql": found["sql"],
        "tables": found["tables"],
        "calls": found["calls"],
        "mean_ms": found["mean_ms"],
        "max_ms": found["max_ms"],
        "rows_read": found["rows_read"],
        "first_seen": found["seen_at"],
    }


@registry.command("tracking.accept_suggestion")
def tracking_accept_suggestion(id: int, tracking_id: int, suggestion_id: int) -> TrackingDetail:
    """Aceita a sugestão: o formato novo vira a versão atual do acompanhamento."""
    version = _suggestion_of(id, tracking_id, suggestion_id)
    store = _tracking_store()
    with _tracking_errors():
        store.add_version(tracking_id, version)
    store.set_suggestion_status(suggestion_id, "accepted")
    _import_history(id, tracking_id)
    return _tracking_detail(id, tracking_id)


@registry.command("tracking.ignore_suggestion")
def tracking_ignore_suggestion(id: int, tracking_id: int, suggestion_id: int) -> TrackingDetail:
    _suggestion_of(id, tracking_id, suggestion_id)
    _tracking_store().set_suggestion_status(suggestion_id, "ignored")
    return _tracking_detail(id, tracking_id)


@registry.command("tracking.rename")
def tracking_rename(id: int, tracking_id: int, name: str) -> TrackingListResult:
    _tracking_of(id, tracking_id)
    with _tracking_errors():
        _tracking_store().rename(tracking_id, name)
    return _tracking_list(id)


@registry.command("tracking.pause")
def tracking_pause(id: int, tracking_id: int) -> TrackingListResult:
    """Para de gravar as execuções (o que já foi gravado fica)."""
    _tracking_of(id, tracking_id)
    _tracking_store().set_active(tracking_id, False)
    return _tracking_list(id)


@registry.command("tracking.resume")
def tracking_resume(id: int, tracking_id: int) -> TrackingListResult:
    _tracking_of(id, tracking_id)
    _tracking_store().set_active(tracking_id, True)
    return _tracking_list(id)


@registry.command("tracking.delete")
def tracking_delete(id: int, tracking_id: int) -> TrackingListResult:
    """Apaga o acompanhamento, as versões e as execuções dele."""
    _tracking_of(id, tracking_id)
    _tracking_store().delete(tracking_id)
    return _tracking_list(id)


@registry.command("tracking.detail")
def tracking_detail(id: int, tracking_id: int, hours: int = 168) -> TrackingDetail:
    """Versões com média, maior, linhas lidas e travadas, a comparação da atual com a anterior e
    as execuções do período (24 h, 7 dias ou 30 dias)."""
    return _tracking_detail(id, tracking_id, hours)


class TrackingExported(TypedDict):
    path: str | None
    cancelled: bool
    rows: int


@registry.command("tracking.export")
def tracking_export(id: int, tracking_id: int, hours: int = 720) -> TrackingExported:
    """Grava as execuções do período em CSV, no caminho que o usuário escolhe."""
    detail = _tracking_detail(id, tracking_id, hours)
    text = executions_csv(detail["executions"], list(detail["versions"]))
    stem = re.sub(r"[^\w.-]+", "_", detail["tracking"]["name"]).strip("_") or "acompanhamento"
    path = save_report_bytes(text.encode("utf-8-sig"), f"{stem}-execucoes.csv")
    return {"path": path, "cancelled": path is None, "rows": len(detail["executions"])}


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


@registry.command("report.save_table")
def report_save_table(  # noqa: PLR0913, PLR0917 - parâmetros nomeados da ponte
    filename: str,
    format: str,
    headers: list[str],
    rows: list[list[Any]],
    origin: list[list[str]] | None = None,
    sheet: str | None = None,
) -> ReportSaved:
    """Grava a tabela mostrada em CSV ou xlsx, no caminho que o usuário escolhe.

    `origin`: linhas (rótulo, valor) no topo do arquivo dizendo de onde a tabela saiu
    (módulo, tabela, conexão, data); `sheet` dá nome à aba do xlsx.
    """
    if format not in ("csv", "xlsx"):
        raise BridgeError(ErrorCode.INVALID_PARAMS, "format precisa ser csv ou xlsx.")
    if not isinstance(headers, list) or not isinstance(rows, list):
        raise BridgeError(ErrorCode.INVALID_PARAMS, "headers e rows precisam ser listas.")
    if origin is not None and (
        not isinstance(origin, list) or not all(isinstance(line, list) for line in origin)
    ):
        raise BridgeError(ErrorCode.INVALID_PARAMS, "origin precisa ser uma lista de linhas.")
    stem = filename.rsplit(".", 1)[0] if filename.lower().endswith((".csv", ".xlsx")) else filename
    data = report_tabular.build(format, headers, rows, origin, sheet)
    path = save_report_bytes(data, f"{stem}.{format}")
    return {"path": path, "cancelled": path is None}


# --- Auditoria: prontidão ---------------------------------------------------------------


class AuditReadinessResult(TypedDict):
    connection: ConnectionRecord
    version: ServerVersionDict
    rules: RulesSelection
    language: str
    read_at: str
    questions: list[QuestionState]
    critical_tables: list[str]
    rules_run: int
    errors: list[RuleError]
    duration_ms: int


@registry.command("audit.readiness")
def audit_readiness(id: int, password: str | None = None) -> AuditReadinessResult:
    """Situação das cinco perguntas de auditoria (quem, quando, de onde, o quê, resultado)."""
    with _diagnostic_session(id, password) as ctx:
        rules = [r for r in ctx["rules"] if r["area"] == "audit"]
        result = run_rules(ctx["session"], rules, language=ctx["language"], limits=ctx["limits"])
        version = ctx["version"].to_dict()
        selection = ctx["selection"]
        language = ctx["language"]
    critical = CriticalTables(settings_store).get(id)
    state = evaluate(rules, result["findings"], result["errors"], critical, language)
    return {
        "connection": connection_store().get(id),
        "version": version,
        "rules": selection,
        "language": language,
        "read_at": dt.datetime.now(dt.UTC).isoformat(timespec="seconds"),
        "errors": result["errors"],
        "duration_ms": result["duration_ms"],
        **state,
    }


@registry.command("audit.set_critical")
def audit_set_critical(id: int, tables: list[str]) -> ErSelectionResult:
    """Grava as tabelas críticas da conexão (chave "schema.tabela")."""
    if not isinstance(tables, list):
        raise BridgeError(ErrorCode.INVALID_PARAMS, "tables precisa ser uma lista.")
    try:
        saved = CriticalTables(settings_store).save(id, tables)
    except ValueError as exc:
        raise BridgeError(ErrorCode.INVALID_PARAMS, str(exc)) from None
    return {"id": id, "tables": saved}


@registry.command("audit.report")
def audit_report(id: int, result: dict[str, Any]) -> ReportResult:
    """Relatório da prontidão (Markdown e HTML) a partir do resultado que a tela já leu."""
    if not isinstance(result, dict) or not isinstance(result.get("questions"), list):
        raise BridgeError(
            ErrorCode.INVALID_PARAMS, "result precisa ser a resposta de audit.readiness."
        )
    record = connection_store().get(id)
    built = build_readiness_report(
        result,
        {"name": record["name"]},
        _report_language(),
        dt.datetime.now(dt.UTC).isoformat(timespec="seconds"),
    )
    return {**built, "partial": bool(result.get("errors")), "cancelled": False}


# --- Escuta de tabelas ---------------------------------------------------------


class ListenSetsResult(TypedDict):
    sets: list[ListenSet]
    statuses: list[ListenerStatus]
    interval_seconds: int
    retention_days: int


def _listen_sets(id: int) -> ListenSetsResult:
    settings = _sampling_settings()
    sets = ListenStore(get_database()).sets(id)
    statuses = [
        listener.status() for s in sets if (listener := listener_manager().get(s["id"])) is not None
    ]
    return {
        "sets": sets,
        "statuses": statuses,
        "interval_seconds": settings["interval_seconds"],
        "retention_days": settings["retention_days"],
    }


@registry.command("listen.sets")
def listen_sets(id: int) -> ListenSetsResult:
    """Conjuntos de tabelas da conexão e quais estão ouvindo agora."""
    with _connection_errors():
        connection_store().get(id)
    return _listen_sets(id)


@registry.command("listen.save_set")
def listen_save_set(
    id: int, name: str, tables: list[str], set_id: int | None = None
) -> ListenSetsResult:
    """Cria o conjunto (ou troca nome e tabelas de `set_id`). Chave das tabelas: "schema.tabela"."""
    if not isinstance(tables, list):
        raise BridgeError(ErrorCode.INVALID_PARAMS, "tables precisa ser uma lista.")
    with _connection_errors():
        connection_store().get(id)
    try:
        saved = ListenStore(get_database()).save_set(id, name, tables, set_id=set_id)
    except ListenSetError as exc:
        raise BridgeError(ErrorCode.INVALID_PARAMS, str(exc)) from None
    if set_id is not None:
        # tabelas novas: a escuta em andamento recomeça com o conjunto novo
        running = listener_manager().get(saved["id"])
        if running is not None:
            listener_manager().stop(saved["id"])
            _start_listening(id, saved)
    return _listen_sets(id)


@registry.command("listen.delete_set")
def listen_delete_set(id: int, set_id: int) -> ListenSetsResult:
    """Apaga o conjunto e tudo o que a escuta gravou dele."""
    listener_manager().stop(set_id)
    store = ListenStore(get_database())
    found = store.get_set(set_id)
    if found is not None and found["connection_id"] == id:
        store.delete_set(set_id)
    return _listen_sets(id)


def _start_listening(id: int, found: ListenSet) -> None:
    live = live_connections().get(id)
    if live is None:
        raise BridgeError(
            "connection_not_live",
            "Conecte o banco para ligar a escuta: ela lê com a conexão ligada.",
            {"id": id},
        )
    password = live.password
    opener = live.opener
    listener_manager().start(
        Listener(
            found,
            lambda: opener(password, True, None),
            ListenStore(get_database()),
            _sampling_settings,
        )
    )


@registry.command("listen.start")
def listen_start(id: int, set_id: int) -> ListenSetsResult:
    found = ListenStore(get_database()).get_set(set_id)
    if found is None or found["connection_id"] != id:
        raise BridgeError("listen_set_not_found", "Esse conjunto não existe mais.", {"id": set_id})
    _start_listening(id, found)
    return _listen_sets(id)


@registry.command("listen.stop")
def listen_stop(id: int, set_id: int) -> ListenSetsResult:
    listener_manager().stop(set_id)
    return _listen_sets(id)


@registry.command("listen.sources")
def listen_sources(id: int, password: str | None = None) -> Sources:
    """O que o servidor deixa ler para a escuta: locks, consultas e I/O por tabela."""
    with _diagnostic_session(id, password) as ctx:
        try:
            return probe_sources(ctx["session"])
        except DbAccessError as exc:
            raise BridgeError(exc.kind, exc.message, {"detail": exc.detail}) from None


class ListenEventsResult(TypedDict):
    set: ListenSet
    since: str
    until: str
    events: list[StoredEvent]
    truncated: bool


LISTEN_HOURS = (1, 6, 24, 168)


@registry.command("listen.events")
def listen_events(  # noqa: PLR0913, PLR0917
    id: int,
    set_id: int,
    hours: int = 1,
    table: str | None = None,
    kind: str | None = None,
    since: str | None = None,
    until: str | None = None,
) -> ListenEventsResult:
    """Eventos gravados do conjunto nas últimas `hours` horas, ou entre `since` e `until`."""
    found = _listen_set(id, set_id)
    start, end = _listen_period(hours, since, until)
    store = ListenStore(get_database())
    events, truncated = store.events(set_id, since=start, until=end, table=table, kind=kind)
    return {
        "set": found,
        "since": start.isoformat(timespec="seconds"),
        "until": end.isoformat(timespec="seconds"),
        "events": events,
        "truncated": truncated,
    }


class AuditRolloutResult(TypedDict):
    connection: ConnectionRecord
    engine: str
    items: list[audit_rollout.RolloutItem]
    tables: list[str]
    #: o modo seguro barra os itens `apply` até ser desligado (ADR-008)
    safe_mode: bool


def _mysql_columns(session: Session, keys: list[str]) -> dict[str, list[str]]:
    """Colunas de cada tabela ("schema.tabela"), na ordem, para o JSON antes/depois."""
    found: dict[str, list[str]] = {}
    for key in keys:
        schema, table = audit_rollout.split_key(key)
        rows = session.fetch_all(
            "SELECT column_name FROM information_schema.columns "
            f"WHERE table_schema = {_sql_text(schema)} AND table_name = {_sql_text(table)} "
            "ORDER BY ordinal_position"
        )
        found[key] = [str(r[0]) for r in rows]
    return found


def _sql_text(value: str) -> str:
    return "'" + value.replace("\\", "\\\\").replace("'", "''") + "'"


@registry.command("audit.rollout_plan")
def audit_rollout_plan(
    id: int, result: dict[str, Any], password: str | None = None
) -> AuditRolloutResult:
    """Plano de implantação da auditoria a partir da prontidão já lida.

    Só lê (as colunas das tabelas, no MySQL). Quem aplica é `findings.run`, depois da confirmação.
    """
    if not isinstance(result, dict) or not isinstance(result.get("questions"), list):
        raise BridgeError(
            ErrorCode.INVALID_PARAMS, "result precisa ser a resposta de audit.readiness."
        )
    with _connection_errors():
        record = connection_store().get(id)
    columns: dict[str, list[str]] | None = None
    if record["engine"] == "mysql":
        wanted = [
            str(m["object"])
            for q in result["questions"]
            for m in q.get("missing", [])
            if str(m.get("rule_id", "")).endswith(TABLES_RULE_SUFFIX) and m.get("object")
        ]
        if wanted:
            with _diagnostic_session(id, password) as ctx:
                columns = _mysql_columns(ctx["session"], list(dict.fromkeys(wanted)))
    plan = audit_rollout.build_plan(record["engine"], result, columns, _report_language())
    return {**plan, "connection": record, "safe_mode": record["safe_mode"]}


class AuditTrailResult(audit_trail.TrailResult):
    connection: ConnectionRecord
    read_at: str


@registry.command("audit.trail_search")
def audit_trail_search(
    id: int, query: dict[str, Any] | None = None, password: str | None = None
) -> AuditTrailResult:
    """Rastro de auditoria: a tabela de trilha e os logs de acesso do servidor.

    Filtros: user, start, end (America/Sao_Paulo, com milissegundos), object, action, result,
    source e limit. Só leitura; o app não guarda cópia do rastro.
    """
    if query is not None and not isinstance(query, dict):
        raise BridgeError(ErrorCode.INVALID_PARAMS, "query precisa ser um objeto.")
    with _connection_errors():
        record = connection_store().get(id)
    try:
        audit_trail.validate(query or {})
    except audit_trail.QueryError as exc:
        raise BridgeError(ErrorCode.INVALID_PARAMS, str(exc)) from None
    with _diagnostic_session(id, password) as ctx:
        found = audit_trail.search(ctx["session"], record["engine"], query or {})
    return {
        **found,
        "connection": record,
        "read_at": dt.datetime.now(dt.UTC).isoformat(timespec="seconds"),
    }


class AuditTrailExport(TypedDict):
    filename: str
    #: CSV em UTF-8 com BOM; a tela grava com report.save
    content: str


@registry.command("audit.trail_export")
def audit_trail_export(events: list[dict[str, Any]]) -> AuditTrailExport:
    """CSV dos eventos que a tela mostra (nada é lido de novo)."""
    if not isinstance(events, list) or not all(isinstance(e, dict) for e in events):
        raise BridgeError(ErrorCode.INVALID_PARAMS, "events precisa ser uma lista de eventos.")
    return {
        "filename": audit_trail.filename(dt.datetime.now(dt.UTC)),
        "content": audit_trail.to_csv(events),
    }


class ListenIoResult(TypedDict):
    set: ListenSet
    since: str
    until: str
    #: soma por tabela no período
    totals: list[IoTotal]
    #: diferenças gravadas, da mais antiga à mais nova
    rows: list[StoredIo]


def _listen_period(
    hours: int, since: str | None, until: str | None
) -> tuple[dt.datetime, dt.datetime]:
    if since is None or until is None:
        if hours not in LISTEN_HOURS:
            raise BridgeError(
                ErrorCode.INVALID_PARAMS,
                f"hours precisa ser um de {LISTEN_HOURS}",
                {"hours": LISTEN_HOURS},
            )
        end = dt.datetime.now(dt.UTC).replace(microsecond=0)
        return end - dt.timedelta(hours=hours), end
    try:
        return dt.datetime.fromisoformat(since), dt.datetime.fromisoformat(until)
    except ValueError:
        raise BridgeError(ErrorCode.INVALID_PARAMS, "since/until precisam ser ISO 8601.") from None


def _listen_set(id: int, set_id: int) -> ListenSet:
    found = ListenStore(get_database()).get_set(set_id)
    if found is None or found["connection_id"] != id:
        raise BridgeError("listen_set_not_found", "Esse conjunto não existe mais.", {"id": set_id})
    return found


@registry.command("listen.io")
def listen_io(  # noqa: PLR0913, PLR0917
    id: int,
    set_id: int,
    hours: int = 1,
    table: str | None = None,
    since: str | None = None,
    until: str | None = None,
) -> ListenIoResult:
    """Leituras e escritas por tabela do conjunto no período (diferença entre leituras)."""
    found = _listen_set(id, set_id)
    start, end = _listen_period(hours, since, until)
    store = ListenStore(get_database())
    totals = [
        x
        for x in store.io_totals(set_id, since=start, until=end)
        if not table or x["table"] == table
    ]
    return {
        "set": found,
        "since": start.isoformat(timespec="seconds"),
        "until": end.isoformat(timespec="seconds"),
        "totals": totals,
        "rows": store.io_rows(set_id, since=start, until=end, table=table),
    }


@registry.command("listen.queries")
def listen_queries(
    id: int,
    set_id: int,
    sort: str = "total_time",
    limit: int = DEFAULT_LIMIT,
    password: str | None = None,
) -> HeavyQueriesResult:
    """As top N consultas mais pesadas que tocam o conjunto (acumulado desde o reset)."""
    if sort not in SORTS:
        raise BridgeError(ErrorCode.INVALID_PARAMS, f"ordenação desconhecida: {sort}")
    found = _listen_set(id, set_id)
    with _diagnostic_session(id, password) as ctx:
        try:
            return heavy_for_tables(
                ctx["session"], found["tables"], sort=sort, limit=max(1, min(int(limit), MAX_LIMIT))
            )
        except DbAccessError as exc:
            raise BridgeError(exc.kind, exc.message, {"detail": exc.detail}) from None


def _listen_timeline(  # noqa: PLR0913, PLR0917
    id: int, set_id: int, hours: int, table: str | None, since: str | None, until: str | None
) -> tuple[ListenSet, TimelineResult]:
    found = _listen_set(id, set_id)
    start, end = _listen_period(hours, since, until)
    store = ListenStore(get_database())
    bucket = bucket_seconds_for(start, end)
    tables = [table] if table else found["tables"]
    timeline = build_timeline(
        tables,
        start,
        end,
        bucket,
        store.event_counts(set_id, since=start, until=end, bucket_seconds=bucket, table=table),
        store.io_rows(set_id, since=start, until=end, table=table),
    )
    return found, timeline


@registry.command("listen.timeline")
def listen_timeline(  # noqa: PLR0913, PLR0917
    id: int,
    set_id: int,
    hours: int = 1,
    table: str | None = None,
    since: str | None = None,
    until: str | None = None,
) -> TimelineResult:
    """Linha do tempo do período: acessos, locks, esperas, leituras e escritas por janela."""
    return _listen_timeline(id, set_id, hours, table, since, until)[1]


@registry.command("listen.report")
def listen_report(
    id: int,
    set_id: int,
    hours: int = 1,
    since: str | None = None,
    until: str | None = None,
) -> ReportResult:
    """Relatório do período (Markdown e HTML para imprimir em PDF), montado do que foi gravado."""
    found, timeline = _listen_timeline(id, set_id, hours, None, since, until)
    store = ListenStore(get_database())
    start = dt.datetime.fromisoformat(timeline["since"])
    end = dt.datetime.fromisoformat(timeline["until"])
    built = build_listen_report(
        dict(timeline),
        [dict(a) for a in store.top_actors(set_id, since=start, until=end)],
        dict(found),
        {"name": connection_store().get(id)["name"]},
        _report_language(),
        dt.datetime.now(dt.UTC).isoformat(timespec="seconds"),
        _sampling_settings()["interval_seconds"],
    )
    return {**built, "partial": False, "cancelled": False}


# --- Intervenções -----------------------------------------------------------------------


class InterventionPreview(TypedDict):
    connection: ConnectionRecord
    intervention: InterventionInfo
    sql: str
    safe_mode: bool
    # bloqueada enquanto o modo seguro estiver ligado (ADR-008) ou pelo que a verificação de grupo
    # achou (MySQL 5.7 sem grupos; PostgreSQL: papel que possui objetos)
    blocked: bool
    # Intervenções de grupo: membros, dependentes e o motivo de não poder rodar; None nas
    # outras ou quando a senha não está guardada e o app não pôde ler
    group_check: GroupCheck | None
    # Inativar usuário: sessões abertas da conta, que a inativação não derruba; a tela
    # oferece encerrá-las (intervenção de sessão). None nas outras ou se não deu para ler
    open_sessions: list[OpenSession] | None
    # remover ou inativar contas em lote: sessões, objetos e permissões de cada
    # conta, para a confirmação avisar. None nas outras ou se não deu para ler
    account_impact: list[AccountImpact] | None


class InterventionStep(TypedDict):
    sql: str
    # resposta do banco ao comando (linhas devolvidas, ou "ok")
    result: str
    duration_ms: int
    # Num lote que segue depois de um erro: a mensagem do banco; None quando deu certo
    error: NotRequired[str | None]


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


def _refuse_own_sessions(
    record: ConnectionRecord, item: Intervention, params: dict[str, Any]
) -> None:
    """O app não cancela nem encerra a própria sessão; num lote, nenhuma delas."""
    if item.session_param is None:
        return
    pids = (
        repeat_values(item, params)
        if item.repeat_param == item.session_param
        else [int(str(params[item.session_param]).strip())]
    )
    own = own_session_pids(record["host"], record["port"])
    for pid in pids:
        if pid in own:
            raise InterventionError(
                "own_session",
                "Essa sessão é do próprio app: ele não cancela nem encerra a própria sessão.",
                {"pid": pid},
            )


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
        _refuse_own_sessions(record, item, params or {})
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
    declared = get_intervention(intervention)
    check: GroupCheck | None = None
    if declared.needs_groups or declared.group_impact_param is not None:
        try:
            _, item, password = _saved_connection(connection_store(), id, None)
            check = _group_check(item, password, declared, params or {})
        except (BridgeError, DbAccessError):
            check = None
    return {
        "connection": record,
        "intervention": info,
        "sql": sql,
        "safe_mode": record["safe_mode"],
        "blocked": record["safe_mode"] or bool(check and check["blocked"]),
        "group_check": check,
        "open_sessions": _open_sessions(record, id, declared, params or {}),
        "account_impact": _account_impact(record, id, declared, params or {}),
    }


def _account_impact(
    record: ConnectionRecord, id: int, declared: Intervention, params: dict[str, Any]
) -> list[AccountImpact] | None:
    """O que existe em volta das contas que vão ser removidas ou inativadas; já recusa a da
    própria conexão."""
    if declared.account_guard is None:
        return None
    accounts = repeat_values(declared, params)
    try:
        _, item, password = _saved_connection(connection_store(), id, None)
        reader = open_session(connection_params(item, password, read_only=True))
    except (BridgeError, DbAccessError):
        return None
    try:
        with _intervention_errors():
            refuse_own_account(reader, record["engine"], accounts)
        return read_account_impact(
            reader, declared, accounts, own_session_pids(record["host"], record["port"])
        )
    except DbAccessError:
        return None
    finally:
        reader.close()


def _open_sessions(
    record: ConnectionRecord, id: int, declared: Intervention, params: dict[str, Any]
) -> list[OpenSession] | None:
    """Intervenção que inativa a conta: as sessões abertas dela agora."""
    if not declared.warns_sessions:
        return None
    account = str(params.get("role") or params.get("user") or "")
    try:
        _, item, password = _saved_connection(connection_store(), id, None)
        reader = open_session(connection_params(item, password, read_only=True))
    except (BridgeError, DbAccessError):
        return None
    try:
        return read_user_sessions(
            reader, record["engine"], account, own_session_pids(record["host"], record["port"])
        )
    finally:
        reader.close()


def _group_check(
    item: ConnectionInput, password: str, declared: Intervention, params: dict[str, Any]
) -> GroupCheck | None:
    """Intervenção de grupo: se o servidor tem grupos e o que depende do grupo a excluir.

    Lê por uma sessão só de leitura; None para as outras intervenções.
    """
    if not declared.needs_groups and declared.group_impact_param is None:
        return None
    group = params.get(declared.group_impact_param) if declared.group_impact_param else None
    reader = open_session(connection_params(item, password, read_only=True))
    try:
        return read_group_check(reader, group if isinstance(group, str) else None)
    finally:
        reader.close()


def _batch_result(steps: list[InterventionStep]) -> str:
    """Resumo de um lote: quantos comandos deram certo e o erro de cada um que falhou."""
    errors = [step for step in steps if step.get("error")]
    text = f"{len(steps) - len(errors)}/{len(steps)} ok"
    if errors:
        text += "; " + "; ".join(f"{step['sql']}: {step['error']}" for step in errors[:20])
    return text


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


def _user_state(
    record: ConnectionRecord,
    item: ConnectionInput,
    password: str,
    kind: str,
    params: dict[str, Any],
) -> SettingState | None:
    """Estado da conta agora (ativa/inativa ou validade da senha), só leitura; None se não deu."""
    name = str(params.get("role") or params.get("user") or "")
    host = str(params.get("host", ""))
    try:
        reader = open_session(connection_params(item, password, read_only=True))
    except DbAccessError:
        return None
    try:
        result = read_access_roles(reader)
    except (DbAccessError, PrivilegesNotReadOnlyError):
        return None
    finally:
        reader.close()
    found = next((u for u in result["users"] if u["name"] == name and u["host"] == host), None)
    if found is None:
        return None
    if kind == "login":
        value = "inactive" if found["inactive"] else "active"
    else:
        value = found["password"]["expires_at"] or "no_expiry"
    return {"value": value, "pending_restart": False, "unit": ""}


def _grant_state(
    record: ConnectionRecord,
    item: ConnectionInput,
    password: str,
    level: str,
    params: dict[str, Any],
) -> SettingState | None:
    """Permissões diretas do alvo agora, por uma sessão só de leitura; None se não deu."""
    try:
        reader = open_session(
            replace(connection_params(item, password, read_only=True), inherit_timeouts=True)
        )
    except DbAccessError:
        return None
    try:
        granted = read_grant_state(reader, record["engine"], level, params)
    except (DbAccessError, KeyError):
        return None
    finally:
        reader.close()
    return {"value": ", ".join(granted), "pending_restart": False, "unit": ""}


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
    grants: str | None = None,
    user_state: str | None = None,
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
    read_grants = functools.partial(
        _grant_state, record, item, password, grants or "", params or {}
    )
    grants_before = read_grants() if grants else None
    read_account = functools.partial(
        _user_state, record, item, password, user_state or "", params or {}
    )
    account_before = read_account() if user_state else None

    def compare() -> tuple[MaintenanceReport | None, SettingChange | None]:
        report = _maintenance_report(kind, record["engine"], target, state_before, read_state)
        change = _setting_change(setting, setting_before, read_now) if setting else None
        if user_setting:
            change = _setting_change(user_setting, user_before, read_user, "user")
        if grants:
            change = _setting_change(grants, grants_before, read_grants, "grants")
        if user_state:
            change = _setting_change(f"account_{user_state}", account_before, read_account, "user")
        return report, change

    return compare


def _refuse_blocked_group(
    item: ConnectionInput, password: str, declared: Intervention, params: dict[str, Any]
) -> None:
    """Intervenção de grupo que não pode rodar (sem grupos no servidor, papel com objetos)."""
    try:
        check = _group_check(item, password, declared, params)
    except DbAccessError as exc:
        raise BridgeError(exc.kind, exc.message, {"detail": exc.detail}) from None
    if check is not None and check["blocked"]:
        code = "group_unsupported" if check["reason"] == "unsupported_version" else "group_in_use"
        message = check["message"] or {}
        raise BridgeError(
            code,
            message.get("pt", "A intervenção de grupo não pode rodar."),
            {"group_check": check},
        )


def _secret_sender(session: Any, secrets: list[str]) -> Callable[[str], str]:
    """O que vai ao banco no lugar de cada senha: no PostgreSQL o hash SCRAM-SHA-256,
    feito aqui, quando o driver permite; senão (e no MySQL) o próprio texto."""
    encrypt = getattr(session, "encrypt_password", None)

    def send(value: str) -> str:
        hashed = encrypt(value) if callable(encrypt) else None
        if hashed:
            secrets.append(hashed)  # se um erro repetir o hash, também sai mascarado
            return str(hashed)
        return value

    return send


@registry.command("interventions.run")
def interventions_run(  # noqa: PLR0912, PLR0915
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
    _refuse_blocked_group(item, password, declared, params or {})
    timeout_ms = declared.timeout_ms
    # cada comando roda sozinho, em autocommit (ALTER SYSTEM, VACUUM… não aceitam transação)
    # Com a senha mascarada ('***'): é o que a tela, o andamento e o histórico veem
    statements = render_statements(declared, params or {})
    secrets = secret_values(declared, params or {})
    if timeout_ms is not None:
        params_rw = replace(params_rw, statement_timeout_ms=timeout_ms)
    try:
        session = open_session(params_rw)
    except DbAccessError as exc:
        raise BridgeError(exc.kind, exc.message, {"detail": exc.detail}) from None

    if declared.account_guard is not None:
        # a trava vale aqui, na sessão que vai rodar, e não só na tela
        try:
            with _intervention_errors():
                refuse_own_account(session, record["engine"], repeat_values(declared, params or {}))
        except DbAccessError as exc:
            session.close()
            raise BridgeError(exc.kind, exc.message, {"detail": exc.detail}) from None
        except BridgeError:
            session.close()
            raise

    steps: list[InterventionStep] = []
    started = time.monotonic()
    # o comando de verdade (com a senha, ou o hash SCRAM no PostgreSQL) só existe aqui, na memória
    real_statements = render_statements(declared, params or {}, _secret_sender(session, secrets))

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
    stack.enter_context(_cancellable_write(record, password, session))
    compare = _observe_changes(
        record,
        item,
        password,
        declared.setting,
        info["id"],
        params,
        declared.user_setting,
        declared.grants,
        declared.user_state,
    )
    try:
        rows: list[tuple[Any, ...]] = []
        failed = 0
        number = 0
        skip_to = 0
        for number, statement in enumerate(statements, start=1):
            if number <= skip_to:
                continue
            t0 = time.monotonic()
            if tracked is not None:
                if tracked.cancelled:
                    raise DbAccessError(ErrorKind.CANCELLED)
                tracked.begin_command(statement, number, len(statements))
            _wait_for_end(session, real_statements[number - 1])
            try:
                answer = session.fetch_all(real_statements[number - 1])
            except DbAccessError as exc:
                stopped = tracked is not None and tracked.cancelled
                if not declared.keep_going or stopped:
                    raise
                # Lote: o erro fica no passo e os outros comandos seguem
                failed += 1
                skip_to = number + rest_of_value(declared, number)
                steps.append(
                    {
                        "sql": statement,
                        "result": "",
                        "duration_ms": int((time.monotonic() - t0) * 1000),
                        "error": mask_secrets(exc.detail or exc.message, secrets),
                    }
                )
                continue
            rows = answer or rows
            steps.append(
                {
                    "sql": statement,
                    "result": _result_text(answer),
                    "duration_ms": int((time.monotonic() - t0) * 1000),
                }
            )
    except DbAccessError as exc:
        detail = mask_secrets(exc.detail, secrets)
        entry = log.record(entry_for("error", f"{exc.kind}: {detail or exc.message}"))
        raise BridgeError(
            exc.kind,
            exc.message,
            {
                "detail": detail,
                "log_id": entry["id"],
                # o que já tinha rodado antes do erro (os comandos rodam em autocommit)
                "steps": steps,
                "failed_sql": statements[max(number, 1) - 1],
            },
        ) from None
    except Exception as exc:
        # erro inesperado: nada que repita a senha chega à interface nem ao log
        raise BridgeError(
            "internal_error",
            "Erro inesperado ao rodar a intervenção.",
            {"type": type(exc).__name__, "detail": mask_secrets(str(exc), secrets)},
        ) from None
    finally:
        stack.close()
        session.close()
    if declared.repeat_param is not None:
        # Lote: o histórico diz quantos comandos deram certo; com erro, o status é erro
        result_text = _batch_result(steps)
        entry = log.record(entry_for("error" if failed else "ok", result_text))
    else:
        entry = log.record(entry_for("ok", mask_secrets(_result_text(rows), secrets)))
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


# --- Parar uma execução -----------------------------------------------------------------


class CancelResult(TypedDict):
    #: pedidos de parar enviados ao banco
    sent: int


def _cancellable_write(
    record: ConnectionRecord, password: str, session: Any, write: bool = True
) -> contextlib.AbstractContextManager[None]:
    """No MySQL, uma escrita não tem tempo limite do cliente: registra o Parar."""
    if record["engine"] != "mysql" or not write:
        return contextlib.nullcontext()
    return cancelling.cancellable(None, record, password, session)


def _wait_for_end(session: Any, sql: str) -> None:
    """Escrita no MySQL: o cliente espera o fim real, para não dar erro com o comando rodando."""
    setter = getattr(session, "wait_for_server", None)
    if callable(setter):
        setter(classify(sql).kind == "write")


@registry.command("commands.cancel")
def commands_cancel(run_id: str) -> CancelResult:
    """Para a execução `run_id`: o comando atual no banco e os seguintes."""
    if not isinstance(run_id, str) or not run_id:
        raise BridgeError(ErrorCode.INVALID_PARAMS, "run_id precisa ser um texto.")
    try:
        return {"sent": cancelling.cancel(run_id, open_session)}
    except DbAccessError as exc:
        raise BridgeError(exc.kind, exc.message, {"detail": exc.detail}) from None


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

    def before(_index: int, sql: str) -> bool:
        _wait_for_end(session, sql)
        return True

    try:
        with watcher, _cancellable_write(record, password, session, kind == "write"):
            run = run_statements(cast(CommandSession, session), items, rows, before=before)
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
# o editor roda o que o usuário escreveu: mais tempo que as leituras do diagnóstico (15 s).
# o editor usa o limite de Configurações (editor_timeout_s); este fica para a leitura da
# estrutura da grade editável e para gravar a edição rápida
EDITOR_TIMEOUT_MS = 60_000
#: tempo limite da sessão curta que manda parar o comando do editor
EDITOR_CANCEL_TIMEOUT_MS = 5_000
MAX_EDITOR_STATEMENTS = 100


class EditorRunResult(TypedDict):
    results: list[StatementResult]
    duration_ms: int
    stopped: bool
    # o usuário apertou Parar
    cancelled: bool
    read_only: bool
    max_rows: int
    #: o comando que passou do tempo limite e segue em segundo plano (MySQL)
    background: BackgroundNotice | None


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
    timeout_ms = editor_timeout_ms(id)
    notice: BackgroundNotice | None = None
    try:
        # no MySQL o servidor não corta escrita; passado o limite, segue em segundo plano
        if record["engine"] == "mysql" and writes and timeout_ms > 0:
            run, notice = run_with_limit(
                live,
                slot,
                timeout_ms,
                items,
                max_rows,
                connection_name=record["name"],
                context=record,
                on_finish=functools.partial(_log_background, record, items, writes),
            )
        else:
            with live.using(slot, read_only=safe, timeout_ms=timeout_ms) as session:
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
    # o que foi para segundo plano entra no histórico quando terminar, numa entrada só
    if notice is None:
        _log_editor_writes(record, items, writes, run["results"], run["duration_ms"])
    return {**run, "read_only": safe, "max_rows": max_rows, "background": notice}


def _log_editor_writes(
    record: ConnectionRecord,
    items: list[str],
    writes: list[int],
    results: list[StatementResult],
    duration_ms: int,
) -> None:
    """escrita do editor entra no histórico de ações (só os comandos que alteram)."""
    write_sql = {items[i] for i in writes}
    executed = [r for r in results if r["sql"] in write_sql]
    if not executed:
        return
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
        duration_ms=duration_ms,
    )


def _log_background(  # noqa: PLR0913, PLR0917
    record: ConnectionRecord,
    items: list[str],
    writes: list[int],
    job: Job,
    results: list[StatementResult],
    duration_ms: int,
) -> None:
    """Histórico do lote que foi para segundo plano: só o que rodou, com o resultado real."""
    ran = [i for i in writes if i <= job.index]
    # a conexão pode ter sido apagada enquanto o comando rodava: o registro fica com o nome
    try:
        connection_store().get(job.connection_id)
    except ConnectionStoreError:
        record = cast(ConnectionRecord, {**record, "id": None})
    _log_editor_writes(record, items, ran, results, duration_ms)


def editor_timeout_ms(id: int) -> int:
    """Tempo limite do editor SQL desta conexão em ms; 0 = o app não impõe limite."""
    params = [p for p in app_params() if p["id"] == EDITOR_TIMEOUT_S]
    value = limits_store().effective(params, id)[EDITOR_TIMEOUT_S]["value"]
    return max(0, int(value * 1000))


class EditorCancelResult(TypedDict):
    #: pedidos de parar enviados ao banco (um por comando rodando no editor)
    sent: int


def _cancel_sql(engine: str, pid: int) -> str:
    if engine == "postgresql":
        return f"SELECT pg_cancel_backend({int(pid)})"
    return f"KILL QUERY {int(pid)}"


# --- Comandos em segundo plano ----------------------------------------------------------


def _job(job_id: str) -> Job:
    job = background_runs().get(job_id)
    if job is None:
        raise BridgeError(
            "unknown_job", "Este comando não está mais na lista do app.", {"job_id": job_id}
        )
    return job


@registry.command("editor.background_list")
def editor_background_list(id: int | None = None) -> list[BackgroundJob]:
    """Comandos que foram para segundo plano (de uma conexão ou de todas)."""
    return [job.info() for job in background_runs().list(id)]


@registry.command("editor.background_get")
def editor_background_get(job_id: str) -> BackgroundJob:
    return _job(job_id).info()


@registry.command("editor.background_cancel")
def editor_background_cancel(job_id: str) -> EditorCancelResult:
    """Parar: `KILL QUERY` na sessão do comando em segundo plano, por uma sessão curta.

    Usa a senha da conexão ligada ou a do cofre; sem nenhuma, `password_required`.
    """
    job = _job(job_id)
    if job.state != "running":
        return {"sent": 0}
    record = cast(ConnectionRecord, job.context)
    password = live_connections().password(job.connection_id)
    if password is None:
        _, _, password = _saved_connection(connection_store(), job.connection_id, None)
    # marca antes: a resposta do comando parado pode chegar antes de o KILL voltar
    before = job.stop_requested
    job.stop_requested = True
    try:
        cancelling.kill_query(cancelling.target_for(record, password, job.pid), open_session)
    except DbAccessError as exc:
        job.stop_requested = before
        raise BridgeError(exc.kind, exc.message, {"detail": exc.detail}) from None
    return {"sent": 1}


@registry.command("editor.background_dismiss")
def editor_background_dismiss(job_id: str) -> bool:
    """Tira da lista um comando que já terminou; False se ele ainda roda ou não existe."""
    return background_runs().dismiss(job_id)


@registry.command("editor.cancel")
def editor_cancel(id: int, run_id: str | None = None) -> EditorCancelResult:
    """Botão Parar do editor SQL: para o comando que está rodando.

    Os comandos seguintes da mesma execução não vão ao banco (`run_id`), e o que está rodando
    recebe `KILL QUERY` (MySQL) ou `pg_cancel_backend` (PostgreSQL) por uma sessão curta, aberta
    só para isso: a do editor está ocupada. A sessão do editor continua aberta.
    """
    if isinstance(run_id, str) and run_id:
        progress.cancel(run_id)
    with _connection_errors():
        record = connection_store().get(id)
    live = live_connections().get(id)
    if live is None:
        raise BridgeError("not_connected", "Conecte a conexão para usar o editor SQL.", {"id": id})
    pids = [
        pid
        for session in live.busy_sessions((EDITOR_SLOT, EDITOR_WRITE_SLOT))
        if isinstance(pid := getattr(session, "backend_pid", None), int)
    ]
    if not pids:
        return {"sent": 0}
    try:
        killer = live.opener(live.password, True, EDITOR_CANCEL_TIMEOUT_MS)
    except DbAccessError as exc:
        raise BridgeError(exc.kind, exc.message, {"detail": exc.detail}) from None
    try:
        for pid in pids:
            killer.query(_cancel_sql(record["engine"], pid))
    except DbAccessError as exc:
        raise BridgeError(exc.kind, exc.message, {"detail": exc.detail}) from None
    finally:
        killer.close()
    _logger.info("editor da conexão %s: pedido de parar enviado (%s)", id, len(pids))
    return {"sent": len(pids)}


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


# --- Alterar tabela pelo Diagrama ER e amostra dos dados ---------------

#: sessão somente leitura própria: ler a estrutura não espera as abas nem o editor
DESIGN_SLOT = "design"
SAMPLE_SLOT = "sample"
DESIGN_LOG_ID = "table:design"


class DesignRun(TypedDict):
    status: str
    steps: list[RunStep]
    failed_index: int | None
    leftover_index: LeftoverIndex | None
    msg: Msg | None
    duration_ms: int
    entry: LogEntry


@contextmanager
def _table_session(
    id: int, slot: str, timeout_ms: int
) -> Iterator[tuple[ConnectionRecord, Session]]:
    """Sessão somente leitura da conexão ligada, com os erros do motor virando erros da ponte."""
    with _connection_errors():
        record = connection_store().get(id)
    live = live_connections().get(id)
    if live is None:
        raise BridgeError("not_connected", "Conecte a conexão primeiro.", {"id": id})
    try:
        with live.using(slot, read_only=True, timeout_ms=timeout_ms) as session:
            yield record, session
    except DbAccessError as exc:
        if exc.kind == ErrorKind.CONNECTION_LOST:
            raise _drop_connection(id, exc.detail) from None
        raise BridgeError(exc.kind, exc.message, {"detail": exc.detail}) from None
    except (DesignError, SampleError) as exc:
        raise BridgeError(exc.code, exc.message) from None


def _table_names(schema: object, table: object) -> None:
    if not isinstance(schema, str) or not isinstance(table, str) or not schema or not table:
        raise BridgeError(ErrorCode.INVALID_PARAMS, "schema e table precisam ser textos.")


def _design_changes(data: object) -> DesignChanges:
    try:
        return parse_changes(data)
    except DesignError as exc:
        raise BridgeError(exc.code, exc.message) from None


def _read_design(
    session: Session,
    record: ConnectionRecord,
    schema: str,
    table: str,
    changes: DesignChanges | None,
) -> TableInfo:
    return read_table(session, cast(Engine, record["engine"]), schema, table, changes)


@registry.command("table.design_read")
def table_design_read(id: int, schema: str, table: str) -> TableDesign:
    """A tabela como está: colunas, índices e o que não pode mudar."""
    _table_names(schema, table)
    with _table_session(id, DESIGN_SLOT, CHECK_TIMEOUT_MS) as (record, session):
        info = _read_design(session, record, schema, table, None)
    return table_design(info, record["safe_mode"])


@registry.command("table.design_plan")
def table_design_plan(id: int, schema: str, table: str, changes: dict[str, Any]) -> DesignPlan:
    """Os comandos e o risco de cada um; não altera nada."""
    _table_names(schema, table)
    wanted = _design_changes(changes)
    with _table_session(id, DESIGN_SLOT, CHECK_TIMEOUT_MS) as (record, session):
        info = _read_design(session, record, schema, table, wanted)
    return build_plan(info, wanted)


@registry.command("table.design_check")
def table_design_check(id: int, schema: str, table: str, changes: dict[str, Any]) -> DesignCheck:
    """Os dados cabem? Há transações abertas na tabela? Só lê."""
    _table_names(schema, table)
    wanted = _design_changes(changes)
    with _table_session(id, DESIGN_SLOT, CHECK_TIMEOUT_MS) as (record, session):
        info = _read_design(session, record, schema, table, wanted)
        own = own_session_pids(record["host"], record["port"])
        return check_design(session, info, wanted, own)


def _leftover(
    item: ConnectionInput, password: str, info: TableInfo, statement: Statement
) -> LeftoverIndex | None:
    """Procura o índice inválido por outra sessão: a que rodou pode ter caído."""
    try:
        reader = open_session(connection_params(item, password, read_only=True))
    except DbAccessError:
        return None
    try:
        return leftover_index(reader, info.schema, info.table, statement)
    except DbAccessError:
        return None
    finally:
        reader.close()


@registry.command("table.design_run")
def table_design_run(  # noqa: PLR0913, PLR0917 - parâmetros nomeados da ponte
    id: int,
    schema: str,
    table: str,
    changes: dict[str, Any],
    statements: list[str],
    confirmed: bool = False,
    typed_name: str | None = None,
) -> DesignRun:
    """Roda o plano que a tela mostrou.

    O plano é montado de novo e tem de ser idêntico; o modo seguro precisa estar desligado e, quando
    trava a tabela ou perde dados, o nome dela digitado. Roda numa sessão de escrita própria, sem
    tempo limite do app, para no primeiro erro e registra no Histórico de ações.
    """
    _table_names(schema, table)
    wanted = _design_changes(changes)
    with _table_session(id, DESIGN_SLOT, CHECK_TIMEOUT_MS) as (record, session):
        if record["safe_mode"]:
            raise BridgeError(
                "safe_mode_on",
                "O modo seguro está ligado: desligue-o na conexão para alterar a tabela.",
                {"connection": record["name"]},
            )
        if confirmed is not True:
            raise BridgeError("confirmation_required", "Confirme depois de ver os comandos.")
        info = _read_design(session, record, schema, table, wanted)
    plan = build_plan(info, wanted)
    if plan["problems"] or not plan["statements"]:
        raise BridgeError(
            "plan_blocked", "O plano não pode ser executado.", {"problems": plan["problems"]}
        )
    if statements != [s["sql"] for s in plan["statements"]]:
        raise BridgeError(
            "plan_changed", "A tabela ou as mudanças mudaram: confira os comandos de novo."
        )
    if plan["needs_name"] and typed_name != table:
        raise BridgeError("name_mismatch", "Digite o nome da tabela para confirmar.")
    _, item, password = _saved_connection(connection_store(), id, None)
    params = replace(connection_params(item, password, read_only=False), statement_timeout_ms=0)
    try:
        writer = open_session(params)
    except DbAccessError as exc:
        raise BridgeError(exc.kind, exc.message, {"detail": exc.detail}) from None
    tracked = progress.current()
    started = time.monotonic()
    try:
        with (
            _watch_database(record, item, password, writer),
            cancelling.cancellable(None, record, password, writer),
        ):
            outcome: Outcome = execute(
                writer,
                plan["statements"],
                wanted.lock_wait_s,
                lambda: tracked is not None and tracked.cancelled,
                tracked.begin_command if tracked is not None else lambda sql, number, total: None,
            )
    finally:
        writer.close()
    leftover: LeftoverIndex | None = None
    if outcome.failed_index is not None and outcome.steps:
        leftover = _leftover(item, password, info, plan["statements"][outcome.failed_index])
        if leftover is not None and outcome.msg is None:
            outcome.msg = msg("invalid_index_left", index=leftover["name"])
    duration = int((time.monotonic() - started) * 1000)
    done = sum(1 for step in outcome.steps if step["error"] is None)
    result = f"{done}/{len(plan['statements'])} ok"
    failure = next((s["error"] for s in outcome.steps if s["error"]), None)
    if failure or outcome.status != "ok":
        result += f"; {outcome.status}: {failure or 'parado'}"
    entry = InterventionLog(get_database()).record(
        {
            "connection_id": id,
            "connection_name": record["name"],
            "intervention_id": DESIGN_LOG_ID,
            "kind": "intervention",
            "sql": "\n".join(f"{s['sql']};" for s in plan["statements"]),
            "status": "ok" if outcome.status == "ok" else "error",
            "result": result,
            "duration_ms": duration,
        }
    )
    live = live_connections().get(id)
    if live is not None:
        for slot in ("read", DESIGN_SLOT, SAMPLE_SLOT):
            live.reopen(slot)
    return {
        "status": outcome.status,
        "steps": outcome.steps,
        "failed_index": outcome.failed_index,
        "leftover_index": leftover,
        "msg": outcome.msg,
        "duration_ms": duration,
        "entry": entry,
    }


@registry.command("schema.sample")
def schema_sample(id: int, schema: str, table: str) -> TableSample:
    """Até 20 linhas da tabela: só leitura, 5 s, nada vai para log nem para o SQLite."""
    _table_names(schema, table)
    with _table_session(id, SAMPLE_SLOT, SAMPLE_TIMEOUT_MS) as (record, session):
        return read_sample(session, cast(Engine, record["engine"]), schema, table)
