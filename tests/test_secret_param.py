"""Parâmetro secreto das intervenções: a senha entra no comando só na execução."""

from __future__ import annotations

import logging
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest

from dbcheckup.bridge.api import BridgeApi
from dbcheckup.dbaccess import DbAccessError, ErrorKind
from dbcheckup.interventions import (
    Intervention,
    InterventionError,
    Param,
    register,
    render_sql,
    render_statements,
    unregister,
)
from dbcheckup.interventions.catalog import info, mask_secrets

TEXTS = {"pt": "texto", "en": "text"}
# aspas simples, aspas duplas, barra invertida e % juntos
SECRET = "Pa'ss\"w\\o%rd_Zq7"
HASH = "SCRAM-SHA-256$4096:c2FsdA==$stored:server"


class FakeSession:
    def __init__(self, hashed: bool = False, fail_with: str | None = None) -> None:
        self.writes: list[str] = []
        self.read_only = False
        self.closed = False
        self.fail_with = fail_with
        if hashed:
            self.encrypt_password = lambda pw, user="": HASH

    def fetch_all(self, sql: str, params: tuple[Any, ...] = ()) -> list[tuple[Any, ...]]:
        if "pg_backend_pid" in sql or "CONNECTION_ID" in sql:
            return [(1,)]
        if self.fail_with is not None:
            raise DbAccessError(ErrorKind.QUERY_FAILED, f'erro perto de "{self.fail_with}"')
        self.writes.append(sql)
        return []

    def close(self) -> None:
        pass


def make(engine: Any, sql: str) -> Intervention:
    return Intervention(
        id=f"test.secret.{engine}",
        engine=engine,
        title=TEXTS,
        description=TEXTS,
        effect=TEXTS,
        sql=sql,
        params=(Param("role", "ident"), Param("password", "secret")),
    )


PG_SQL = "ALTER ROLE {role:ident} PASSWORD {password:secret}"


@pytest.fixture
def pg_item() -> Iterator[Intervention]:
    item = register(make("postgresql", PG_SQL))
    yield item
    unregister(item.id)


@pytest.fixture
def mysql_item() -> Iterator[Intervention]:
    item = register(
        Intervention(
            id="test.secret.mysql",
            engine="mysql",
            title=TEXTS,
            description=TEXTS,
            effect=TEXTS,
            sql="ALTER USER {user:text}@'%' IDENTIFIED BY {password:secret}",
            params=(Param("user", "text"), Param("password", "secret")),
        )
    )
    yield item
    unregister(item.id)


def test_secret_is_declared_and_listed(pg_item: Intervention) -> None:
    """Tipo `secret` no catálogo."""
    assert {"name": "password", "kind": "secret"} in info(pg_item)["params"]
    with pytest.raises(ValueError, match="marcadores"):
        make("postgresql", "ALTER ROLE {role:ident} PASSWORD {password:text}")


def test_secret_is_validated(pg_item: Intervention) -> None:
    """O valor é validado."""
    for bad in ("", None, 12, "a\x00b", "x" * 1001):
        with pytest.raises(InterventionError) as err:
            render_sql(pg_item, {"role": "app", "password": bad})
        assert err.value.code == "invalid_params"


def test_render_masks_by_default_and_quotes_on_reveal(
    pg_item: Intervention, mysql_item: Intervention
) -> None:
    """'***' na prévia; aspas do banco só ao revelar (aspas, barra e %)."""
    params = {"role": "app", "password": SECRET}
    assert render_sql(pg_item, params) == "ALTER ROLE \"app\" PASSWORD '***'"
    assert render_statements(pg_item, params) == ["ALTER ROLE \"app\" PASSWORD '***'"]
    assert render_sql(pg_item, params, lambda v: v) == (
        "ALTER ROLE \"app\" PASSWORD E'Pa''ss\"w\\\\o%rd_Zq7'"
    )
    my = {"user": "app", "password": SECRET}
    assert render_sql(mysql_item, my) == "ALTER USER 'app'@'%' IDENTIFIED BY '***'"
    assert render_sql(mysql_item, my, lambda v: v) == (
        "ALTER USER 'app'@'%' IDENTIFIED BY 'Pa''ss\"w\\\\o%rd_Zq7'"
    )
    plain = render_sql(pg_item, {"role": "app", "password": "abc'd"}, lambda v: v)
    assert plain.endswith("PASSWORD 'abc''d'")


def test_mask_secrets_covers_quoting_variants() -> None:
    """Erro do banco que repete o valor sai mascarado."""
    text = f"erro: {SECRET} / {SECRET.replace(chr(39), chr(39) * 2)} / {HASH}"
    masked = mask_secrets(text, [SECRET, HASH])
    assert "Zq7" not in masked
    assert "SCRAM" not in masked


def _api(
    monkeypatch: pytest.MonkeyPatch, engine: str, session: FakeSession
) -> tuple[BridgeApi, int]:
    monkeypatch.setattr("dbcheckup.bridge.commands.open_session", lambda _p: session)
    api = BridgeApi()
    form = {"name": "X", "engine": engine, "host": "h", "port": 1, "username": "u", "database": "d"}
    cid = int(api.call("connections.create", {"connection": form, "password": "p"})["result"]["id"])
    api.call("connections.set_safe_mode", {"id": cid, "enabled": False, "confirmed": True})
    return api, cid


