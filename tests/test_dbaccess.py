"""Camada de acesso sem servidor: versões, escolha de regras e comandos da ponte."""

from typing import Any

import psycopg
import pymysql.err
import pytest

from dbcheckup.bridge import BridgeApi
from dbcheckup.dbaccess import (
    ConnectionParams,
    DbAccessError,
    ErrorKind,
    ServerVersion,
    parse_mysql_version,
    parse_postgres_version,
)
from dbcheckup.dbaccess import mysql as mysql_access
from dbcheckup.dbaccess import postgres as pg_access
from dbcheckup.rules import select_rules

FORM: dict[str, Any] = {
    "name": "Local PG",
    "engine": "postgresql",
    "host": "localhost",
    "port": 5432,
    "username": "postgres",
    "database": "postgres",
}


@pytest.mark.parametrize(
    ("num", "expected"),
    [(170012, "17.12"), (170000, "17.0"), (160004, "16.4"), (90624, "9.6.24")],
)
def test_postgres_version(num: int, expected: str) -> None:
    version = parse_postgres_version(num, "PostgreSQL ...")
    assert version.version == expected
    assert version.display == f"PostgreSQL {expected}"


@pytest.mark.parametrize(
    ("raw", "product", "expected"),
    [
        ("8.4.13", "mysql", "8.4.13"),
        ("8.0.40-0ubuntu0.22.04.1", "mysql", "8.0.40"),
        ("9.1.0-commercial", "mysql", "9.1.0"),
        ("10.11.6-MariaDB-0+deb12u1", "mariadb", "10.11.6"),
        ("5.7", "mysql", "5.7"),
    ],
)
def test_mysql_version(raw: str, product: str, expected: str) -> None:
    version = parse_mysql_version(raw)
    assert (version.product, version.version, version.raw) == (product, expected, raw)


def test_mysql_version_garbage() -> None:
    with pytest.raises(ValueError, match="não reconhecida"):
        parse_mysql_version("abc")


def test_password_is_not_in_repr() -> None:
    params = ConnectionParams("postgresql", "h", 5432, "u", "segredo")
    assert "segredo" not in repr(params)


@pytest.mark.parametrize(
    ("version", "package", "status"),
    [
        (parse_postgres_version(170012), "postgresql-17", "exact"),
        (parse_postgres_version(160004), "postgresql-16", "exact"),
        (parse_postgres_version(140010), "postgresql-15", "nearest"),
        (parse_mysql_version("8.4.13"), "mysql-8.4", "exact"),
        (parse_mysql_version("8.0.40"), "mysql-8.0", "exact"),
        # MariaDB nunca é exato; 10.11 fica numericamente mais perto do 9.7 que do 8.4
        (parse_mysql_version("10.11.6-MariaDB"), "mysql-9.7", "nearest"),
    ],
)
def test_select_rules(version: ServerVersion, package: str, status: str) -> None:
    selection = select_rules(version)
    assert (selection["package"], selection["status"]) == (package, status)


@pytest.mark.parametrize(
    ("exc", "kind"),
    [
        (psycopg.OperationalError("connection refused"), ErrorKind.HOST_UNREACHABLE),
        (
            psycopg.OperationalError('could not translate host name "x" to address'),
            ErrorKind.HOST_UNREACHABLE,
        ),
        (
            psycopg.OperationalError(
                "failed to resolve host 'srv.invalid': [Errno 11001] getaddrinfo failed"
            ),
            ErrorKind.HOST_UNREACHABLE,
        ),
        (psycopg.OperationalError("timeout expired"), ErrorKind.TIMEOUT),
        (
            psycopg.OperationalError('password authentication failed for user "u"'),
            ErrorKind.AUTH_FAILED,
        ),
        (psycopg.OperationalError('database "x" does not exist'), ErrorKind.DATABASE_NOT_FOUND),
        (psycopg.OperationalError("SSL weirdness"), ErrorKind.CONNECTION_FAILED),
    ],
)
def test_postgres_error_classification(exc: psycopg.Error, kind: str) -> None:
    assert pg_access._classify(exc).kind == kind


