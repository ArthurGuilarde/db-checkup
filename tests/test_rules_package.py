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


def test_builtin_covers_all_supported_targets(package: dict[str, Any]) -> None:
    """PostgreSQL 15 a 19 e MySQL 8.0, 8.4, 9.7 e 26.10."""
    targets = {(t["engine"], t["version"]) for t in package["manifest"]["targets"]}
    assert targets == {
        *(("postgresql", v) for v in ("15", "16", "17", "18", "19")),
        *(("mysql", v) for v in ("8.0", "8.4", "9.7", "26.10")),
    }


def test_every_rule_applies_to_every_target_of_its_engine(package: dict[str, Any]) -> None:
    """Toda regra do pacote vale em todas as versões do seu banco."""
    from dbcheckup.rules.catalog import rule_applies  # noqa: PLC0415

    for t in package["manifest"]["targets"]:
        for rule in package["rules"]:
            if rule["engine"] == t["engine"]:
                assert rule_applies(rule, t["engine"], t["version"]), (rule["id"], t["version"])


def test_parse_target_handles_calendar_versions() -> None:
    """26.10 > 9.7 > 8.4 > 8.0, comparando principal e depois menor."""
    assert parse_target("26.10") == (26, 10)
    assert parse_target("26.10") > parse_target("9.7") > parse_target("8.4") > parse_target("8.0")
    assert parse_target("26.10") > parse_target("26.7")  # 10 > 7 como número, não como texto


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
    package["rules"][0]["versions"] = {"min": "27"}  # acima de PostgreSQL 19 e MySQL 26.10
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


# --- limites (params) -----------------------------------------------------------------------------


def with_param(package: dict[str, Any]) -> dict[str, Any]:
    """Primeira regra do pacote embutido que usa um limite, com o que for preciso para mexer."""
    return next(r for r in package["rules"] if r.get("params"))


def test_builtin_rules_declare_every_limit_they_use(package: dict[str, Any]) -> None:
    validate_package(package)
    assert any(r.get("params") for r in package["rules"])


def test_rejects_undeclared_unused_and_out_of_range_params(package: dict[str, Any]) -> None:
    rule = with_param(package)
    declared = rule["params"][0]
    rule["params"].remove(declared)
    assert any("não declara em params" in e for e in errors_of(package))
    rule["params"].append(declared)
    rule["params"].append({**declared, "id": "sobrando", "default": 1})
    assert any("nenhuma condição o usa" in e for e in errors_of(package))
    rule["params"].pop()
    declared["default"] = declared["max"] + 1
    assert any("fora de min e max" in e for e in errors_of(package))


def test_rejects_same_limit_declared_differently_in_two_rules(package: dict[str, Any]) -> None:
    shared = [
        r
        for r in package["rules"]
        if any(p["id"] == "large_table_rows" for p in r.get("params", []))
    ]
    assert len(shared) >= 2
    shared[1]["params"][0]["default"] = 5
    assert any("declarado diferente" in e for e in errors_of(package))


def test_condition_needs_exactly_one_of_value_and_param(package: dict[str, Any]) -> None:
    rule = with_param(package)
    condition = next(
        c
        for c in rule["finding"].get("conditions", [])
        + [c for s in rule.get("severity_rules", []) for c in s["conditions"]]
        if "param" in c
    )
    condition["value"] = 1
    assert errors_of(package)
    del condition["param"]
    assert any("não declara" in e or "nenhuma" in e for e in errors_of(package))
