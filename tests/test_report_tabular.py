"""Exportação da tabela do Inventário em CSV e xlsx."""

from __future__ import annotations

import io
import zipfile
from pathlib import Path
from xml.etree import ElementTree

import pytest

from dbcheckup.report import save_report_bytes, tabular

HEADERS = ["Tabela", "Linhas", "Selo"]
ROWS: list[list[tabular.Cell]] = [["public.orders", 1200, "ativa"], ["public.café & <co>", 0, None]]


def test_csv_has_bom_header_and_rows_in_order() -> None:
    """UTF-8 com BOM, cabeçalho e linhas na ordem recebida."""
    text = tabular.to_csv(HEADERS, ROWS)
    assert text.startswith("\ufeff")
    assert text.lstrip("\ufeff").splitlines() == [
        "Tabela,Linhas,Selo",
        "public.orders,1200,ativa",
        "public.café & <co>,0,",
    ]


def test_xlsx_is_a_valid_workbook_with_numbers_and_text() -> None:
    """O xlsx abre como zip, tem uma aba e os valores certos."""
    data = tabular.to_xlsx(HEADERS, ROWS)
    with zipfile.ZipFile(io.BytesIO(data)) as z:
        assert z.testzip() is None
        for name in z.namelist():
            ElementTree.fromstring(z.read(name))  # todo xml é bem formado
        sheet = z.read("xl/worksheets/sheet1.xml").decode()
    assert "<v>1200</v>" in sheet
    assert "public.café &amp; &lt;co&gt;" in sheet
    assert 'r="A1"' in sheet
    assert 'r="C3"' not in sheet  # célula vazia não é gravada


def test_xlsx_rejects_unknown_format() -> None:
    with pytest.raises(ValueError, match="desconhecido"):
        tabular.build("pdf", HEADERS, ROWS)


def test_save_bytes(tmp_path: Path) -> None:
    target = tmp_path / "sub" / "x.xlsx"
    assert save_report_bytes(b"abc", "x.xlsx", chooser=lambda n: str(target)) == str(target)
    assert target.read_bytes() == b"abc"
    assert save_report_bytes(b"abc", "x.xlsx", chooser=lambda n: None) is None


ORIGIN = [
    ["Módulo", "Diagnóstico › Clientes"],
    ["Tabela", "Sessões conectadas"],
    ["Conexão", "PG 16"],
]


def test_csv_starts_with_origin_then_blank_line_then_table() -> None:
    """O CSV diz de onde saiu (módulo e tabela) antes do cabeçalho."""
    lines = tabular.to_csv(HEADERS, ROWS, ORIGIN).lstrip("\ufeff").splitlines()
    assert lines[:5] == [
        "Módulo,Diagnóstico › Clientes",
        "Tabela,Sessões conectadas",
        "Conexão,PG 16",
        "",
        "Tabela,Linhas,Selo",
    ]
    assert lines[5] == "public.orders,1200,ativa"


def test_xlsx_origin_rows_on_top_and_frozen_below_header() -> None:
    """No xlsx a origem vem no topo, a aba tem o nome da tabela, cabeçalho fixo."""
    data = tabular.build("xlsx", HEADERS, ROWS, ORIGIN, "Sessões conectadas")
    with zipfile.ZipFile(io.BytesIO(data)) as z:
        sheet = z.read("xl/worksheets/sheet1.xml").decode()
        workbook = z.read("xl/workbook.xml").decode()
    assert 'name="Sessões conectadas"' in workbook
    assert "Diagnóstico › Clientes" in sheet
    header = '<c r="A5" t="inlineStr" s="1"><is><t xml:space="preserve">Tabela</t>'
    assert header in sheet  # cabeçalho na linha 5
    assert 'ySplit="5"' in sheet
    assert 'topLeftCell="A6"' in sheet


def test_without_origin_file_is_unchanged() -> None:
    """Sem origem, o arquivo é o mesmo do caso com origem."""
    assert tabular.to_csv(HEADERS, ROWS, None) == tabular.to_csv(HEADERS, ROWS)
