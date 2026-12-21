"""Fixtures comuns.

Testes em `tests/integration/` rodam contra o ambiente de teste (testenv/compose.yaml) e ganham
a marca `integration`. Quando o ambiente não está de pé, são pulados, não falham. Para rodá-los:
    docker compose -f testenv/compose.yaml up -d --wait
    uv run pytest tests/integration
"""

import datetime as dt
from collections.abc import Iterator
from pathlib import Path

import keyring
import keyring.errors
import pytest
from keyring.backend import KeyringBackend

from dbcheckup.settings import CONFIG_DIR_ENV
from testenv import settings
from testenv.settings import SampleDatabase


@pytest.fixture(autouse=True)
def isolated_config(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> Path:
    """Nenhum teste grava na pasta de configuração real do usuário."""
    directory = tmp_path / "config"
    monkeypatch.setenv(CONFIG_DIR_ENV, str(directory))
    return directory


# marca de "amostragem ligada" sem thread (no_sampling_threads)
STUB_START = dt.datetime(2000, 1, 1, tzinfo=dt.UTC)


@pytest.fixture(autouse=True)
def no_sampling_threads(
    request: pytest.FixtureRequest, monkeypatch: pytest.MonkeyPatch
) -> Iterator[None]:
    """`connections.open` liga a amostragem. Nos testes ela não abre thread nem sessão,
    salvo com a marca `real_sampler`; ao fim do teste, toda amostragem é parada."""
    from dbcheckup.sampling import Sampler, sampler_manager  # noqa: PLC0415

    if request.node.get_closest_marker("real_sampler") is None:
        monkeypatch.setattr(Sampler, "start", lambda self: setattr(self, "started_at", STUB_START))
    yield
    sampler_manager().stop_all()


@pytest.fixture(autouse=True)
def no_live_connections() -> Iterator[None]:
    """Conexões ligadas vivem no processo: cada teste começa e termina sem nenhuma."""
    from dbcheckup.listen import listener_manager  # noqa: PLC0415
    from dbcheckup.live import live_connections  # noqa: PLC0415

    live_connections().close_all()
    # a manutenção (ping) roda à mão nos testes que a cobrem, sem thread
    live_connections().keeper_enabled = False
    yield
    listener_manager().stop_all()
    live_connections().close_all()


class MemoryKeyring(KeyringBackend):
    """Cofre de mentira, em memória: nenhum teste toca o cofre real do sistema."""

    priority = 1

    def __init__(self) -> None:
        super().__init__()  # type: ignore[no-untyped-call]
        self.passwords: dict[tuple[str, str], str] = {}

    def get_password(self, service: str, username: str) -> str | None:
        return self.passwords.get((service, username))

    def set_password(self, service: str, username: str, password: str) -> None:
        self.passwords[(service, username)] = password

    def delete_password(self, service: str, username: str) -> None:
        if self.passwords.pop((service, username), None) is None:
            raise keyring.errors.PasswordDeleteError("não existe")


@pytest.fixture(autouse=True)
def memory_keyring() -> Iterator[MemoryKeyring]:
    previous = keyring.get_keyring()
    backend = MemoryKeyring()
    keyring.set_keyring(backend)
    yield backend
    keyring.set_keyring(previous)


INTEGRATION_DIR = Path(__file__).parent / "integration"


def pytest_collection_modifyitems(items: list[pytest.Item]) -> None:
    for item in items:
        if Path(str(item.fspath)).is_relative_to(INTEGRATION_DIR):
            item.add_marker(pytest.mark.integration)


def _require(db: SampleDatabase) -> SampleDatabase:
    if not db.is_up():
        pytest.skip(
            f"ambiente de teste fora do ar ({db.engine} em {db.host}:{db.port}); "
            "suba com: docker compose -f testenv/compose.yaml up -d --wait"
        )
    return db


@pytest.fixture
def pg_db() -> SampleDatabase:
    return _require(settings.postgres())


@pytest.fixture
def mysql_db() -> SampleDatabase:
    return _require(settings.mysql())


@pytest.fixture(params=["postgresql", "mysql"])
def any_db(request: pytest.FixtureRequest) -> SampleDatabase:
    db = settings.postgres() if request.param == "postgresql" else settings.mysql()
    return _require(db)
