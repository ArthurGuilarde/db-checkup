"""Cadastro de conexões com senha no cofre. O cofre é o MemoryKeyring do conftest."""

from pathlib import Path
from typing import Any

import keyring.backends.fail
import pytest

from conftest import MemoryKeyring
from dbcheckup.bridge import BridgeApi
from dbcheckup.connections import (
    SERVICE,
    ConnectionNotFoundError,
    ConnectionStore,
    DuplicateConnectionNameError,
    InvalidConnectionError,
    SecretStore,
)
from dbcheckup.storage import DB_FILE_NAME, get_database

PASSWORD = "s3nha-Secreta!"

FORM: dict[str, Any] = {
    "name": "Local PG",
    "engine": "postgresql",
    "host": "localhost",
    "port": 55432,
    "username": "dbcheckup",
    "database": "shop",
}


@pytest.fixture
def store() -> ConnectionStore:
    return ConnectionStore(get_database(), SecretStore())


def test_create_list_get(store: ConnectionStore, memory_keyring: MemoryKeyring) -> None:
    created = store.create(FORM, PASSWORD)
    assert created["name"] == "Local PG"
    assert created["safe_mode"] is True
    assert created["password_saved"] is True
    key = f"connection-{created['id']}"
    assert memory_keyring.passwords == {(f"{SERVICE}/{key}", key): PASSWORD}
    assert store.all() == [created]
    assert store.get(created["id"]) == created
    assert store.password(created["id"]) == PASSWORD


def test_default_port_and_trimmed_fields(store: ConnectionStore) -> None:
    created = store.create({**FORM, "engine": "mysql", "port": "", "name": "  My  "})
    assert created["port"] == 3306
    assert created["name"] == "My"
    assert created["password_saved"] is False


@pytest.mark.parametrize(
    ("change", "field"),
    [
        ({"name": ""}, "name"),
        ({"engine": "oracle"}, "engine"),
        ({"host": "  "}, "host"),
        ({"port": "abc"}, "port"),
        ({"port": 0}, "port"),
        ({"port": 70000}, "port"),
        ({"username": None}, "username"),
        ({"database": 5}, "database"),
        ({"database": "  "}, "database"),
    ],
)
def test_invalid_fields_point_to_the_field(
    store: ConnectionStore, change: dict[str, Any], field: str
) -> None:
    with pytest.raises(InvalidConnectionError) as info:
        store.create({**FORM, **change})
    assert info.value.field == field


def test_database_is_optional_only_on_mysql(store: ConnectionStore) -> None:
    created = store.create({**FORM, "engine": "mysql", "database": ""})
    assert created["database"] == ""
    with pytest.raises(InvalidConnectionError) as info:
        store.create({**FORM, "name": "PG sem banco", "database": ""})
    assert info.value.field == "database"


def test_duplicate_name_is_refused(store: ConnectionStore) -> None:
    store.create(FORM)
    with pytest.raises(DuplicateConnectionNameError):
        store.create({**FORM, "name": "local pg"})


def test_update_keeps_or_replaces_or_removes_password(store: ConnectionStore) -> None:
    created = store.create(FORM, PASSWORD)
    cid = created["id"]
    updated = store.update(cid, {**FORM, "name": "Renamed"})
    assert updated["name"] == "Renamed"
    assert store.password(cid) == PASSWORD  # senha None = mantém
    store.update(cid, FORM, "nova")
    assert store.password(cid) == "nova"
    removed = store.update(cid, FORM, save_password=False)
    assert removed["password_saved"] is False
    assert store.password(cid) is None


def test_changing_the_server_clears_the_detected_version(store: ConnectionStore) -> None:
    cid = store.create(FORM)["id"]
    store.record_server_version(cid, "17.12")
    assert store.update(cid, {**FORM, "name": "x"})["server_version"] == "17.12"
    assert store.update(cid, {**FORM, "port": 5432})["server_version"] is None


