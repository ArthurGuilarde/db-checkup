"""Dicas da aba Consultas: o pacote de regras diz o que quer dizer cada tipo de consulta."""

from __future__ import annotations

import json
from typing import Any

import pytest

from dbcheckup.queries.hints import hint_for
from dbcheckup.queries.reader import _finish
from dbcheckup.rules.package import (
    InvalidPackageError,
    builtin_dir,
    read_package_dir,
    validate_package,
)


def _package() -> dict[str, Any]:
    return read_package_dir(builtin_dir())


def test_pacote_embutido_traz_dicas_validas() -> None:
    """As dicas vêm do pacote embutido e o pacote continua válido."""
    package = validate_package(_package())
    ids = [h["id"] for h in package["query_hints"]]
    assert {"commit", "rollback", "set", "check_select"} <= set(ids)
    for hint in package["query_hints"]:
        assert hint["title"]["pt"]
        assert hint["title"]["en"]
        assert hint["meaning"]["pt"]
        assert hint["meaning"]["en"]


@pytest.mark.parametrize(
    ("sql", "expected"),
    [
        ("COMMIT", "commit"),
        ("commit", "commit"),
        ("ROLLBACK", "rollback"),
        ("SET autocommit = ?", "set"),
        ("SET NAMES utf8mb4", "set"),
        ("SELECT ?", "check_select"),
        ("SELECT 1", "check_select"),
        ("SELECT VERSION ( )".replace(" ( )", "()"), "check_select"),
        ("/* ping */ SELECT 1", "check_select"),
        ("BEGIN", "begin"),
        ("SHOW VARIABLES LIKE ?", "show"),
        ("SELECT * FROM information_schema.tables WHERE table_schema = ?", "catalog_read"),
        ("SELECT id, nome FROM pedidos WHERE id = ?", None),
        ("UPDATE pedidos SET status = ? WHERE id = ?", None),
    ],
)
def test_dica_por_tipo_de_consulta(sql: str, expected: str | None) -> None:
    """COMMIT/ROLLBACK no topo, SET e SELECT de verificação têm dica; o resto, não."""
    found = hint_for("mysql", sql, _package()["query_hints"])
    assert (found["id"] if found else None) == expected


def test_dica_traz_titulo_e_significado_nos_dois_idiomas() -> None:
    found = hint_for("postgresql", "COMMIT", _package()["query_hints"])
    assert found is not None
    assert "transações pequenas" in found["meaning"]["pt"]
    assert "small transactions" in found["meaning"]["en"]


def test_dica_respeita_o_banco_quando_o_pacote_limita() -> None:
    hints = [
        {
            "id": "so_mysql",
            "engines": ["mysql"],
            "match": "^foo",
            "title": {"pt": "a", "en": "a"},
            "meaning": {"pt": "b", "en": "b"},
        }
    ]
    assert hint_for("mysql", "foo bar", hints) is not None
    assert hint_for("postgresql", "foo bar", hints) is None


def test_pacote_sem_dicas_continua_valido_e_nao_inventa_dica() -> None:
    package = _package()
    package.pop("query_hints")
    validate_package(package)
    assert hint_for("mysql", "COMMIT", []) is None


def test_pacote_recusa_dica_com_expressao_invalida_ou_id_repetido() -> None:
    package = _package()
    package["query_hints"] = [
        {
            "id": "a",
            "match": "(",
            "title": {"pt": "x", "en": "x"},
            "meaning": {"pt": "y", "en": "y"},
        },
        {
            "id": "a",
            "match": "ok",
            "title": {"pt": "x", "en": "x"},
            "meaning": {"pt": "y", "en": "y"},
        },
    ]
    with pytest.raises(InvalidPackageError) as error:
        validate_package(package)
    text = json.dumps(error.value.errors, ensure_ascii=False)
    assert "expressão regular" in text
    assert "id repetido" in text


def test_consultas_do_ranking_saem_com_a_dica() -> None:
    """O ranking entrega a dica de cada linha que tem padrão conhecido."""
    result: Any = {"engine": "mysql", "limit": 20, "queries": [], "matched": 0}
    base = {"rank": 0, "tables": [], "hint": None}
    items: Any = [{**base, "sql": "COMMIT"}, {**base, "sql": "SELECT a FROM t WHERE b = ?"}]
    done = _finish(result, items, None)
    hints = [q["hint"] and q["hint"]["id"] for q in done["queries"]]
    assert hints == ["commit", None]
