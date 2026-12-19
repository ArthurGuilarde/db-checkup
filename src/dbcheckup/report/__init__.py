"""Relatório de uma aba do Diagnóstico em Markdown e HTML imprimível.

- `builder`: monta o documento (sem banco, sem senha) a partir do que o app já leu.
- `files`: nome sugerido, gravação do arquivo escolhido pelo usuário.
"""

from __future__ import annotations

from dbcheckup.report.builder import (
    TABS,
    ReportInput,
    ReportOutput,
    build_report,
    report_filename,
)
from dbcheckup.report.files import Chooser, save_report, save_report_bytes

__all__ = [
    "TABS",
    "Chooser",
    "ReportInput",
    "ReportOutput",
    "build_report",
    "report_filename",
    "save_report",
    "save_report_bytes",
]
