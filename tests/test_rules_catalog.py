"""Carregar o pacote e escolher a versão mais próxima."""

from __future__ import annotations

import copy
import json
import shutil
from collections.abc import Iterator
from pathlib import Path

import pytest

from dbcheckup.bridge.api import BridgeApi
from dbcheckup.dbaccess import parse_mysql_version, parse_postgres_version
from dbcheckup.rules import catalog as catalog_module
from dbcheckup.rules.catalog import (
    LoadedPackage,
    RulesCatalog,
    load_catalog,
    load_package_bytes,
    nearest_target,
    reset_catalog,
)
from dbcheckup.rules.package import InvalidPackageError, builtin_dir, read_package_dir

BUILTIN_VERSION = read_package_dir(builtin_dir())["manifest"]["version"]


@pytest.fixture(autouse=True)
def fresh_catalog() -> Iterator[None]:
    reset_catalog()
    yield
    reset_catalog()


def package_with_targets(*targets: tuple[str, str], version: str = "1.0.0") -> LoadedPackage:
    base = read_package_dir(builtin_dir())
    data = copy.deepcopy(base)
    data["manifest"]["version"] = version
    data["manifest"]["targets"] = [{"engine": e, "version": v} for e, v in targets]
    for rule in data["rules"]:
        rule["versions"] = {"min": "1"}
    return LoadedPackage(data, "builtin")


@pytest.mark.parametrize(
    ("detected", "available", "expected"),
    [
        ("17", ["17"], "17"),
        ("16", ["17"], "17"),
        ("18", ["15", "17"], "17"),
        ("16", ["15", "17"], "15"),  # empate: a mais antiga
        ("8.0", ["8.4"], "8.4"),
        ("8.3", ["8.0", "8.4"], "8.4"),
        ("9.1", ["8.0", "8.4", "9.0"], "9.0"),
        ("17", [], None),
    ],
)
def test_nearest_target(detected: str, available: list[str], expected: str | None) -> None:
    assert nearest_target(detected, available) == expected


def test_builtin_loads() -> None:
    catalog = load_catalog()
    assert catalog.errors == []
    assert catalog.active is catalog.builtin
    assert catalog.active is not None
    assert catalog.active.info()["source"] == "builtin"


def test_exact_selection_lists_rules() -> None:
    selection = load_catalog().select(parse_postgres_version(170012))
    assert selection["status"] == "exact"
    assert selection["target"] == "17"
    assert selection["package_version"] == BUILTIN_VERSION
    assert selection["rule_count"] >= 1


def test_nearest_selection_warns() -> None:
    catalog = RulesCatalog(builtin=package_with_targets(("postgresql", "15"), ("postgresql", "17")))
    selection = catalog.select(parse_postgres_version(180001))
    assert (selection["status"], selection["detected"], selection["target"]) == (
        "nearest",
        "18",
        "17",
    )
    assert selection["package"] == "postgresql-17"


def test_mariadb_is_never_exact() -> None:
    catalog = RulesCatalog(builtin=package_with_targets(("mysql", "10.11")))
    selection = catalog.select(parse_mysql_version("10.11.6-MariaDB"))
    assert selection["status"] == "nearest"
    assert selection["product"] == "mariadb"


def test_engine_not_covered_is_unsupported() -> None:
    catalog = RulesCatalog(builtin=package_with_targets(("postgresql", "17")))
    selection = catalog.select(parse_mysql_version("8.4.13"))
    assert (selection["status"], selection["rule_count"]) == ("unsupported", 0)


def test_rules_follow_their_version_range() -> None:
    catalog = load_catalog()
    ids = [r["id"] for r in catalog.rules_for("mysql", "8.4")]
    assert "mysql.tables.no_primary_key" in ids
    assert all(i.startswith("mysql.") for i in ids)
    assert catalog.rules_for("mysql", "9.0") == []


