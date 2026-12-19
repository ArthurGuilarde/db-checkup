"""Contexto dos contadores: uptime, idade, recursos ligados, com sessão simulada."""

from __future__ import annotations

import datetime as dt
import pathlib
from typing import Any

import pytest

import dbcheckup.rules
from dbcheckup.bridge.api import BridgeApi
from dbcheckup.context import COUNTER_RULES, NotReadOnlyError, read_context
from dbcheckup.dbaccess import (
    DbAccessError,
    ErrorKind,
    QueryResult,
    ServerVersion,
    parse_mysql_version,
    parse_postgres_version,
)
from dbcheckup.limits import APP_PARAMS, COUNTERS_MIN_AGE_DAYS

NOW = dt.datetime(2026, 6, 10, 12, 0, tzinfo=dt.UTC)


class FakeSession:
    def __init__(
        self,
        answers: dict[str, list[tuple[Any, ...]] | Exception],
        version: ServerVersion,
        read_only: bool = True,
    ) -> None:
        self.answers = answers
        self.server_version = version
        self.read_only = read_only

    def fetch_all(self, sql: str, params: tuple[Any, ...] = ()) -> list[tuple[Any, ...]]:
        for key, answer in self.answers.items():
            if key in sql:
                if isinstance(answer, Exception):
                    raise answer
                return answer
        raise DbAccessError(ErrorKind.QUERY_FAILED, "sem resposta")

    def close(self) -> None:
        self.closed = True

    closed = False

    def query(self, sql: str, params: tuple[Any, ...] = ()) -> QueryResult:
        return QueryResult([], self.fetch_all(sql, params))


def pg(
    *,
    started: dt.datetime,
    reset: dt.datetime | None,
    extension: int = 1,
    preload: str = "pg_stat_statements",
    **extra: Any,
) -> FakeSession:
    answers: dict[str, Any] = {
        "pg_postmaster_start_time": [(started, NOW)],
        "pg_stat_database": [(reset,)],
        "pg_extension": [(extension, preload)],
    }
    answers.update(extra)
    return FakeSession(answers, parse_postgres_version(170002))


def my(*, uptime: int, ps: Any = 1, sys_schema: int = 1) -> FakeSession:
    return FakeSession(
        {
            "'Uptime'": [("Uptime", str(uptime))],
            "@@global.performance_schema": [(ps,)],
            "information_schema.SCHEMATA": [(sys_schema,)],
        },
        parse_mysql_version("8.4.3"),
    )


def feature(ctx: Any, name: str) -> Any:
    return next(f for f in ctx["features"] if f["id"] == name)


def test_postgresql_uptime_idade_e_pg_stat_statements() -> None:
    """PG mostra uptime, idade pelo stats_reset e pg_stat_statements ligado."""
    session = pg(started=NOW - dt.timedelta(days=30), reset=NOW - dt.timedelta(days=3))
    ctx = read_context(session, min_age_days=7)
    assert ctx["engine"] == "postgresql"
    assert ctx["uptime_seconds"] == 30 * 86_400
    assert ctx["counters_age_seconds"] == 3 * 86_400
    assert ctx["counters_source"] == "stats_reset"
    assert ctx["counters_since"] == "2026-06-07T12:00:00+00:00"
    assert feature(ctx, "pg_stat_statements")["state"] == "on"


def test_postgresql_sem_reset_usa_inicio_do_servidor() -> None:
    """Sem stats_reset, a idade dos contadores é o uptime."""
    ctx = read_context(pg(started=NOW - dt.timedelta(days=12), reset=None))
    assert ctx["counters_source"] == "server_start"
    assert ctx["counters_age_seconds"] == ctx["uptime_seconds"] == 12 * 86_400
    assert ctx["young"] is False


@pytest.mark.parametrize(
    ("extension", "preload", "reason"),
    [(0, "pg_stat_statements", "not_installed"), (1, "auto_explain", "not_preloaded")],
)
def test_postgresql_pg_stat_statements_desligado(extension: int, preload: str, reason: str) -> None:
    """Extensão ausente ou não carregada aparece como desligada, com o motivo."""
    session = pg(started=NOW, reset=None, extension=extension, preload=preload)
    f = feature(read_context(session), "pg_stat_statements")
    assert (f["state"], f["reason"]) == ("off", reason)


