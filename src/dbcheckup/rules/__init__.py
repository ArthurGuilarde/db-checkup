"""Pacote de regras de diagnóstico (ADR-007).

- `package`: formato (schema), leitura e validação de um pacote.
- `catalog`: carrega o pacote em uso e escolhe as regras da versão detectada; importa o
  update baixado do site.
"""

from __future__ import annotations

from dbcheckup.rules.catalog import (
    LoadedPackage,
    PackageError,
    PackageInfo,
    PackageNotNewerError,
    RulesCatalog,
    RulesSelection,
    get_catalog,
    import_package,
    imported_path,
    load_catalog,
    reset_catalog,
    rule_applies,
    select_rules,
)
from dbcheckup.rules.package import InvalidPackageError

__all__ = [
    "InvalidPackageError",
    "LoadedPackage",
    "PackageError",
    "PackageInfo",
    "PackageNotNewerError",
    "RulesCatalog",
    "RulesSelection",
    "get_catalog",
    "import_package",
    "imported_path",
    "load_catalog",
    "reset_catalog",
    "rule_applies",
    "select_rules",
]
