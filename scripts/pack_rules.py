"""Gera o arquivo único do pacote de regras (o update baixado do site) a partir de uma pasta.

Uso (na raiz do repositório):
    uv run python scripts/pack_rules.py                     # pacote embutido -> dist/
    uv run python scripts/pack_rules.py <pasta> [<saída>]

A pasta segue o formato do pacote embutido (manifest.json + rules/<id>.json). O pacote é
validado antes de ser gravado; o SHA-256 impresso é o que se publica ao lado do download
 (ADR-007) para o usuário conferir a origem. Formato em docs/rules/README.md.
"""

from __future__ import annotations

import hashlib
import json
import sys
from pathlib import Path

from dbcheckup.rules.package import (
    InvalidPackageError,
    builtin_dir,
    read_package_dir,
    validate_package,
)

ROOT = Path(__file__).resolve().parent.parent


def main(argv: list[str]) -> int:
    source = Path(argv[0]) if argv else builtin_dir()
    try:
        package = validate_package(read_package_dir(source))
    except InvalidPackageError as exc:
        print("Pacote inválido:\n- " + "\n- ".join(exc.errors), file=sys.stderr)
        return 1
    version = package["manifest"]["version"]
    out = Path(argv[1]) if len(argv) > 1 else ROOT / "dist" / f"dbcheckup-rules-{version}.json"
    out.parent.mkdir(parents=True, exist_ok=True)
    data = (json.dumps(package, ensure_ascii=False, indent=2) + "\n").encode("utf-8")
    out.write_bytes(data)
    print(f"{out}\nversão {version}, {len(package['rules'])} regras")
    print(f"SHA-256 {hashlib.sha256(data).hexdigest()}")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