def test_newer_imported_package_wins() -> None:
    builtin = package_with_targets(("postgresql", "17"), version="1.0.0")
    imported = LoadedPackage(
        package_with_targets(("postgresql", "17"), version="1.1.0").data, "imported"
    )
    assert RulesCatalog(builtin, imported).active is imported
    older = LoadedPackage(
        package_with_targets(("postgresql", "17"), version="0.9.0").data, "imported"
    )
    assert RulesCatalog(builtin, older).active is builtin


def test_invalid_builtin_is_refused_without_crashing(tmp_path: Path) -> None:
    broken = tmp_path / "builtin"
    shutil.copytree(builtin_dir(), broken)
    manifest = json.loads((broken / "manifest.json").read_text("utf-8"))
    manifest["version"] = "um"
    (broken / "manifest.json").write_text(json.dumps(manifest), "utf-8")
    catalog = load_catalog(broken)
    assert catalog.active is None
    assert catalog.errors[0]["source"] == "builtin"
    selection = catalog.select(parse_postgres_version(170012))
    assert (selection["status"], selection["rule_count"]) == ("unavailable", 0)


def test_broken_json_is_refused(tmp_path: Path) -> None:
    broken = tmp_path / "builtin"
    shutil.copytree(builtin_dir(), broken)
    (broken / "manifest.json").write_text("{", "utf-8")
    assert load_catalog(broken).errors


def test_load_package_bytes_validates_and_hashes() -> None:
    data = json.dumps(read_package_dir(builtin_dir())).encode()
    loaded = load_package_bytes(data)
    assert loaded.source == "imported"
    assert loaded.sha256 is not None
    assert len(loaded.sha256) == 64
    with pytest.raises(InvalidPackageError, match="JSON"):
        load_package_bytes(b"not json")
    with pytest.raises(InvalidPackageError):
        load_package_bytes(b'{"manifest": {}}')


def test_bridge_rules_status() -> None:
    res = BridgeApi().call("rules.status", {})
    assert res["ok"] is True
    assert res["result"]["active"]["version"] == BUILTIN_VERSION
    assert res["result"]["imported"] is None
    assert res["result"]["errors"] == []


def test_bridge_survives_invalid_builtin(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.setattr(catalog_module, "builtin_dir", lambda: tmp_path)
    res = BridgeApi().call("rules.status", {})
    assert res["ok"] is True
    assert res["result"]["active"] is None
    assert res["result"]["errors"][0]["source"] == "builtin"


def test_bridge_rules_compare_lists_actions_per_engine_and_version() -> None:
    res = BridgeApi().call("rules.compare", {})
    assert res["ok"] is True
    data = res["result"]
    assert data["package_version"] == BUILTIN_VERSION
    assert {(s["engine"], s["target"]) for s in data["sides"]} == {
        ("postgresql", "17"),
        ("mysql", "8.0"),
        ("mysql", "8.4"),
    }
    actions = {a["id"]: a for a in data["actions"]}
    # a mesma ação nos dois bancos
    both = actions["clients.idle_in_transaction"]
    assert both["sides"]["postgresql-17"]["rule_id"] == "postgresql.clients.idle_in_transaction"
    assert both["sides"]["mysql-8.4"]["rule_id"] == "mysql.clients.idle_in_transaction"
    assert "SELECT" in both["sides"]["mysql-8.4"]["sql"]
    assert both["sides"]["mysql-8.4"]["suggestion"]["pt"]
    # ação que só existe num banco: o outro lado vem vazio
    only_pg = actions["indexes.fk_without_index"]
    assert only_pg["sides"]["postgresql-17"] is not None
    assert only_pg["sides"]["mysql-8.4"] is None
    # cada regra do pacote aparece em alguma ação
    ids = {e["rule_id"] for a in data["actions"] for e in a["sides"].values() if e}
    assert len(ids) == 28


def test_bridge_rules_compare_without_package(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.setattr(catalog_module, "builtin_dir", lambda: tmp_path)
    res = BridgeApi().call("rules.compare", {})
    assert res["ok"] is True
    assert res["result"] == {"package_version": None, "sides": [], "actions": []}
