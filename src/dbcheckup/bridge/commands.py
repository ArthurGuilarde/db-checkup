"""Único lugar onde os comandos da ponte são registrados.

Para expor uma função nova à interface: registre aqui com `@registry.command("area.acao")`,
receba parâmetros nomeados e devolva dados serializáveis em JSON. Depois declare o mesmo
comando em `ui/src/bridge/commands.ts`, com os tipos de parâmetros e resultado.
Erros esperados: levante `BridgeError` com um código estável.
"""

from __future__ import annotations

import base64
import binascii
import datetime as dt
import platform
import re
import time
from collections.abc import Iterator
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
from dbcheckup.diagnostics import Finding, RuleError, run_rules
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
from dbcheckup.interventions.catalog import info as intervention_info
from dbcheckup.inventory import Inventory, read_inventory
from dbcheckup.live import SessionOpener, live_connections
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
    RETENTION_RANGE,
    ClientHistory,
    ClientKey,
    Sampler,
    SamplerStatus,
    SampleStore,
    SamplingSettings,
    client_host,
    get_settings,
    sampler_manager,
    set_settings,
)
from dbcheckup.schema import ErPositions, SchemaView, read_schema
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
    with _connection_errors():
        return connection_store().set_safe_mode(id, enabled)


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
    interval_range: list[int]
    retention_range: list[int]


def _settings_result() -> SamplingSettingsResult:
    return {
        **_sampling_settings(),
        "interval_range": list(INTERVAL_RANGE),
        "retention_range": list(RETENTION_RANGE),
    }


@registry.command("sampling.settings")
def sampling_settings() -> SamplingSettingsResult:
    return _settings_result()


@registry.command("sampling.set_settings")
def sampling_set_settings(
    interval_seconds: int | None = None, retention_days: int | None = None
) -> SamplingSettingsResult:
    """Muda o intervalo e a guarda; vale já na próxima rodada das amostragens ligadas."""
    try:
        set_settings(
            settings_store, interval_seconds=interval_seconds, retention_days=retention_days
        )
    except ValueError as exc:
        raise BridgeError(ErrorCode.INVALID_PARAMS, str(exc)) from None
    return _settings_result()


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


class _DiagnosticContext(TypedDict):
    session: Session
    version: ServerVersion
    selection: RulesSelection
    rules: list[dict[str, Any]]
    language: str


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
    }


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
        result = run_rules(ctx["session"], rules, language=ctx["language"])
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
    findings: list[Finding]
    errors: list[RuleError]
    rules_run: int
    duration_ms: int


@registry.command("inventory.tables_indexes")
def inventory_tables_indexes(id: int, password: str | None = None) -> TablesIndexesResult:
    """Tabelas e índices com tamanho e uso, mais os achados das áreas `tables` e `indexes`."""
    with _diagnostic_session(id, password) as ctx:
        try:
            inventory = read_inventory(ctx["session"])
        except DbAccessError as exc:
            raise BridgeError(exc.kind, exc.message, {"detail": exc.detail}) from None
        rules = [r for r in ctx["rules"] if r["area"] in ("tables", "indexes")]
        result = run_rules(ctx["session"], rules, language=ctx["language"])
    return {
        "connection": connection_store().get(id),
        "version": ctx["version"].to_dict(),
        "rules": ctx["selection"],
        "language": ctx["language"],
        "read_at": dt.datetime.now(dt.UTC).isoformat(timespec="seconds"),
        "inventory": inventory,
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
        result = run_rules(ctx["session"], rules, language=ctx["language"])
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


@registry.command("logs.access")
def logs_access(id: int, password: str | None = None) -> AccessLogResult:
    """Se o servidor registra os acessos e, quando o app consegue ler, os mais recentes."""
    with _diagnostic_session(id, password) as ctx:
        try:
            access_log = read_access_log(ctx["session"])
        except DbAccessError as exc:
            raise BridgeError(exc.kind, exc.message, {"detail": exc.detail}) from None
        rules = [r for r in ctx["rules"] if r["area"] == "logs"]
        result = run_rules(ctx["session"], rules, language=ctx["language"])
    return {
        "connection": connection_store().get(id),
        "version": ctx["version"].to_dict(),
        "rules": ctx["selection"],
        "language": ctx["language"],
        "read_at": dt.datetime.now(dt.UTC).isoformat(timespec="seconds"),
        "access_log": access_log,
        **result,
    }


# --- Relatório por aba ------------------------------------------------------------------


class ReportResult(TypedDict):
    filename: str
    markdown: str
    html: str
    title: str
    #: a leitura da aba falhou (ex.: sem permissão) e o relatório diz o que ficou de fora
    partial: bool


class ReportSaved(TypedDict):
    path: str | None
    cancelled: bool


# erros que o relatório não engole: a interface precisa pedir a senha ou refazer a conexão
_REPORT_RAISE = {"password_required", ErrorKind.CONNECTION_LOST}


def _read_tab(tab: str, id: int, password: str | None) -> dict[str, Any]:
    if tab == "overview":
        return dict(diagnostics_run(id, None, password))
    if tab == "locks":
        return dict(diagnostics_run(id, "locks", password))
    if tab == "tables-indexes":
        return dict(inventory_tables_indexes(id, password))
    if tab == "clients":
        return dict(clients_list(id, password))
    return dict(logs_access(id, password))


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
        )
    )
    partial = read_error is not None or bool(result and result.get("errors"))
    return {**built, "partial": partial}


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


class InterventionRun(TypedDict):
    status: str
    result: str
    entry: LogEntry
    # o que aconteceu no banco, comando a comando (ajuste do teste da)
    steps: list[InterventionStep]
    duration_ms: int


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

    def entry_for(status: str, result: str) -> NewLogEntry:
        return {
            "connection_id": id,
            "connection_name": record["name"],
            "intervention_id": info["id"],
            "sql": sql,
            "status": status,
            "result": result,
        }

    steps: list[InterventionStep] = []
    started = time.monotonic()
    try:
        rows: list[tuple[Any, ...]] = []
        for statement in statements:
            t0 = time.monotonic()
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
        session.close()
    entry = log.record(entry_for("ok", _result_text(rows)))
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
    }


@registry.command("interventions.log")
def interventions_log(id: int | None = None, limit: int = 100) -> list[LogEntry]:
    """Intervenções executadas (mais novas primeiro), de uma conexão ou de todas."""
    return InterventionLog(get_database()).recent(id, max(1, min(int(limit), 500)))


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
    try:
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
