"""Editor SQL: roda o que o usuário escreveu na sessão do editor da conexão ligada.

- `run_statements(session, statements, max_rows)` roda cada comando em ordem, para no primeiro
  erro e devolve, por comando, colunas, linhas (valores prontos para JSON), linhas afetadas,
  tempo e o erro do banco (código estável + mensagem do driver).
- O texto do editor de cada conexão fica nas preferências do banco local (`EditorTexts`), e o
  limite de linhas da grade também (`EditorPrefs`).
- `classify(sql)` diz se o comando é leitura ou escrita (conservador): com o modo seguro ligado a
  escrita nem vai ao banco; desligado, pede confirmação.
"""

from __future__ import annotations

from dbcheckup.editor.classify import Classification, classify, write_statements
from dbcheckup.editor.runner import (
    DEFAULT_MAX_ROWS,
    MAX_ROWS_LIMIT,
    EditorRun,
    StatementError,
    StatementResult,
    json_value,
    run_statements,
)
from dbcheckup.editor.texts import MAX_TEXT_CHARS, ROW_LIMIT_CHOICES, EditorPrefs, EditorTexts

__all__ = [
    "DEFAULT_MAX_ROWS",
    "MAX_ROWS_LIMIT",
    "MAX_TEXT_CHARS",
    "ROW_LIMIT_CHOICES",
    "Classification",
    "EditorPrefs",
    "EditorRun",
    "EditorTexts",
    "StatementError",
    "StatementResult",
    "classify",
    "json_value",
    "run_statements",
    "write_statements",
]
