"""pacote 1.4.0 e cenários de carga dos critérios novos (sem banco: só o registro)."""

from __future__ import annotations

from dbcheckup.rules.package import builtin_dir, read_package_dir, validate_package
from testenv import carga


def test_pacote_embutido_e_1_4_0() -> None:
    """o pacote embutido é o 1.4.0 e valida."""
    package = validate_package(read_package_dir(builtin_dir()))
    # PostgreSQL 15-19 e MySQL 9.7/26.10 (antes 1.5.0)
    # 1.6.1, consulta de locks mais leve
    assert package["manifest"]["version"] == "1.6.1"
    assert len(package["rules"]) == 52  # 42 + 10 regras de auditoria


def test_um_cenario_por_criterio_novo() -> None:
    """cada critério novo tem cenário de carga."""
    assert "indices" in carga.PREPARE
    for name in ("transacao-grande", "perto-do-timeout", "metadata-lock"):
        assert name in carga.HOLD
