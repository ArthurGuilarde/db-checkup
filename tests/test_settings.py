import json
from pathlib import Path

import pytest

from dbcheckup.bridge import BridgeApi
from dbcheckup.settings import CONFIG_DIR_ENV, SettingsStore, config_dir
from dbcheckup.storage import get_database


def test_language_starts_unset() -> None:
    assert SettingsStore().get_language() is None


def test_language_is_saved_in_the_local_database() -> None:
    SettingsStore().set_language("en")
    assert SettingsStore().get_language() == "en"
    rows = get_database().query("SELECT value FROM preferences WHERE key = 'language'")
    assert json.loads(rows[0]["value"]) == "en"


def test_generic_preferences_keep_json_values() -> None:
    store = SettingsStore()
    store.set("sidebar", {"width": 280, "collapsed": False})
    store.set_language("pt")
    store.set_language("en")
    assert store.get("sidebar") == {"width": 280, "collapsed": False}
    assert store.get("missing", "default") == "default"
    assert store.get_language() == "en"


def test_rejects_unsupported_language() -> None:
    with pytest.raises(ValueError, match="não suportado"):
        SettingsStore().set_language("fr")


def test_invalid_stored_language_is_ignored() -> None:
    store = SettingsStore()
    store.set("language", "xx")
    assert store.get_language() is None


def test_legacy_settings_file_is_imported_once(isolated_config: Path) -> None:
    isolated_config.mkdir(parents=True)
    legacy = isolated_config / "settings.json"
    legacy.write_text('{"language": "en"}', encoding="utf-8")
    assert SettingsStore().get_language() == "en"
    assert not legacy.exists()
    assert (isolated_config / "settings.json.migrated").exists()
    SettingsStore().set_language("pt")
    assert SettingsStore().get_language() == "pt"


@pytest.mark.parametrize("content", ["{quebrado", "[1, 2]", '{"language": "xx"}'])
def test_corrupt_legacy_file_is_ignored(isolated_config: Path, content: str) -> None:
    isolated_config.mkdir(parents=True)
    (isolated_config / "settings.json").write_text(content, encoding="utf-8")
    assert SettingsStore().get_language() is None


def test_config_dir_env_override(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.setenv(CONFIG_DIR_ENV, str(tmp_path))
    assert config_dir() == tmp_path


def test_config_dir_default_per_platform(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.delenv(CONFIG_DIR_ENV)
    monkeypatch.setattr("sys.platform", "win32")
    monkeypatch.setenv("APPDATA", str(tmp_path))
    assert config_dir() == tmp_path / "DB-Checkup"
    monkeypatch.setattr("sys.platform", "linux")
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path))
    assert config_dir() == tmp_path / "dbcheckup"


def test_bridge_settings_commands() -> None:
    api = BridgeApi()
    first = api.call("settings.get")
    assert first == {"ok": True, "result": {"language": None, "supported_languages": ["pt", "en"]}}
    changed = api.call("settings.set_language", {"language": "en"})
    assert changed["ok"] is True
    assert changed["result"]["language"] == "en"
    assert api.call("settings.get")["result"]["language"] == "en"


def test_bridge_rejects_unsupported_language() -> None:
    response = BridgeApi().call("settings.set_language", {"language": "fr"})
    assert response["ok"] is False
    assert response["error"]["code"] == "unsupported_language"
