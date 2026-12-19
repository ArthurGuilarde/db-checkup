"""Leitura de usuários e grupos com respostas simuladas dos dois bancos."""

from __future__ import annotations

import datetime as dt
from typing import Any

import pytest

from dbcheckup.access.roles import INACTIVE_MARK, read_access_roles
from dbcheckup.bridge.api import BridgeApi
from dbcheckup.dbaccess import (
    DbAccessError,
    ErrorKind,
    ServerVersion,
    parse_mysql_version,
    parse_postgres_version,
)
from dbcheckup.server import NotReadOnlyError

NOW = dt.datetime(2026, 12, 18, 12, 0, tzinfo=dt.UTC)


class FakeSession:
    def __init__(self, version: ServerVersion, answers: dict[str, Any]) -> None:
        self.version = version
        self.answers = answers
        self.read_only = True

    @property
    def server_version(self) -> ServerVersion:
        return self.version

    def fetch_all(self, sql: str, params: tuple[Any, ...] = ()) -> list[tuple[Any, ...]]:
        for needle, answer in self.answers.items():
            if needle in sql:
                if isinstance(answer, Exception):
                    raise answer
                return list(answer)
        raise AssertionError(sql)

    def close(self) -> None:
        pass


def _pg(roles: list[tuple[Any, ...]], edges: list[tuple[str, str]]) -> FakeSession:
    return FakeSession(
        parse_postgres_version(160004),
        {"FROM pg_catalog.pg_roles r": roles, "FROM pg_catalog.pg_auth_members": edges},
    )


PG_ROLES = [
    ("ana", True, False, None, False, ""),
    ("bia", True, True, "2027-01-01T00:00:00+00:00", False, ""),
    ("caio", True, False, "2020-01-01T00:00:00+00:00", True, ""),
    ("dora", False, False, None, False, f"ex-funcionária {INACTIVE_MARK}"),
    ("grupo_vendas", False, False, None, False, ""),
    ("grupo_marcado", False, False, None, False, INACTIVE_MARK),
    ("pg_monitor", False, False, None, False, ""),
]


def test_postgres_users_and_groups() -> None:
    """Login, inativo, validade, superusuário, grupos e membros."""
    session = _pg(
        PG_ROLES, [("grupo_vendas", "ana"), ("grupo_vendas", "bia"), ("grupo_marcado", "ana")]
    )
    info = read_access_roles(session, NOW)  # type: ignore[arg-type]
    users = {u["name"]: u for u in info["users"]}
    groups = {g["name"]: g for g in info["groups"]}
    assert set(users) == {"ana", "bia", "caio", "dora"}
    assert users["ana"]["can_login"]
    assert not users["ana"]["inactive"]
    assert users["ana"]["groups"] == ["grupo_marcado", "grupo_vendas"]
    assert users["ana"]["password"] == {"state": "no_expiry", "expires_at": None}
    assert users["bia"]["superuser"] is True
    assert users["bia"]["password"] == {"state": "valid", "expires_at": "2027-01-01T00:00:00+00:00"}
    assert users["caio"]["password"]["state"] == "expired"
    # NOLOGIN com a marca e sem membros é usuário inativo
    assert users["dora"]["inactive"] is True
    assert users["dora"]["can_login"] is False
    # NOLOGIN com membros (mesmo com a marca) ou sem a marca é grupo
    assert set(groups) == {"grupo_vendas", "grupo_marcado", "pg_monitor"}
    assert groups["grupo_vendas"]["members"] == ["ana", "bia"]
    assert groups["pg_monitor"]["system"] is True
    assert info["groups_available"] is True
    assert info["warnings"] == []


def test_postgres_permission_denied_is_a_warning() -> None:
    session = _pg([], [])
    session.answers["FROM pg_catalog.pg_roles r"] = DbAccessError(ErrorKind.PERMISSION_DENIED, "x")
    info = read_access_roles(session, NOW)  # type: ignore[arg-type]
    assert info["readable"] is False
    assert info["users"] == []
    assert info["groups"] == []
    assert info["warnings"][0]["code"] == "permission_denied"


def test_read_needs_read_only_session() -> None:
    session = _pg([], [])
    session.read_only = False
    with pytest.raises(NotReadOnlyError):
        read_access_roles(session)  # type: ignore[arg-type]


def _mysql(
    version: str, accounts: list[tuple[Any, ...]], edges: Any, default_days: int = 0
) -> FakeSession:
    return FakeSession(
        parse_mysql_version(version),
        {
            "FROM mysql.user": accounts,
            "FROM mysql.role_edges": edges,
            "default_password_lifetime": [(default_days,)],
        },
    )


MY_ACCOUNTS = [
    # User, Host, locked, expired, lifetime, last_changed, Super
    ("ana", "%", "N", "N", None, dt.datetime(2026, 12, 1), "N"),
    ("ana", "10.%", "N", "N", 30, dt.datetime(2026, 12, 1), "N"),
    ("beto", "%", "N", "Y", None, dt.datetime(2026, 1, 1), "Y"),
    ("caio", "%", "Y", "N", 0, dt.datetime(2026, 1, 1), "N"),
    ("leitura", "%", "Y", "N", None, dt.datetime(2026, 1, 1), "N"),
    ("vazio", "%", "Y", "N", None, dt.datetime(2026, 1, 1), "N"),
]


