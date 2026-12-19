"""Carregar o pacote de regras e escolher as regras da versão detectada (ADR-007).

- O pacote embutido (`builtin/`) é lido e validado na primeira vez que alguém pede regras.
- Um pacote inválido é recusado sem derrubar o app: o erro fica em `RulesCatalog.errors` e o
  app segue sem ele (a seleção responde `status: "unavailable"` se não sobrar nenhum).
- Para a versão detectada, `select()` usa a versão exata do manifesto ou, se não houver, a mais
  próxima (empate: a mais antiga, cujos recursos a mais nova costuma manter) e avisa por `status`.
"""

from __future__ import annotations

import hashlib
import json
import logging
import threading
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Literal, TypedDict

from dbcheckup.dbaccess import ServerVersion
from dbcheckup.paths import config_dir
from dbcheckup.rules.package import (
    InvalidPackageError,
    builtin_dir,
    parse_target,
    parse_version,
    read_package_dir,
    validate_package,
)

log = logging.getLogger(__name__)

Source = Literal["builtin", "imported"]
SelectionStatus = Literal["exact", "nearest", "unsupported", "unavailable"]


class PackageInfo(TypedDict):
    version: str
    released_at: str
    source: str
    sha256: str | None
    rule_count: int
    targets: list[dict[str, str]]


class PackageError(TypedDict):
    source: str
    errors: list[str]


class RulesSelection(TypedDict):
    """Qual parte do pacote a versão detectada usa.

    status: exact (versão exata), nearest (outra versão, a interface avisa), unsupported (o
    pacote não cobre esse banco) ou unavailable (nenhum pacote válido carregado).
    """

    package: str
    engine: str
    product: str
    detected: str
    target: str | None
    status: SelectionStatus
    package_version: str | None
    released_at: str | None
    rule_count: int


@dataclass(frozen=True)
class LoadedPackage:
    data: dict[str, Any]
    source: Source
    sha256: str | None = None

    @property
    def version(self) -> str:
        return str(self.data["manifest"]["version"])

    @property
    def released_at(self) -> str:
        return str(self.data["manifest"]["released_at"])

    @property
    def rules(self) -> list[dict[str, Any]]:
        rules: list[dict[str, Any]] = self.data["rules"]
        return rules

    @property
    def query_hints(self) -> list[dict[str, Any]]:
        """Dicas da aba Consultas; vazio quando o pacote não traz."""
        hints: list[dict[str, Any]] = self.data.get("query_hints", [])
        return hints

    def targets(self, engine: str) -> list[str]:
        return [t["version"] for t in self.data["manifest"]["targets"] if t["engine"] == engine]

    def info(self) -> PackageInfo:
        return {
            "version": self.version,
            "released_at": self.released_at,
            "source": self.source,
            "sha256": self.sha256,
            "rule_count": len(self.rules),
            "targets": [dict(t) for t in self.data["manifest"]["targets"]],
        }


def detected_target(version: ServerVersion) -> str:
    """PostgreSQL pela versão principal ("17"); MySQL por principal e menor ("8.4")."""
    if version.engine == "postgresql":
        return str(version.major)
    return f"{version.major}.{version.minor}"


def nearest_target(detected: str, available: list[str]) -> str | None:
    if not available:
        return None
    if detected in available:
        return detected
    wanted = parse_target(detected)

    def distance(candidate: str) -> tuple[int, int]:
        major, minor = parse_target(candidate)
        gap = abs((major - wanted[0]) * 1000 + (minor - wanted[1]))
        return gap, 0 if (major, minor) < wanted else 1  # empate: a mais antiga

    return min(available, key=distance)


def rule_applies(rule: dict[str, Any], engine: str, target: str) -> bool:
    if rule["engine"] != engine:
        return False
    value = parse_target(target)
    low = parse_target(rule["versions"]["min"])
    high = rule["versions"].get("max")
    return low <= value and (high is None or value <= parse_target(high))


@dataclass
class RulesCatalog:
    builtin: LoadedPackage | None = None
    imported: LoadedPackage | None = None
    errors: list[PackageError] = field(default_factory=list)

    @property
    def active(self) -> LoadedPackage | None:
        """O pacote em uso: o importado, se for mais novo que o embutido."""
        candidates = [p for p in (self.builtin, self.imported) if p is not None]
        if not candidates:
            return None
        return max(candidates, key=lambda p: (parse_version(p.version), p.source == "imported"))

    def select(self, version: ServerVersion) -> RulesSelection:
        detected = detected_target(version)
        package = self.active
        target = nearest_target(detected, package.targets(version.engine)) if package else None
        status: SelectionStatus
        if package is None:
            status = "unavailable"
        elif target is None:
            status = "unsupported"
        elif target == detected and version.product != "mariadb":
            status = "exact"
        else:
            status = "nearest"
        rules = self.rules_for(version.engine, target) if target else []
        return {
            "package": f"{version.engine}-{target or detected}",
            "engine": version.engine,
            "product": version.product,
            "detected": detected,
            "target": target,
            "status": status,
            "package_version": package.version if package else None,
            "released_at": package.released_at if package else None,
            "rule_count": len(rules),
        }

    def rules_for(self, engine: str, target: str) -> list[dict[str, Any]]:
        package = self.active
        if package is None:
            return []
        return [r for r in package.rules if rule_applies(r, engine, target)]