def test_delete_removes_the_password_from_the_vault(
    store: ConnectionStore, memory_keyring: MemoryKeyring
) -> None:
    cid = store.create(FORM, PASSWORD)["id"]
    store.delete(cid)
    assert memory_keyring.passwords == {}
    assert store.all() == []
    with pytest.raises(ConnectionNotFoundError):
        store.delete(cid)


def test_password_never_reaches_the_local_database(
    store: ConnectionStore, isolated_config: Path, caplog: pytest.LogCaptureFixture
) -> None:
    caplog.set_level("DEBUG")
    cid = store.create(FORM, PASSWORD)["id"]
    store.update(cid, FORM, PASSWORD + "2")
    get_database().close()
    raw = (isolated_config / DB_FILE_NAME).read_bytes()
    assert PASSWORD.encode() not in raw
    assert PASSWORD not in caplog.text


def test_without_a_vault_nothing_is_saved() -> None:
    store = ConnectionStore(get_database(), SecretStore(keyring.backends.fail.Keyring()))  # type: ignore[no-untyped-call]
    assert store.secrets.available() is False
    created = store.create(FORM, PASSWORD)
    assert created["password_saved"] is False
    assert store.password(created["id"]) is None
    store.delete(created["id"])  # sem erro


def test_bridge_crud() -> None:
    api = BridgeApi()
    assert api.call("connections.list") == {"ok": True, "result": []}
    created = api.call("connections.create", {"connection": FORM, "password": PASSWORD})
    assert created["ok"] is True
    cid = created["result"]["id"]
    assert "password" not in created["result"]
    listed = api.call("connections.list")["result"]
    assert [c["id"] for c in listed] == [cid]
    updated = api.call("connections.update", {"id": cid, "connection": {**FORM, "port": 5432}})
    assert updated["result"]["port"] == 5432
    assert api.call("connections.delete", {"id": cid}) == {"ok": True, "result": None}
    missing = api.call("connections.get", {"id": cid})
    assert missing["error"]["code"] == "connection_not_found"


def test_bridge_validation_error_names_the_field() -> None:
    res = BridgeApi().call("connections.create", {"connection": {**FORM, "host": ""}})
    assert res["ok"] is False
    assert res["error"]["code"] == "invalid_connection"
    assert res["error"]["details"] == {"field": "host"}


def test_bridge_rejects_non_object_form() -> None:
    res = BridgeApi().call("connections.create", {"connection": "x"})
    assert res["error"]["code"] == "invalid_params"


def test_vault_status() -> None:
    res = BridgeApi().call("vault.status")["result"]
    assert res["available"] is True
    assert res["backend"].endswith("MemoryKeyring")


def test_edit_password_replaces_vault_entry(
    store: ConnectionStore, memory_keyring: MemoryKeyring
) -> None:
    """editar a senha troca a entrada do cofre, sem deixar a velha para trás."""
    first = store.create(FORM, PASSWORD)
    other = store.create({**FORM, "name": "Outra"}, "outra")
    store.update(first["id"], FORM, "nova-senha")
    store.update(first["id"], FORM, "mais-nova")
    assert store.password(first["id"]) == "mais-nova"
    assert store.password(other["id"]) == "outra"
    assert sorted(memory_keyring.passwords.values()) == ["mais-nova", "outra"]


def test_legacy_vault_entry_is_migrated(
    store: ConnectionStore, memory_keyring: MemoryKeyring
) -> None:
    """senha guardada no formato antigo (serviço único) continua valendo e é migrada."""
    created = store.create(FORM, None)
    key = f"connection-{created['id']}"
    memory_keyring.passwords[(SERVICE, key)] = "antiga"
    assert store.password(created["id"]) == "antiga"
    assert memory_keyring.passwords == {(f"{SERVICE}/{key}", key): "antiga"}
    store.delete(created["id"])
    assert memory_keyring.passwords == {}
