"""Importar o update de regras baixado do site."""

from __future__ import annotations

import base64
import copy
import hashlib
import json
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest

from dbcheckup.bridge.api import BridgeApi
from dbcheckup.dbaccess import parse_postgres_version
from dbcheckup.rules import (
    InvalidPackageError,
    PackageNotNewerError,
    get_catalog,
    import_package,
    imported_path,
    reset_catalog,
    select_rules,
)
from dbcheckup.rules.package import builtin_dir, read_package_dir

# versão do pacote embutido: os testes seguem ela, para não quebrar a cada versão nova das regras
BUILTIN = read_package_dir(builtin_dir())["manifest"]["version"]


@pytest.fixture(autouse=True)
def fresh_catalog() -> Iterator[None]:
    reset_catalog()
    yield
    reset_catalog()


def bundle(version: str = "1.9.0", released_at: str = "2027-01-10") -> dict[str, Any]:
    package = copy.deepcopy(read_package_dir(builtin_dir()))
    package["manifest"]["version"] = version
    package["manifest"]["released_at"] = released_at
    return package


def raw(package: dict[str, Any]) -> bytes:
    return json.dumps(package, ensure_ascii=False, indent=2).encode("utf-8")


def b64(data: bytes) -> str:
    return base64.b64encode(data).decode()


def test_newer_package_is_saved_and_used(isolated_config: Path) -> None:
    data = raw(bundle())
    loaded = import_package(data)
    assert loaded.version == "1.9.0"
    assert loaded.sha256 == hashlib.sha256(data).hexdigest()
    assert imported_path() == isolated_config / "rules" / "rules-package.json"
    assert imported_path().read_bytes() == data
    active = get_catalog().active
    assert active is not None
    assert (active.source, active.version) == ("imported", "1.9.0")
    assert select_rules(parse_postgres_version(170012))["package_version"] == "1.9.0"


def test_imported_package_survives_restart() -> None:
    import_package(raw(bundle()))
    reset_catalog()  # app reaberto
    active = get_catalog().active
    assert active is not None
    assert active.version == "1.9.0"


@pytest.mark.parametrize("version", [BUILTIN, "0.9.9"])
def test_same_or_older_is_refused(version: str) -> None:
    with pytest.raises(PackageNotNewerError) as info:
        import_package(raw(bundle(version)))
    assert (info.value.offered, info.value.current) == (version, BUILTIN)
    assert not imported_path().exists()


def test_invalid_is_refused_and_nothing_changes() -> None:
    broken = bundle()
    del broken["rules"][0]["docs"]
    with pytest.raises(InvalidPackageError):
        import_package(raw(broken))
    with pytest.raises(InvalidPackageError):
        import_package(b"\x00\x01 nada")
    assert not imported_path().exists()
    active = get_catalog().active
    assert active is not None
    assert active.source == "builtin"


def test_builtin_newer_than_imported_wins(monkeypatch: pytest.MonkeyPatch) -> None:
    import_package(raw(bundle("1.9.0")))
    newer_builtin = bundle("2.0.0")
    monkeypatch.setattr(
        "dbcheckup.rules.catalog.read_package_dir", lambda _path: copy.deepcopy(newer_builtin)
    )
    reset_catalog()
    active = get_catalog().active
    assert active is not None
    assert (active.source, active.version) == ("builtin", "2.0.0")


def test_corrupted_imported_file_falls_back_to_builtin() -> None:
    imported_path().parent.mkdir(parents=True)
    imported_path().write_text("{", "utf-8")
    catalog = get_catalog()
    assert catalog.active is not None
    assert catalog.active.source == "builtin"
    assert catalog.errors[0]["source"] == "imported"


def test_bridge_import_and_status() -> None:
    api = BridgeApi()
    data = raw(bundle())
    res = api.call("rules.import", {"content_base64": b64(data)})
    assert res["ok"] is True, res
    active = res["result"]["active"]
    assert (active["version"], active["released_at"], active["source"]) == (
        "1.9.0",
        "2027-01-10",
        "imported",
    )
    assert active["sha256"] == hashlib.sha256(data).hexdigest()
    assert res["result"]["builtin"]["version"] == BUILTIN


def test_bridge_import_errors_are_explained() -> None:
    api = BridgeApi()
    old = api.call("rules.import", {"content_base64": b64(raw(bundle(BUILTIN)))})
    assert old["error"]["code"] == "rules_package_not_newer"
    assert old["error"]["details"] == {"offered": BUILTIN, "current": BUILTIN}
    broken = bundle()
    broken["manifest"]["format"] = 9
    bad = api.call("rules.import", {"content_base64": b64(raw(broken))})
    assert bad["error"]["code"] == "invalid_rules_package"
    assert bad["error"]["details"]["errors"]
    garbage = api.call("rules.import", {"content_base64": "%%%"})
    assert garbage["error"]["code"] == "invalid_params"