def load_package_file(path: Path, source: Source = "imported") -> LoadedPackage:
    """Lê e valida um pacote em arquivo único. Erro: `InvalidPackageError`."""
    try:
        data = path.read_bytes()
    except OSError as exc:
        raise InvalidPackageError([f"não foi possível ler o arquivo: {exc}"]) from None
    return load_package_bytes(data, source)


def load_package_bytes(data: bytes, source: Source = "imported") -> LoadedPackage:
    try:
        doc = json.loads(data.decode("utf-8-sig"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise InvalidPackageError([f"o arquivo não é um JSON válido: {exc}"]) from None
    package = validate_package(doc)
    return LoadedPackage(package, source, hashlib.sha256(data).hexdigest())


IMPORTED_FILE = "rules-package.json"
MAX_PACKAGE_BYTES = 20 * 1024 * 1024


def imported_path() -> Path:
    """Onde fica o pacote importado: pasta de dados do usuário, `rules/`."""
    return config_dir() / "rules" / IMPORTED_FILE


class PackageNotNewerError(Exception):
    """O update não é mais novo que o pacote em uso."""

    def __init__(self, offered: str, current: str) -> None:
        super().__init__(f"O pacote {offered} não é mais novo que o pacote em uso ({current}).")
        self.offered = offered
        self.current = current


def load_catalog(builtin: Path | None = None, imported: Path | None = None) -> RulesCatalog:
    """Carrega o pacote embutido e o importado. Nunca levanta exceção: erros vão para `errors`."""
    catalog = RulesCatalog()
    try:
        catalog.builtin = LoadedPackage(
            validate_package(read_package_dir(builtin or builtin_dir())), "builtin"
        )
    except (InvalidPackageError, OSError, ValueError) as exc:
        errors = exc.errors if isinstance(exc, InvalidPackageError) else [str(exc)]
        log.error("pacote de regras embutido recusado: %s", errors)
        catalog.errors.append({"source": "builtin", "errors": errors})
    path = imported or imported_path()
    if path.is_file():
        try:
            catalog.imported = load_package_file(path, "imported")
        except InvalidPackageError as exc:
            log.error("pacote de regras importado recusado: %s", exc.errors)
            catalog.errors.append({"source": "imported", "errors": exc.errors})
    return catalog


def import_package(data: bytes) -> LoadedPackage:
    """Valida o update baixado e, se for mais novo que o pacote em uso, passa a usá-lo.

    Erros: `InvalidPackageError` (formato) e `PackageNotNewerError` (mesma versão ou mais antiga).
    O arquivo vai para a pasta de dados do usuário; o catálogo é recarregado.
    """
    if len(data) > MAX_PACKAGE_BYTES:
        raise InvalidPackageError([f"arquivo grande demais (máximo {MAX_PACKAGE_BYTES} bytes)"])
    package = load_package_bytes(data, "imported")
    current = get_catalog().active
    if current is not None and parse_version(package.version) <= parse_version(current.version):
        raise PackageNotNewerError(package.version, current.version)
    target = imported_path()
    target.parent.mkdir(parents=True, exist_ok=True)
    temporary = target.with_suffix(".tmp")
    temporary.write_bytes(data)
    temporary.replace(target)  # troca atômica: nunca fica meio arquivo
    reset_catalog()
    log.info("pacote de regras %s importado (sha256 %s)", package.version, package.sha256)
    return package


_lock = threading.Lock()
_catalog: RulesCatalog | None = None


def get_catalog() -> RulesCatalog:
    global _catalog  # noqa: PLW0603
    with _lock:
        if _catalog is None:
            _catalog = load_catalog()
        return _catalog


def reset_catalog() -> None:
    """Esquece o catálogo carregado: a próxima chamada lê os pacotes de novo."""
    global _catalog  # noqa: PLW0603
    with _lock:
        _catalog = None


def select_rules(version: ServerVersion) -> RulesSelection:
    """Qual parte do pacote de regras a versão detectada usa."""
    return get_catalog().select(version)