def _everything_on_disk(config: Path) -> bytes:
    return b"".join(p.read_bytes() for p in sorted(config.rglob("*")) if p.is_file())


def test_preview_and_history_never_show_the_secret(
    monkeypatch: pytest.MonkeyPatch,
    pg_item: Intervention,
    isolated_config: Path,
    caplog: pytest.LogCaptureFixture,
) -> None:
    """Prévia e histórico sem a senha; varredura do SQLite e dos logs."""
    caplog.set_level(logging.DEBUG)
    session = FakeSession()
    api, cid = _api(monkeypatch, "postgresql", session)
    params = {"role": "app", "password": SECRET}
    preview = api.call(
        "interventions.preview", {"id": cid, "intervention": pg_item.id, "params": params}
    )
    assert preview["result"]["sql"] == "ALTER ROLE \"app\" PASSWORD '***'"
    no_confirm = api.call(
        "interventions.run", {"id": cid, "intervention": pg_item.id, "params": params}
    )
    assert no_confirm["error"]["code"] == "confirmation_required"
    assert "Zq7" not in str(no_confirm)
    res = api.call(
        "interventions.run",
        {"id": cid, "intervention": pg_item.id, "params": params, "confirmed": True},
    )
    assert res["ok"] is True, res
    # no banco foi o texto de verdade; em lugar nenhum mais ele aparece
    assert session.writes == ["ALTER ROLE \"app\" PASSWORD E'Pa''ss\"w\\\\o%rd_Zq7'"]
    assert "Zq7" not in str(res)
    assert res["result"]["steps"][0]["sql"] == "ALTER ROLE \"app\" PASSWORD '***'"
    entry = api.call("interventions.log", {"id": cid})["result"][0]
    assert entry["sql"] == "ALTER ROLE \"app\" PASSWORD '***'"
    for needle in (b"Zq7", b"Pa'ss", b"Pa''ss"):
        assert needle not in _everything_on_disk(isolated_config)
    assert "Zq7" not in caplog.text


def test_postgres_sends_scram_hash_when_driver_allows(
    monkeypatch: pytest.MonkeyPatch, pg_item: Intervention
) -> None:
    """PostgreSQL envia o hash SCRAM em vez do texto."""
    session = FakeSession(hashed=True)
    api, cid = _api(monkeypatch, "postgresql", session)
    res = api.call(
        "interventions.run",
        {
            "id": cid,
            "intervention": pg_item.id,
            "params": {"role": "app", "password": SECRET},
            "confirmed": True,
        },
    )
    assert res["ok"] is True, res
    assert session.writes == [f"ALTER ROLE \"app\" PASSWORD '{HASH}'"]


def test_mysql_sends_identified_by_text(
    monkeypatch: pytest.MonkeyPatch, mysql_item: Intervention
) -> None:
    """MySQL envia IDENTIFIED BY com o texto."""
    session = FakeSession()
    api, cid = _api(monkeypatch, "mysql", session)
    res = api.call(
        "interventions.run",
        {
            "id": cid,
            "intervention": mysql_item.id,
            "params": {"user": "app", "password": SECRET},
            "confirmed": True,
        },
    )
    assert res["ok"] is True, res
    assert session.writes == ["ALTER USER 'app'@'%' IDENTIFIED BY 'Pa''ss\"w\\\\o%rd_Zq7'"]
    log_sql = api.call("interventions.log", {"id": cid})["result"][0]["sql"]
    assert log_sql == "ALTER USER 'app'@'%' IDENTIFIED BY '***'"


@pytest.mark.parametrize("hashed", [False, True])
def test_database_error_repeating_the_value_is_masked(
    monkeypatch: pytest.MonkeyPatch,
    pg_item: Intervention,
    isolated_config: Path,
    caplog: pytest.LogCaptureFixture,
    hashed: bool,
) -> None:
    """Erro que repete o valor não vaza para a tela, o histórico, o SQLite nem o log."""
    caplog.set_level(logging.DEBUG)
    session = FakeSession(hashed=hashed, fail_with=HASH if hashed else SECRET)
    api, cid = _api(monkeypatch, "postgresql", session)
    res = api.call(
        "interventions.run",
        {
            "id": cid,
            "intervention": pg_item.id,
            "params": {"role": "app", "password": SECRET},
            "confirmed": True,
        },
    )
    assert res["ok"] is False
    text = str(res)
    assert "Zq7" not in text
    assert "SCRAM" not in text
    assert "***" in res["error"]["details"]["detail"]
    assert res["error"]["details"]["failed_sql"] == "ALTER ROLE \"app\" PASSWORD '***'"
    entry = api.call("interventions.log", {"id": cid})["result"][0]
    assert entry["status"] == "error"
    assert "Zq7" not in entry["result"]
    assert "SCRAM" not in entry["result"]
    disk = _everything_on_disk(isolated_config)
    assert b"Zq7" not in disk
    assert b"SCRAM-SHA-256$4096" not in disk
    assert "Zq7" not in caplog.text