@pytest.mark.parametrize(
    ("args", "kind"),
    [
        ((1045, "Access denied"), ErrorKind.AUTH_FAILED),
        ((1049, "Unknown database 'x'"), ErrorKind.DATABASE_NOT_FOUND),
        ((1044, "Access denied for user to database 'x'"), ErrorKind.DATABASE_NOT_FOUND),
        ((2003, "Can't connect"), ErrorKind.HOST_UNREACHABLE),
        ((2013, "Lost connection during query (timed out)"), ErrorKind.TIMEOUT),
        ((3024, "Query execution was interrupted"), ErrorKind.TIMEOUT),
        ((1234, "other"), ErrorKind.CONNECTION_FAILED),
    ],
)
def test_mysql_error_classification(args: tuple[Any, ...], kind: str) -> None:
    assert mysql_access._classify(pymysql.err.OperationalError(*args)).kind == kind


def test_postgres_prerequisite_state_is_a_query_failure_not_a_connection_one() -> None:
    """pg_stat_statements fora do shared_preload_libraries não é 'não foi possível conectar'."""
    exc = psycopg.errors.ObjectNotInPrerequisiteState(
        "pg_stat_statements must be loaded via shared_preload_libraries"
    )
    assert pg_access._classify_query(exc).kind == ErrorKind.QUERY_FAILED


def test_error_keeps_simple_message_and_driver_detail() -> None:
    err = DbAccessError(ErrorKind.AUTH_FAILED, "FATAL: password authentication failed")
    assert "senha" in err.message
    assert err.detail.startswith("FATAL")


class FakeProbe:
    def __init__(self, result: ServerVersion | DbAccessError) -> None:
        self.result = result
        self.calls: list[ConnectionParams] = []

    def __call__(self, params: ConnectionParams) -> ServerVersion:
        self.calls.append(params)
        if isinstance(self.result, DbAccessError):
            raise self.result
        return self.result


@pytest.fixture
def fake_probe(monkeypatch: pytest.MonkeyPatch) -> FakeProbe:
    fake = FakeProbe(parse_postgres_version(170012, "PostgreSQL 17.12"))
    monkeypatch.setattr("dbcheckup.bridge.commands.probe", fake)
    return fake


def test_bridge_test_with_form_values(fake_probe: FakeProbe) -> None:
    res = BridgeApi().call("connections.test", {"connection": FORM, "password": "x"})
    assert res["ok"] is True
    assert res["result"]["version"]["version"] == "17.12"
    assert res["result"]["rules"]["package"] == "postgresql-17"
    assert fake_probe.calls[0].password == "x"
    assert fake_probe.calls[0].port == 5432


def test_bridge_test_uses_vault_password_of_saved_connection(fake_probe: FakeProbe) -> None:
    api = BridgeApi()
    cid = api.call("connections.create", {"connection": FORM, "password": "cofre"})["result"]["id"]
    api.call("connections.test", {"connection": FORM, "id": cid})
    assert fake_probe.calls[-1].password == "cofre"


def test_bridge_test_error_is_explained(fake_probe: FakeProbe) -> None:
    fake_probe.result = DbAccessError(ErrorKind.AUTH_FAILED, "FATAL: password authentication")
    res = BridgeApi().call("connections.test", {"connection": FORM, "password": "x"})
    assert res["ok"] is False
    assert res["error"]["code"] == "auth_failed"
    assert res["error"]["details"] == {"detail": "FATAL: password authentication"}


def test_bridge_open_records_version(fake_probe: FakeProbe) -> None:
    api = BridgeApi()
    cid = api.call("connections.create", {"connection": FORM, "password": "p"})["result"]["id"]
    res = api.call("connections.open", {"id": cid})
    assert res["ok"] is True
    assert res["result"]["connection"]["server_version"] == "17.12"
    assert res["result"]["connection"]["version_checked_at"]
    assert res["result"]["rules"]["status"] == "exact"
    assert api.call("connections.get", {"id": cid})["result"]["server_version"] == "17.12"


def test_bridge_open_without_saved_password_asks_for_it(fake_probe: FakeProbe) -> None:
    api = BridgeApi()
    cid = api.call("connections.create", {"connection": FORM})["result"]["id"]
    res = api.call("connections.open", {"id": cid})
    assert res["error"]["code"] == "password_required"
    assert fake_probe.calls == []
    ok = api.call("connections.open", {"id": cid, "password": "digitada"})
    assert ok["ok"] is True
    assert fake_probe.calls[-1].password == "digitada"
    # a senha digitada não é guardada
    assert api.call("connections.get", {"id": cid})["result"]["password_saved"] is False