def test_mysql_users_groups_and_password_expiry() -> None:
    session = _mysql("8.0.42", MY_ACCOUNTS, [("leitura", "%", "ana", "%")], default_days=90)
    info = read_access_roles(session, NOW)  # type: ignore[arg-type]
    users = {(u["name"], u["host"]): u for u in info["users"]}
    assert ("leitura", "%") not in users
    assert [g["name"] for g in info["groups"]] == ["leitura"]
    assert info["groups"][0]["members"] == ["ana"]
    assert users[("ana", "%")]["groups"] == ["leitura"]
    # sem valor próprio: vale o padrão do servidor (90 dias), contado da última troca
    assert users[("ana", "%")]["password"] == {
        "state": "valid",
        "expires_at": "2027-03-01T00:00:00+00:00",
    }
    # valor próprio de 30 dias: venceu em 31/12 (ainda não: NOW é 18/12)
    assert users[("ana", "10.%")]["password"]["expires_at"] == "2026-12-31T00:00:00+00:00"
    assert users[("beto", "%")]["password"]["state"] == "expired"  # password_expired = 'Y'
    assert users[("beto", "%")]["superuser"] is True
    # conta bloqueada que não é role: usuário inativo; lifetime 0 = nunca vence
    assert users[("caio", "%")]["inactive"] is True
    assert users[("caio", "%")]["can_login"] is False
    assert users[("caio", "%")]["password"]["state"] == "no_expiry"
    # sem role_edges, a conta bloqueada é usuário inativo (grupo sem membros não se distingue)
    assert users[("vazio", "%")]["inactive"] is True


def test_mysql_password_expired_by_lifetime() -> None:
    """Data de expiração calculada e já passada."""
    accounts = [("old", "%", "N", "N", 10, dt.datetime(2026, 12, 1), "N")]
    info = read_access_roles(_mysql("8.4.13", accounts, []), NOW)  # type: ignore[arg-type]
    assert info["users"][0]["password"] == {
        "state": "expired",
        "expires_at": "2026-12-11T00:00:00+00:00",
    }


def test_mysql_57_has_no_groups_and_no_error() -> None:
    """5.7 sem grupos, com aviso e sem erro (nem lê role_edges)."""
    session = _mysql("5.7.44", MY_ACCOUNTS, AssertionError("não deve ler role_edges"))
    info = read_access_roles(session, NOW)  # type: ignore[arg-type]
    assert info["groups"] == []
    assert info["groups_available"] is False
    assert [w["code"] for w in info["warnings"]] == ["groups_unavailable"]
    assert len(info["users"]) == len(MY_ACCOUNTS)


def test_mysql_permission_denied_is_a_warning() -> None:
    denied = DbAccessError(ErrorKind.PERMISSION_DENIED, "negado")
    info = read_access_roles(_mysql("8.0.42", denied, []), NOW)  # type: ignore[arg-type]
    assert info["readable"] is False
    assert info["users"] == []
    assert info["warnings"][0]["code"] == "permission_denied"
    partial = _mysql("8.0.42", MY_ACCOUNTS, denied)
    info = read_access_roles(partial, NOW)  # type: ignore[arg-type]
    assert info["readable"] is True
    assert info["groups"] == []
    assert [w["code"] for w in info["warnings"]] == ["groups_unreadable"]


def test_bridge_command_access_roles(monkeypatch: pytest.MonkeyPatch) -> None:
    """O comando `access.roles` da ponte."""
    session = _pg(PG_ROLES, [("grupo_vendas", "ana")])
    monkeypatch.setattr("dbcheckup.bridge.commands.open_session", lambda _p: session)
    api = BridgeApi()
    form = {
        "name": "X",
        "engine": "postgresql",
        "host": "h",
        "port": 1,
        "username": "u",
        "database": "shop",
    }
    cid = int(api.call("connections.create", {"connection": form, "password": "p"})["result"]["id"])
    res = api.call("access.roles", {"id": cid})
    assert res["ok"] is True, res
    assert {u["name"] for u in res["result"]["users"]} >= {"ana", "dora"}
    assert res["result"]["groups"][0]["name"] in {"grupo_marcado", "grupo_vendas", "pg_monitor"}


def test_mysql_new_role_without_members_is_a_group() -> None:
    """Role recém-criada (bloqueada, senha vencida, sem credencial)
    é grupo mesmo sem membros; usuário inativado, que guarda a credencial, continua usuário."""
    changed = dt.datetime(2026, 1, 1)
    accounts = [
        ("novo_grupo", "%", "Y", "Y", None, changed, "N", ""),
        ("inativo", "%", "Y", "N", None, changed, "N", "$A$005$hash"),
        ("inativo_vencido", "%", "Y", "Y", None, changed, "N", "$A$005$hash"),
    ]
    info = read_access_roles(_mysql("8.4.13", accounts, []), NOW)  # type: ignore[arg-type]
    assert [g["name"] for g in info["groups"]] == ["novo_grupo"]
    assert sorted(u["name"] for u in info["users"]) == ["inativo", "inativo_vencido"]
