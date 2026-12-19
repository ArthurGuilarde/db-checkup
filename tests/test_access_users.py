"""Intervenções de usuário: comando exato, aspas, senha mascarada e catálogo."""

from __future__ import annotations

from typing import Any

import pytest

from dbcheckup.access.roles import INACTIVE_MARK
from dbcheckup.interventions import (
    InterventionError,
    all_interventions,
    get_intervention,
    render_sql,
    render_statements,
)
from dbcheckup.interventions.access_users import read_user_sessions

ACTIONS = [
    "create",
    "disable",
    "enable",
    "reset_password",
    "password_expiry_set",
    "password_expiry_clear",
]
PG_PARAMS: dict[str, dict[str, Any]] = {
    "create": {"role": "ana", "password": "s3"},
    "disable": {"role": "ana"},
    "enable": {"role": "ana"},
    "reset_password": {"role": "ana", "password": "s3"},
    "password_expiry_set": {"role": "ana", "valid_until": "2026-12-31"},
    "password_expiry_clear": {"role": "ana"},
}
MYSQL_PARAMS: dict[str, dict[str, Any]] = {
    "create": {"user": "ana", "host": "%", "password": "s3"},
    "disable": {"user": "ana", "host": "%"},
    "enable": {"user": "ana", "host": "%"},
    "reset_password": {"user": "ana", "host": "%", "password": "s3"},
    "password_expiry_set": {"user": "ana", "host": "%", "days": 90},
    "password_expiry_clear": {"user": "ana", "host": "%"},
}


@pytest.mark.parametrize("engine", ["postgresql", "mysql"])
@pytest.mark.parametrize("action", ACTIONS)
def test_every_action_is_declared_with_texts_and_docs(engine: str, action: str) -> None:
    item = get_intervention(f"{engine}.access.user.{action}")
    assert item.engine == engine
    for texts in (item.title, item.description, item.effect, item.applies):
        assert texts
        assert texts["pt"]
        assert texts["en"]
    assert item.docs
    assert all(url.startswith("https://") for url, _ in item.docs)
    assert item.id in {i.id for i in all_interventions(engine)}


def test_postgres_commands_are_exact() -> None:
    get = get_intervention
    assert render_statements(get("postgresql.access.user.create"), PG_PARAMS["create"]) == [
        "CREATE ROLE \"ana\" LOGIN PASSWORD '***'"
    ]
    assert render_statements(
        get("postgresql.access.user.reset_password"), PG_PARAMS["reset_password"]
    ) == ["ALTER ROLE \"ana\" PASSWORD '***'"]
    assert render_statements(
        get("postgresql.access.user.password_expiry_set"), PG_PARAMS["password_expiry_set"]
    ) == ["ALTER ROLE \"ana\" VALID UNTIL '2026-12-31'"]
    assert render_statements(
        get("postgresql.access.user.password_expiry_clear"), PG_PARAMS["password_expiry_clear"]
    ) == ["ALTER ROLE \"ana\" VALID UNTIL 'infinity'"]
    off = render_statements(get("postgresql.access.user.disable"), PG_PARAMS["disable"])
    assert off[0] == 'ALTER ROLE "ana" NOLOGIN'
    assert len(off) == 2
    assert INACTIVE_MARK in off[1]
    assert off[1].startswith("DO $dbcheckup$")
    assert "shobj_description" in off[1]
    on = render_statements(get("postgresql.access.user.enable"), PG_PARAMS["enable"])
    assert on[0] == 'ALTER ROLE "ana" LOGIN'
    assert len(on) == 2
    assert INACTIVE_MARK in on[1]


def test_postgres_mark_preserves_the_existing_comment() -> None:
    """O bloco só acrescenta a marca (e a reativação só a tira)."""
    off = render_statements(
        get_intervention("postgresql.access.user.disable"), PG_PARAMS["disable"]
    )[1]
    assert "btrim('" + INACTIVE_MARK + "' || ' ' || c)" in off
    assert f"position('{INACTIVE_MARK}' in c) = 0" in off
    on = render_statements(get_intervention("postgresql.access.user.enable"), PG_PARAMS["enable"])[
        1
    ]
    assert f"replace(c, '{INACTIVE_MARK}', '')" in on
    assert "'NULL'" in on  # sem comentário sobrando, o comentário é removido


def test_mysql_commands_are_exact() -> None:
    get = get_intervention
    expected = {
        "create": "CREATE USER 'ana'@'%' IDENTIFIED BY '***'",
        "disable": "ALTER USER 'ana'@'%' ACCOUNT LOCK",
        "enable": "ALTER USER 'ana'@'%' ACCOUNT UNLOCK",
        "reset_password": "ALTER USER 'ana'@'%' IDENTIFIED BY '***'",
        "password_expiry_set": "ALTER USER 'ana'@'%' PASSWORD EXPIRE INTERVAL 90 DAY",
        "password_expiry_clear": "ALTER USER 'ana'@'%' PASSWORD EXPIRE NEVER",
    }
    for action, sql in expected.items():
        item = get(f"mysql.access.user.{action}")
        assert render_statements(item, MYSQL_PARAMS[action]) == [sql]
    now = get("mysql.access.user.password_expire_now")
    assert render_sql(now, {"user": "ana", "host": "%"}) == "ALTER USER 'ana'@'%' PASSWORD EXPIRE"


