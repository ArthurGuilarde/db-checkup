"""Leitura ou escrita? Classificação conservadora dos comandos do editor.

Só é **leitura** o que começa por uma palavra que não altera nada (SELECT, WITH, SHOW, EXPLAIN,
DESCRIBE, VALUES, TABLE e o controle de transação comum) e não traz nenhum sinal de escrita:
CTE que altera dados, `SELECT ... INTO`, `FOR UPDATE/SHARE`, `EXPLAIN ANALYZE` de escrita,
`READ WRITE` ou uma função administrativa (encerrar sessão, recarregar configuração...).
Todo o resto é **escrita**. Na dúvida, escrita: o pior caso é pedir uma confirmação a mais.

A sessão somente leitura do modo seguro continua sendo a segunda barreira, para o que escapar
daqui (por exemplo, uma função do usuário que grava).
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Literal

Kind = Literal["read", "write"]

_CONTROL = {"begin", "start", "commit", "rollback", "end", "abort"}
_DATA_CHANGE = re.compile(r"\b(insert|update|delete|merge)\b")
_LOCKING = re.compile(r"\bfor\s+(update|share|no\s+key\s+update|key\s+share)\b|\block\s+in\s+share")
_SELECT_INTO = re.compile(r"\binto\b")
_READ_WRITE = re.compile(r"\bread\s+write\b")
# funções que mudam o servidor sem escrever em tabela: a sessão somente leitura não as barra
_ADMIN_FUNCTIONS = re.compile(
    r"\b(pg_terminate_backend|pg_cancel_backend|pg_reload_conf|pg_rotate_logfile|set_config|"
    r"pg_promote|pg_switch_wal|pg_create_restore_point|pg_create_\w*slot|pg_drop_replication_slot|"
    r"pg_advisory_\w*|pg_try_advisory_\w*|lo_import|lo_export|pg_file_write|pg_stat_reset\w*|"
    r"pg_sleep\w*|get_lock|release_lock|release_all_locks|sleep)\s*\("
)


@dataclass(frozen=True)
class Classification:
    kind: Kind
    #: primeira palavra do comando, em minúsculas ("" se não há)
    keyword: str


def _strip(sql: str) -> str:
    """Tira comentários e o conteúdo de textos/identificadores entre aspas (sobram as aspas)."""
    out: list[str] = []
    i, n = 0, len(sql)
    while i < n:
        ch = sql[i]
        nxt = sql[i + 1] if i + 1 < n else ""
        if (ch == "-" and nxt == "-") or ch == "#":
            end = sql.find("\n", i)
            i = n if end < 0 else end
            out.append(" ")
            continue
        if ch == "/" and nxt == "*":
            end = sql.find("*/", i + 2)
            i = n if end < 0 else end + 2
            out.append(" ")
            continue
        if ch in "'\"`":
            j = i + 1
            while j < n:
                if sql[j] == "\\" and ch == "'":
                    j += 2
                    continue
                if sql[j] == ch:
                    if j + 1 < n and sql[j + 1] == ch:
                        j += 2
                        continue
                    break
                j += 1
            out.append(f" {ch}{ch} ")
            i = j + 1
            continue
        if ch == "$":
            match = re.match(r"\$([A-Za-z_]\w*)?\$", sql[i:])
            if match:
                tag = match.group(0)
                end = sql.find(tag, i + len(tag))
                i = n if end < 0 else end + len(tag)
                out.append(" '' ")
                continue
        out.append(ch)
        i += 1
    return "".join(out).lower()


def classify(sql: str) -> Classification:
    return _classify_text(_strip(sql))


def _explain_target(body: str) -> str | None:
    """O comando que um EXPLAIN executa de verdade (com ANALYZE), ou None se só planeja."""
    options = re.match(r"\(([^)]*)\)", body)
    analyze = bool(re.match(r"analy[sz]e\b", body)) or bool(
        options and re.search(r"\banaly[sz]e\b(?!\s+(false|off|0)\b)", options.group(1))
    )
    if not analyze:
        return None
    return re.sub(r"^(\([^)]*\)|analy[sz]e|verbose|format\s*=?\s*\w+|\s)+", "", body)


def _is_write(text: str, keyword: str) -> bool:
    if _READ_WRITE.search(text) or _ADMIN_FUNCTIONS.search(text):
        return True
    if keyword in _CONTROL or keyword in {"describe", "desc", "show", "table", "values"}:
        return False
    if keyword == "explain":
        # EXPLAIN ANALYZE executa o comando: vale o que ele é
        target = _explain_target(text[len(keyword) :].lstrip())
        return target is not None and _classify_text(target).kind == "write"
    if keyword not in {"select", "with"} or _LOCKING.search(text) or _SELECT_INTO.search(text):
        return True
    # CTE que altera dados (WITH x AS (DELETE ... RETURNING *) SELECT ...)
    return keyword == "with" and bool(_DATA_CHANGE.search(text))


def _classify_text(stripped: str) -> Classification:
    text = stripped.strip().lstrip("(").strip()
    match = re.match(r"[a-z_]+", text)
    keyword = match.group(0) if match else ""
    return Classification("write" if _is_write(text, keyword) else "read", keyword)


def write_statements(statements: list[str]) -> list[int]:
    """Posições (a partir de 0) dos comandos que são escrita."""
    return [i for i, sql in enumerate(statements) if classify(sql).kind == "write"]
