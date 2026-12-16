"""Ponto de entrada: `python -m dbcheckup`, o comando `dbcheckup` ou o executável portátil."""

import argparse
import json
import sys
from collections.abc import Callable, Sequence

from dbcheckup import APP_NAME, __version__
from dbcheckup.storage import get_database
from dbcheckup.window import UiNotBuiltError, index_file, open_window


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="dbcheckup", description=APP_NAME)
    parser.add_argument("--version", action="version", version=f"{APP_NAME} {__version__}")
    parser.add_argument(
        "--debug", action="store_true", help="abre as ferramentas de desenvolvedor da janela"
    )
    parser.add_argument(
        "--self-check",
        action="store_true",
        help="confere se a interface e o pywebview estão no pacote e sai, sem abrir janela",
    )
    return parser


def self_check() -> int:
    """Usado pela CI e pelo build para validar o executável sem abrir a janela."""
    report: dict[str, object] = {"app": APP_NAME, "version": __version__, "frozen": _frozen()}
    try:
        report["ui"] = str(index_file())
        import webview  # noqa: PLC0415

        report["pywebview"] = getattr(webview, "__version__", "ok")
        from dbcheckup.connections import SecretStore  # noqa: PLC0415

        secrets = SecretStore()
        report["vault"] = {"available": secrets.available(), "backend": secrets.backend_name}
        import psycopg  # noqa: PLC0415
        import pymysql  # noqa: PLC0415

        report["drivers"] = {
            "psycopg": f"{psycopg.__version__} ({psycopg.pq.__impl__})",
            "pymysql": pymysql.VERSION_STRING,
        }
        from dbcheckup.rules.package import (  # noqa: PLC0415
            builtin_dir,
            read_package_dir,
            validate_package,
        )

        package = validate_package(read_package_dir(builtin_dir()))
        report["rules"] = {
            "version": package["manifest"]["version"],
            "rules": len(package["rules"]),
        }
    except Exception as exc:
        report["error"] = f"{type(exc).__name__}: {exc}"
    if sys.stdout is not None:  # executável sem console aberto fora de um terminal
        print(json.dumps(report, ensure_ascii=False))
    return 1 if "error" in report else 0


def _frozen() -> bool:
    return bool(getattr(sys, "frozen", False))


def main(argv: Sequence[str] | None = None, *, opener: Callable[..., None] = open_window) -> int:
    args = build_parser().parse_args(argv)
    if args.self_check:
        return self_check()
    try:
        get_database()  # cria o banco local e aplica as migrações ao abrir
    except Exception as exc:
        print(f"Não foi possível abrir o banco local: {exc}", file=sys.stderr)
        return 3
    try:
        opener(debug=args.debug)
    except UiNotBuiltError as exc:
        print(exc, file=sys.stderr)
        return 2
    finally:
        # janela fechada: nenhuma amostragem segue com o app fechado
        from dbcheckup.sampling import sampler_manager  # noqa: PLC0415

        sampler_manager().stop_all()
    return 0


if __name__ == "__main__":
    sys.exit(main())