def test_password_is_masked_in_the_preview_and_revealed_only_on_demand() -> None:
    for engine, params in (("postgresql", PG_PARAMS), ("mysql", MYSQL_PARAMS)):
        item = get_intervention(f"{engine}.access.user.create")
        masked = render_sql(item, {**params["create"], "password": "segredo"})
        assert "segredo" not in masked
        assert "'***'" in masked
        real = render_sql(item, {**params["create"], "password": "segredo"}, lambda v: v)
        assert "'segredo'" in real


def test_quotes_in_names_and_passwords() -> None:
    """Valores com aspas."""
    pg = get_intervention("postgresql.access.user.create")
    assert render_sql(pg, {"role": 'a"b', "password": "x'y"}, lambda v: v) == (
        "CREATE ROLE \"a\"\"b\" LOGIN PASSWORD 'x''y'"
    )
    assert render_sql(pg, {"role": "a", "password": "x\\y"}, lambda v: v) == (
        "CREATE ROLE \"a\" LOGIN PASSWORD E'x\\\\y'"
    )
    my = get_intervention("mysql.access.user.create")
    assert render_sql(my, {"user": "o'neil", "host": "10.%", "password": "p'q\\"}, lambda v: v) == (
        "CREATE USER 'o''neil'@'10.%' IDENTIFIED BY 'p''q\\\\'"
    )
    expiry = get_intervention("postgresql.access.user.password_expiry_set")
    assert render_sql(expiry, {"role": "a", "valid_until": "x'; DROP"}) == (
        "ALTER ROLE \"a\" VALID UNTIL 'x''; DROP'"
    )


def test_create_in_group_runs_the_next_commands_in_the_same_intervention() -> None:
    pg = get_intervention("postgresql.access.user.create_in_group")
    assert render_statements(pg, {"role": "ana", "password": "s", "group": "vendas"}) == [
        "CREATE ROLE \"ana\" LOGIN PASSWORD '***'",
        'GRANT "vendas" TO "ana"',
    ]
    my = get_intervention("mysql.access.user.create_in_group")
    assert my.needs_groups is True
    assert render_statements(
        my, {"user": "ana", "host": "10.%", "password": "s", "group": "vendas"}
    ) == [
        "CREATE USER 'ana'@'10.%' IDENTIFIED BY '***'",
        "GRANT 'vendas' TO 'ana'@'10.%'",
        "SET DEFAULT ROLE ALL TO 'ana'@'10.%'",
    ]


def test_mysql_accepts_the_account_host() -> None:
    item = get_intervention("mysql.access.user.create")
    sql = render_sql(item, {"user": "ana", "host": "192.168.0.%", "password": "x"})
    assert sql == "CREATE USER 'ana'@'192.168.0.%' IDENTIFIED BY '***'"


def test_disable_warns_about_sessions_and_reads_the_state() -> None:
    """Só inativar avisa das sessões; as ações de estado leem antes e depois."""
    for engine in ("postgresql", "mysql"):
        assert get_intervention(f"{engine}.access.user.disable").warns_sessions is True
        assert get_intervention(f"{engine}.access.user.enable").warns_sessions is False
        assert get_intervention(f"{engine}.access.user.disable").user_state == "login"
        assert get_intervention(f"{engine}.access.user.password_expiry_set").user_state == (
            "password_expiry"
        )
        assert get_intervention(f"{engine}.access.user.create").user_state is None


def test_invalid_params_are_refused() -> None:
    item = get_intervention("mysql.access.user.password_expiry_set")
    with pytest.raises(InterventionError):
        render_sql(item, {"user": "a", "host": "%", "days": 0})
    with pytest.raises(InterventionError):
        render_sql(get_intervention("postgresql.access.user.create"), {"role": "a", "password": ""})


class _FakeSession:
    def __init__(self, rows: list[tuple[object, ...]]) -> None:
        self.rows = rows
        self.calls: list[tuple[str, tuple[object, ...]]] = []

    def fetch_all(self, sql: str, params: tuple[object, ...] = ()) -> list[tuple[object, ...]]:
        self.calls.append((sql, params))
        return self.rows


def test_open_sessions_skip_the_app_own_ones() -> None:
    fake = _FakeSession([(10, "psql idle"), (11, "dbcheckup active")])
    found = read_user_sessions(fake, "postgresql", "ana", {11})  # type: ignore[arg-type]
    assert found == [{"pid": 10, "detail": "psql idle"}]
    assert fake.calls[0][1] == ("ana",)
