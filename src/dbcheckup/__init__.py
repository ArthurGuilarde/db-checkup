"""DB-Checkup: diagnósticos de MySQL e PostgreSQL para DBAs, inclusive iniciantes."""

from importlib.metadata import PackageNotFoundError, version

APP_NAME = "DB-Checkup"

try:
    __version__ = version("dbcheckup")
except PackageNotFoundError:  # pragma: no cover - rodando sem instalar (ex.: executável)
    __version__ = "0.0.0"

__all__ = ["APP_NAME", "__version__"]