def test_mysql_uptime_performance_schema_e_sys() -> None:
    """MySQL mostra uptime (= idade dos contadores), performance_schema e sys."""
    ctx = read_context(my(uptime=90_000), min_age_days=7)
    assert ctx["engine"] == "mysql"
    assert ctx["uptime_seconds"] == 90_000
    assert ctx["counters_source"] == "server_start"
    assert feature(ctx, "performance_schema")["state"] == "on"
    assert feature(ctx, "sys_schema")["state"] == "on"
    assert {f["id"] for f in ctx["features"]} == {"performance_schema", "sys_schema"}


def test_mysql_recursos_desligados() -> None:
    """performance_schema desligado e sys ausente aparecem como desligados."""
    ctx = read_context(my(uptime=10, ps=0, sys_schema=0))
    assert (
        feature(ctx, "performance_schema")["state"],
        feature(ctx, "performance_schema")["reason"],
    ) == (
        "off",
        "disabled",
    )
    assert feature(ctx, "sys_schema")["reason"] == "missing"


def test_leitura_sem_permissao_vira_desconhecido() -> None:
    """Sem permissão para ler, o recurso fica 'unknown' em vez de derrubar."""
    denied = DbAccessError(ErrorKind.PERMISSION_DENIED, "negado")
    session = pg(started=NOW, reset=None)
    session.answers["pg_extension"] = denied
    assert feature(read_context(session), "pg_stat_statements")["state"] == "unknown"


@pytest.mark.parametrize("engine", ["postgresql", "mysql"])
def test_contadores_recentes_avisam_pelo_limite(engine: str) -> None:
    """Idade menor que o limite marca `young`; maior ou igual não."""
    if engine == "postgresql":
        session = pg(started=NOW - dt.timedelta(days=40), reset=NOW - dt.timedelta(days=2))
    else:
        session = my(uptime=2 * 86_400)
    assert read_context(session, min_age_days=7)["young"] is True
    assert read_context(session, min_age_days=1)["young"] is False
    ctx = read_context(session, min_age_days=7)
    assert ctx["min_age_days"] == 7
    assert ctx["counter_rules"]
    assert all(r.startswith(engine) for r in ctx["counter_rules"])
    assert set(ctx["counter_rules"]) <= set(COUNTER_RULES)


def test_limite_parametrizavel_no_catalogo() -> None:
    """O limite existe no catálogo de limites, com padrão de 7 dias."""
    param = next(p for p in APP_PARAMS if p["id"] == COUNTERS_MIN_AGE_DAYS)
    assert param["default"] == 7
    assert param["unit"] == "days"


def test_exige_sessao_somente_leitura() -> None:
    """A leitura recusa sessão que não seja somente leitura (ADR-008)."""
    session = pg(started=NOW, reset=None)
    session.read_only = False
    with pytest.raises(NotReadOnlyError):
        read_context(session)


def test_regras_dos_contadores_existem_no_pacote() -> None:
    """Toda regra citada em COUNTER_RULES existe no pacote embutido."""
    folder = pathlib.Path(dbcheckup.rules.__file__).parent / "builtin" / "rules"
    assert set(COUNTER_RULES) <= {p.stem for p in folder.glob("*.json")}


def test_ponte_devolve_o_contexto_no_diagnostico(monkeypatch: pytest.MonkeyPatch) -> None:
    """diagnostics.run traz o contexto e usa o limite da conexão."""
    session = pg(started=NOW - dt.timedelta(days=30), reset=NOW - dt.timedelta(days=3))
    monkeypatch.setattr("dbcheckup.bridge.commands.open_session", lambda _: session)
    api = BridgeApi()
    form = {
        "name": "PG",
        "engine": "postgresql",
        "host": "localhost",
        "port": 5432,
        "username": "u",
        "database": "shop",
    }
    cid = api.call("connections.create", {"connection": form, "password": "p"})["result"]["id"]
    res = api.call("diagnostics.run", {"id": cid, "area": "replication"})
    assert res["ok"] is True, res
    assert res["result"]["context"]["young"] is True
    api.call("limits.set", {"id": COUNTERS_MIN_AGE_DAYS, "value": 1})
    res = api.call("diagnostics.run", {"id": cid, "area": "replication"})
    context = res["result"]["context"]
    assert context["young"] is False
    assert context["min_age_days"] == 1
