"""Tabela exportada em CSV e xlsx. Só biblioteca padrão: o xlsx é montado à mão.

o arquivo pode começar com linhas de origem (rótulo, valor), como "Módulo" e "Tabela", e uma
linha vazia antes do cabeçalho, para saber de onde a tabela foi tirada depois de salva.
"""

# ruff: noqa: E501 - os namespaces do OOXML são URLs longas
from __future__ import annotations

import csv
import io
import re
import zipfile
from collections.abc import Sequence
from typing import Any, Literal

TableFormat = Literal["csv", "xlsx"]
Cell = str | int | float | bool | None

_XML_BAD = re.compile("[\x00-\x08\x0b\x0c\x0e-\x1f]")


Origin = Sequence[Sequence[str]]


def _origin_rows(origin: Origin | None) -> list[list[Cell]]:
    """Linhas de origem seguidas de uma linha vazia (nada quando não há origem)."""
    rows: list[list[Cell]] = [[str(c) for c in line] for line in (origin or []) if line]
    return [*rows, []] if rows else []


def to_csv(
    headers: Sequence[str], rows: Sequence[Sequence[Cell]], origin: Origin | None = None
) -> str:
    """CSV em UTF-8 com BOM, que o Excel abre sem estragar acentos."""
    out = io.StringIO()
    writer = csv.writer(out, lineterminator="\n")
    for line in _origin_rows(origin):
        writer.writerow(line)
    writer.writerow(headers)
    for row in rows:
        writer.writerow(["" if c is None else c for c in row])
    return "\ufeff" + out.getvalue()


def _col(index: int) -> str:
    name = ""
    index += 1
    while index:
        index, rem = divmod(index - 1, 26)
        name = chr(65 + rem) + name
    return name


def _xml(text: str) -> str:
    text = _XML_BAD.sub("", text)
    return text.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")


def _cell(ref: str, value: Cell, style: int = 0) -> str:
    s = f' s="{style}"' if style else ""
    if value is None or value == "":
        return ""
    if isinstance(value, bool):
        return f'<c r="{ref}" t="inlineStr"{s}><is><t>{"sim" if value else "não"}</t></is></c>'
    if isinstance(value, int | float):
        return f'<c r="{ref}"{s}><v>{value}</v></c>'
    return (
        f'<c r="{ref}" t="inlineStr"{s}><is><t xml:space="preserve">{_xml(str(value))}</t></is></c>'
    )


def to_xlsx(
    headers: Sequence[str],
    rows: Sequence[Sequence[Cell]],
    sheet: str = "Inventário",
    origin: Origin | None = None,
) -> bytes:
    """Planilha xlsx de uma aba; cabeçalho em negrito. Números ficam numéricos.

    Com `origin`, as linhas de origem vêm antes (rótulo em negrito) e o painel congelado fica logo
    abaixo do cabeçalho da tabela.
    """
    lines: list[str] = []
    head = _origin_rows(origin)
    header_row = len(head) + 1
    table: list[list[Cell]] = [*head, list(headers), *[list(x) for x in rows]]
    for r, values in enumerate(table, start=1):

        def style(c: int, r: int = r) -> int:
            if r == header_row or (r < header_row and c == 0):
                return 1
            return 0

        cells = "".join(_cell(f"{_col(c)}{r}", v, style(c)) for c, v in enumerate(values))
        lines.append(f'<row r="{r}">{cells}</row>')
    name = _xml(re.sub(r"[\[\]:*?/\\]", " ", sheet)[:31] or "Dados")
    sheet_xml = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<worksheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main">'
        f'<sheetViews><sheetView workbookViewId="0"><pane ySplit="{header_row}" '
        f'topLeftCell="A{header_row + 1}" activePane="bottomLeft" state="frozen"/></sheetView></sheetViews>'
        f"<sheetData>{''.join(lines)}</sheetData></worksheet>"
    )
    parts: dict[str, str] = {
        "[Content_Types].xml": (
            '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
            '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
            '<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
            '<Default Extension="xml" ContentType="application/xml"/>'
            '<Override PartName="/xl/workbook.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet.main+xml"/>'
            '<Override PartName="/xl/worksheets/sheet1.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.worksheet+xml"/>'
            '<Override PartName="/xl/styles.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.styles+xml"/>'
            "</Types>"
        ),
        "_rels/.rels": (
            '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
            '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
            '<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" Target="xl/workbook.xml"/>'
            "</Relationships>"
        ),
        "xl/workbook.xml": (
            '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
            '<workbook xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main" '
            'xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships">'
            f'<sheets><sheet name="{name}" sheetId="1" r:id="rId1"/></sheets></workbook>'
        ),
        "xl/_rels/workbook.xml.rels": (
            '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
            '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
            '<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/worksheet" Target="worksheets/sheet1.xml"/>'
            '<Relationship Id="rId2" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/styles" Target="styles.xml"/>'
            "</Relationships>"
        ),
        "xl/styles.xml": (
            '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
            '<styleSheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main">'
            '<fonts count="2"><font><sz val="11"/><name val="Calibri"/></font>'
            '<font><b/><sz val="11"/><name val="Calibri"/></font></fonts>'
            '<fills count="2"><fill><patternFill patternType="none"/></fill>'
            '<fill><patternFill patternType="gray125"/></fill></fills>'
            '<borders count="1"><border><left/><right/><top/><bottom/><diagonal/></border></borders>'
            '<cellStyleXfs count="1"><xf numFmtId="0" fontId="0" fillId="0" borderId="0"/></cellStyleXfs>'
            '<cellXfs count="2"><xf numFmtId="0" fontId="0" fillId="0" borderId="0" xfId="0"/>'
            '<xf numFmtId="0" fontId="1" fillId="0" borderId="0" xfId="0" applyFont="1"/></cellXfs>'
            "</styleSheet>"
        ),
        "xl/worksheets/sheet1.xml": sheet_xml,
    }
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        for path, xml in parts.items():
            z.writestr(path, xml)
    return buf.getvalue()


def build(
    fmt: str,
    headers: Sequence[str],
    rows: Sequence[Sequence[Any]],
    origin: Origin | None = None,
    sheet: str | None = None,
) -> bytes:
    """Bytes do arquivo no formato pedido (`csv` ou `xlsx`), com as linhas de origem."""
    if fmt == "csv":
        return to_csv(headers, rows, origin).encode("utf-8")
    if fmt == "xlsx":
        return to_xlsx(headers, rows, sheet or "Dados", origin)
    raise ValueError(f"formato desconhecido: {fmt}")


__all__ = ["TableFormat", "build", "to_csv", "to_xlsx"]
