"""Formato do pacote de regras: schema, conferências extras e o pacote embutido."""

from __future__ import annotations

import copy
import json
from pathlib import Path
from typing import Any

import pytest

from dbcheckup.rules.package import (
    InvalidPackageError,
    builtin_dir,
    load_schema,
    parse_target,
    parse_version,
    read_package_dir,
    validate_package,
)

ROOT = Path(__file__).resolve().parent.parent


@pytest.fixture
def package() -> dict[str, Any]:
    return read_package_dir(builtin_dir())


def errors_of(doc: Any) -> list[str]:
    with pytest.raises(InvalidPackageError) as info:
        validate_package(doc)
    return info.value.errors


def test_builtin_package_is_valid(package: dict[str, Any]) -> None:
    assert validate_package(package) is package
    engines = {rule["engine"] for rule in package["rules"]}
    assert engines == {"postgresql", "mysql"}


def test_builtin_covers_pg17_and_mysql84(package: dict[str, Any]) -> None:
    targets = {(t["engine"], t["version"]) for t in package["manifest"]["targets"]}
    assert targets == {("postgresql", "17"), ("mysql", "8.4")}


def test_every_rule_has_both_languages_and_official_docs(package: dict[str, Any]) -> None:
    official = ("https://www.postgresql.org/docs/", "https://dev.mysql.com/doc/")
    for rule in package["rules"]:
        for field in ("title", "explanation", "suggestion"):
            assert rule[field]["pt"] != rule[field]["en"], (rule["id"], field)
        assert all(d["url"].startswith(official) for d in rule["docs"]), rule["id"]


def test_schema_is_valid_draft_2020_12() -> None:
    from jsonschema import Draft202012Validator  # noqa: PLC0415

    Draft202012Validator.check_schema(load_schema())


def test_schema_file_is_the_documented_one() -> None:
    doc = (ROOT / "docs" / "rules" / "README.md").read_text("utf-8")
    assert "rules-package.schema.json" in doc


@pytest.mark.parametrize(
    ("mutate", "expected"),
    [
        (lambda p: p["rules"][0].pop("docs"), "'docs' is a required property"),
        (lambda p: p["rules"][0]["title"].pop("en"), "'en' is a required property"),
        (lambda p: p["rules"][0]["query"].update(sql="DELETE FROM t"), "does not match"),
        (lambda p: p["rules"][0].update(severity="urgent"), "is not one of"),
        (lambda p: p["manifest"].update(version="1.0"), "does not match"),
        (lambda p: p["manifest"].update(format=2), "1 was expected"),
        (lambda p: p["rules"][0]["docs"][0].update(url="http://x"), "does not match"),
        (
            lambda p: p["rules"][0]["finding"].update(
                conditions=[{"column": "estimated_rows", "op": "gt"}]
            ),
            "'value' is a required property",
        ),
        (
            lambda p: p["rules"][0]["finding"].update(
                conditions=[{"column": "estimated_rows", "op": "in", "value": 3}]
            ),
            "is not of type 'array'",
        ),
    ],
)
def test_schema_rejects(package: dict[str, Any], mutate: Any, expected: str) -> None:
    mutate(package)
    assert any(expected in e for e in errors_of(package))


def test_rejects_duplicate_ids(package: dict[str, Any]) -> None:
    package["rules"].append(copy.deepcopy(package["rules"][0]))
    assert any("id repetido" in e for e in errors_of(package))


def test_rejects_unknown_column_in_texts(package: dict[str, Any]) -> None:
    package["rules"][0]["explanation"]["pt"] += " {nope}"
    assert any("coluna nope" in e for e in errors_of(package))


def test_rejects_ident_placeholder_in_texts(package: dict[str, Any]) -> None:
    package["rules"][0]["suggestion"]["en"] += " {table_name:ident}"
    assert any("não aceita" in e for e in errors_of(package))


def test_rejects_rule_outside_manifest_targets(package: dict[str, Any]) -> None:
    package["rules"][0]["versions"] = {"min": "18"}
    assert any("targets" in e for e in errors_of(package))


def test_rejects_inverted_range(package: dict[str, Any]) -> None:
    package["rules"][0]["versions"] = {"min": "17", "max": "16"}
    assert any("menor que" in e for e in errors_of(package))


def test_rejects_id_of_other_engine(package: dict[str, Any]) -> None:
    rule = next(r for r in package["rules"] if r["engine"] == "postgresql")
    rule["id"] = "mysql.tables.other"
    assert any("começar pelo banco" in e for e in errors_of(package))


def test_dir_requires_file_name_equal_to_id(tmp_path: Path, package: dict[str, Any]) -> None:
    (tmp_path / "rules").mkdir()
    (tmp_path / "manifest.json").write_text(json.dumps(package["manifest"]), "utf-8")
    (tmp_path / "rules" / "other.json").write_text(json.dumps(package["rules"][0]), "utf-8")
    with pytest.raises(InvalidPackageError, match="nome do arquivo"):
        read_package_dir(tmp_path)


def test_version_parsers() -> None:
    assert parse_target("17") == (17, 0)
    assert parse_target("8.4") == (8, 4)
    assert parse_version("1.10.0") > parse_version("1.9.3")


def test_pack_script_writes_bundle_with_hash(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    import runpy  # noqa: PLC0415

    module = runpy.run_path(str(ROOT / "scripts" / "pack_rules.py"))
    out = tmp_path / "bundle.json"
    assert module["main"]([str(builtin_dir()), str(out)]) == 0
    validate_package(json.loads(out.read_text("utf-8")))
    assert "SHA-256" in capsys.readouterr().out
