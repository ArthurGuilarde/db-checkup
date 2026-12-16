"""Monta o relatório de uma aba. Sem acesso a banco: recebe o que o app já leu.

O mesmo documento sai em Markdown (arquivo `.md`) e em HTML imprimível (a janela imprime ou
salva como PDF). Nunca entra senha: só os dados da conexão que a lista de conexões já mostra.
"""

from __future__ import annotations

import html
import re
from dataclasses import dataclass, field
from typing import Any, Literal, TypedDict

Tab = Literal["overview", "tables-indexes", "locks", "clients", "access-log"]
TABS: tuple[str, ...] = ("overview", "tables-indexes", "locks", "clients", "access-log")

TEXTS: dict[str, dict[str, str]] = {
    "pt": {
        "title": "Relatório do DB-Checkup",
        "tab.overview": "Visão geral",
        "tab.tables-indexes": "Índices e tabelas",
        "tab.locks": "Bloqueios",
        "tab.clients": "Clientes conectados",
        "tab.access-log": "Logs de acesso",
        "generated": "Gerado em",
        "connection": "Conexão",
        "database": "Banco",
        "user": "Usuário",
        "server": "Servidor",
        "rules": "Pacote de regras",
        "rules.value": "{version} (regras para {target}; {status})",
        "app": "DB-Checkup",
        "summary": "Resumo",
        "summary.value": "{findings} achado(s) em {rules} regra(s) rodadas.",
        "findings": "Achados",
        "none": "Nenhum achado.",
        "severity.critical": "crítico",
        "severity.warning": "atenção",
        "severity.info": "informação",
        "explanation": "O que está acontecendo",
        "suggestion": "O que fazer",
        "command": "Comando sugerido",
        "command.intervention": (
            "Altera o banco: só roda com o modo seguro desligado e com confirmação."
        ),
        "docs": "Documentação",
        "technical": "Nome técnico",
        "unread": "O que não foi possível ler",
        "unread.note": ("Este relatório traz só o que o usuário da conexão conseguiu ler."),
        "unread.read": "Leitura da aba",
        "unread.rule": "Regra {rule}",
        "tables": "Tabelas",
        "indexes": "Índices",
        "sessions": "Sessões conectadas",
        "log.settings": "Configuração do registro",
        "log.enabled": "Registro de acessos ligado",
        "log.entries": "Acessos mais recentes",
        "log.unreadable": "O app não conseguiu ler o registro: {reason}",
        "yes": "sim",
        "no": "não",
        "truncated": "Lista cortada: o banco tem mais itens do que o relatório mostra.",
        "col.schema": "Schema",
        "col.table": "Tabela",
        "col.rows": "Linhas (estim.)",
        "col.size": "Tamanho",
        "col.index_size": "Índices",
        "col.index_count": "Nº índices",
        "col.pk": "Chave primária",
        "col.index": "Índice",
        "col.columns": "Colunas",
        "col.unique": "Único",
        "col.rows_read": "Leituras",
        "col.pid": "PID",
        "col.user": "Usuário",
        "col.app": "Aplicação",
        "col.client": "Cliente",
        "col.db": "Banco",
        "col.state": "Estado",
        "col.state_seconds": "No estado (s)",
        "col.query": "Consulta",
        "col.at": "Quando",
        "col.event": "Evento",
        "footer": (
            "Gerado pelo DB-Checkup. Relatório do momento da leitura; "
            "o banco pode ter mudado desde então."
        ),
    },
    "en": {
        "title": "DB-Checkup report",
        "tab.overview": "Overview",
        "tab.tables-indexes": "Indexes and tables",
        "tab.locks": "Locks",
        "tab.clients": "Connected clients",
        "tab.access-log": "Access logs",
        "generated": "Generated at",
        "connection": "Connection",
        "database": "Database",
        "user": "User",
        "server": "Server",
        "rules": "Rules package",
        "rules.value": "{version} (rules for {target}; {status})",
        "app": "DB-Checkup",
        "summary": "Summary",
        "summary.value": "{findings} finding(s) from {rules} rule(s) run.",
        "findings": "Findings",
        "none": "No findings.",
        "severity.critical": "critical",
        "severity.warning": "warning",
        "severity.info": "info",
        "explanation": "What is happening",
        "suggestion": "What to do",
        "command": "Suggested command",
        "command.intervention": (
            "Changes the database: runs only with safe mode off and after confirmation."
        ),
        "docs": "Documentation",
        "technical": "Technical name",
        "unread": "What could not be read",
        "unread.note": "This report only has what the connection user was able to read.",
        "unread.read": "Reading the tab",
        "unread.rule": "Rule {rule}",
        "tables": "Tables",
        "indexes": "Indexes",
        "sessions": "Connected sessions",
        "log.settings": "Logging settings",
        "log.enabled": "Access logging on",
        "log.entries": "Most recent accesses",
        "log.unreadable": "The app could not read the log: {reason}",
        "yes": "yes",
        "no": "no",
        "truncated": "List cut: the database has more items than the report shows.",
        "col.schema": "Schema",
        "col.table": "Table",
        "col.rows": "Rows (est.)",
        "col.size": "Size",
        "col.index_size": "Indexes",
        "col.index_count": "# indexes",
        "col.pk": "Primary key",
        "col.index": "Index",
        "col.columns": "Columns",
        "col.unique": "Unique",
        "col.rows_read": "Reads",
        "col.pid": "PID",
        "col.user": "User",
        "col.app": "Application",
        "col.client": "Client",
        "col.db": "Database",
        "col.state": "State",
        "col.state_seconds": "In state (s)",
        "col.query": "Query",
        "col.at": "When",
        "col.event": "Event",
        "footer": (
            "Generated by DB-Checkup. Snapshot of the moment it was read; "
            "the database may have changed since."
        ),
    },
}

KIB = 1024
MAX_TABLE_ROWS = 200
MAX_CELL = 160


class ReportOutput(TypedDict):
    filename: str
    markdown: str
    html: str
    title: str


@dataclass
class ReportInput:
    """O que o app leu para a aba. `result` é a resposta do comando da aba (pode faltar)."""

    tab: str
    language: str
    generated_at: str
    connection: dict[str, Any]
    result: dict[str, Any] | None = None
    #: leitura da aba que falhou (ex.: sem permissão): `{code, message}`
    read_error: dict[str, str] | None = None
    app_version: str = ""
    extra: dict[str, Any] = field(default_factory=dict)


# --- Documento: lista de blocos que vira Markdown e HTML --------------------------------------

Block = tuple[str, Any]


def _md_escape(text: str) -> str:
    return text.replace("|", "\\|").replace("\n", " ").strip()


def _cell(value: Any) -> str:
    text = "" if value is None else str(value)
    text = re.sub(r"\s+", " ", text).strip()
    return text if len(text) <= MAX_CELL else text[: MAX_CELL - 1] + "…"


def _render_markdown(blocks: list[Block]) -> str:
    out: list[str] = []
    for kind, data in blocks:
        if kind == "h1":
            out.append(f"# {data}\n")
        elif kind == "h2":
            out.append(f"## {data}\n")
        elif kind == "h3":
            out.append(f"### {data}\n")
        elif kind == "p":
            out.append(f"{data}\n")
        elif kind == "note":
            out.append(f"> {data}\n")
        elif kind == "kv":
            out.append("\n".join(f"- **{k}:** {v}" for k, v in data) + "\n")
        elif kind == "code":
            out.append(f"```sql\n{data}\n```\n")
        elif kind == "list":
            out.append("\n".join(f"- {item}" for item in data) + "\n")
        elif kind == "table":
            header, rows = data
            lines = [
                "| " + " | ".join(_md_escape(h) for h in header) + " |",
                "| " + " | ".join("---" for _ in header) + " |",
            ]
            lines += ["| " + " | ".join(_md_escape(_cell(c)) for c in row) + " |" for row in rows]
            out.append("\n".join(lines) + "\n")
    return "\n".join(out).rstrip("\n") + "\n"


def _render_html(blocks: list[Block], language: str, title: str) -> str:
    esc = html.escape
    body: list[str] = []
    for kind, data in blocks:
        if kind in ("h1", "h2", "h3"):
            body.append(f"<{kind}>{esc(str(data))}</{kind}>")
        elif kind == "p":
            body.append(f"<p>{esc(str(data))}</p>")
        elif kind == "note":
            body.append(f"<blockquote>{esc(str(data))}</blockquote>")
        elif kind == "kv":
            items = "".join(f"<li><strong>{esc(k)}:</strong> {esc(str(v))}</li>" for k, v in data)
            body.append(f"<ul>{items}</ul>")
        elif kind == "code":
            body.append(f"<pre>{esc(str(data))}</pre>")
        elif kind == "list":
            body.append("<ul>" + "".join(f"<li>{esc(str(i))}</li>" for i in data) + "</ul>")
        elif kind == "table":
            header, rows = data
            head = "".join(f"<th>{esc(h)}</th>" for h in header)
            trs = "".join(
                "<tr>" + "".join(f"<td>{esc(_cell(c))}</td>" for c in row) + "</tr>" for row in rows
            )
            body.append(f"<table><thead><tr>{head}</tr></thead><tbody>{trs}</tbody></table>")
    style = (
        "body{font:13px/1.5 system-ui,Segoe UI,sans-serif;color:#111;margin:24px}"
        "h1{font-size:22px}h2{font-size:17px;border-bottom:1px solid #ccc;padding-bottom:3px}"
        "h3{font-size:14px;margin-bottom:2px}pre{background:#f3f4f6;padding:8px;white-space:pre-wrap;"
        "word-break:break-word;font-size:12px}table{border-collapse:collapse;width:100%;font-size:12px}"
        "th,td{border:1px solid #ccc;padding:3px 6px;text-align:left;vertical-align:top}"
        "th{background:#f3f4f6}blockquote{margin:6px 0;padding:4px 10px;border-left:3px solid #999;"
        "color:#444}@media print{body{margin:0}h2{break-after:avoid}pre,tr{break-inside:avoid}}"
    )
    return (
        f'<!DOCTYPE html><html lang="{esc(language)}"><head><meta charset="utf-8">'
        f"<title>{esc(title)}</title><style>{style}</style></head><body>{''.join(body)}</body></html>"
    )


# --- Conteúdo --------------------------------------------------------------------------------


def _fmt_bytes(value: Any) -> str:
    if not isinstance(value, int | float):
        return ""
    size = float(value)
    for unit in ("B", "KB", "MB", "GB", "TB"):
        if size < KIB or unit == "TB":
            return f"{size:.0f} {unit}" if unit == "B" else f"{size:.1f} {unit}"
        size /= KIB
    return ""


def report_filename(
    connection_name: str, tab: str, generated_at: str, extension: str = "md"
) -> str:
    slug = re.sub(r"[^A-Za-z0-9]+", "-", connection_name).strip("-").lower() or "conexao"
    stamp = re.sub(r"[^0-9]", "", generated_at)[:12]
    return f"dbcheckup-{tab}-{slug}-{stamp}.{extension}"


def _findings_blocks(txt: dict[str, str], findings: list[dict[str, Any]]) -> list[Block]:
    blocks: list[Block] = [("h2", f"{txt['findings']} ({len(findings)})")]
    if not findings:
        blocks.append(("p", txt["none"]))
        return blocks
    for finding in findings:
        sev = txt.get(f"severity.{finding['severity']}", finding["severity"])
        blocks.append(("h3", f"[{sev}] {finding['object']}: {finding['title']}"))
        blocks.append(("kv", [(txt["technical"], finding["technical_term"])]))
        blocks.append(("p", f"{txt['explanation']}: {finding['explanation']}"))
        blocks.append(("p", f"{txt['suggestion']}: {finding['suggestion']}"))
        if finding.get("suggested_sql"):
            blocks.append(("p", f"{txt['command']}:"))
            blocks.append(("code", finding["suggested_sql"]))
            if finding.get("suggested_sql_kind") == "intervention":
                blocks.append(("note", txt["command.intervention"]))
        docs = [f"{d.get('title') or d['url']}: {d['url']}" for d in finding.get("docs", [])]
        if docs:
            blocks.append(("p", f"{txt['docs']}:"))
            blocks.append(("list", docs))
    return blocks


def _unread_blocks(data: ReportInput, txt: dict[str, str]) -> list[Block]:
    items: list[str] = []
    if data.read_error:
        items.append(f"{txt['unread.read']}: {data.read_error['message']}")
    for err in (data.result or {}).get("errors", []):
        detail = err.get("detail") or err.get("message", "")
        rule = txt["unread.rule"].format(rule=err.get("title") or err.get("rule_id", ""))
        items.append(f"{rule}: {detail}")
    if not items:
        return []
    return [("h2", txt["unread"]), ("note", txt["unread.note"]), ("list", items)]


def _tables_blocks(txt: dict[str, str], inventory: dict[str, Any]) -> list[Block]:
    tables = sorted(inventory.get("tables", []), key=lambda t: -int(t.get("total_bytes") or 0))
    shown = tables[:MAX_TABLE_ROWS]
    rows = [
        [
            t["schema"],
            t["name"],
            t.get("estimated_rows"),
            _fmt_bytes(t.get("total_bytes")),
            _fmt_bytes(t.get("index_bytes")),
            t.get("index_count"),
            txt["yes"] if t.get("has_primary_key") else txt["no"],
        ]
        for t in shown
    ]
    blocks: list[Block] = [
        ("h2", f"{txt['tables']} ({len(tables)})"),
        (
            "table",
            (
                [
                    txt["col.schema"],
                    txt["col.table"],
                    txt["col.rows"],
                    txt["col.size"],
                    txt["col.index_size"],
                    txt["col.index_count"],
                    txt["col.pk"],
                ],
                rows,
            ),
        ),
    ]
    if len(tables) > len(shown) or inventory.get("truncated"):
        blocks.append(("note", txt["truncated"]))
    idx = sorted(inventory.get("indexes", []), key=lambda i: -int(i.get("bytes") or 0))
    shown_idx = idx[:MAX_TABLE_ROWS]
    blocks.append(("h2", f"{txt['indexes']} ({len(idx)})"))
    blocks.append(
        (
            "table",
            (
                [
                    txt["col.schema"],
                    txt["col.table"],
                    txt["col.index"],
                    txt["col.columns"],
                    txt["col.unique"],
                    txt["col.size"],
                    txt["col.rows_read"],
                ],
                [
                    [
                        i["schema"],
                        i["table"],
                        i["name"],
                        i["columns"],
                        txt["yes"] if i.get("is_unique") else txt["no"],
                        _fmt_bytes(i.get("bytes")),
                        i.get("rows_read"),
                    ]
                    for i in shown_idx
                ],
            ),
        )
    )
    if len(idx) > len(shown_idx):
        blocks.append(("note", txt["truncated"]))
    return blocks


def _clients_blocks(txt: dict[str, str], clients: dict[str, Any]) -> list[Block]:
    sessions = clients.get("sessions", [])
    shown = sessions[:MAX_TABLE_ROWS]
    blocks: list[Block] = [
        ("h2", f"{txt['sessions']} ({len(sessions)})"),
        (
            "table",
            (
                [
                    txt["col.pid"],
                    txt["col.user"],
                    txt["col.app"],
                    txt["col.client"],
                    txt["col.db"],
                    txt["col.state"],
                    txt["col.state_seconds"],
                    txt["col.query"],
                ],
                [
                    [
                        s["pid"],
                        s["user"],
                        s["application"],
                        s["client"],
                        s["database"],
                        s["state_raw"] or s["state"],
                        s.get("state_seconds"),
                        s["query"],
                    ]
                    for s in shown
                ],
            ),
        ),
    ]
    if len(sessions) > len(shown) or clients.get("truncated"):
        blocks.append(("note", txt["truncated"]))
    return blocks


def _access_blocks(txt: dict[str, str], log: dict[str, Any]) -> list[Block]:
    blocks: list[Block] = [
        ("h2", txt["log.settings"]),
        (
            "kv",
            [
                (txt["log.enabled"], txt["yes"] if log.get("enabled") else txt["no"]),
                *sorted((str(k), str(v)) for k, v in log.get("settings", {}).items()),
            ],
        ),
    ]
    if not log.get("readable"):
        blocks.append(("note", txt["log.unreadable"].format(reason=log.get("reason") or "—")))
        return blocks
    entries = log.get("entries", [])[:MAX_TABLE_ROWS]
    blocks.append(("h2", f"{txt['log.entries']} ({len(entries)})"))
    blocks.append(
        (
            "table",
            (
                [
                    txt["col.at"],
                    txt["col.event"],
                    txt["col.user"],
                    txt["col.client"],
                    txt["col.db"],
                    txt["col.app"],
                    txt["col.pid"],
                ],
                [
                    [
                        e["at"],
                        e["event"],
                        e["user"],
                        e["client"],
                        e["database"],
                        e["application"],
                        e["pid"],
                    ]
                    for e in entries
                ],
            ),
        )
    )
    if log.get("truncated"):
        blocks.append(("note", txt["truncated"]))
    return blocks


def build_report(data: ReportInput) -> ReportOutput:
    language = data.language if data.language in TEXTS else "pt"
    txt = TEXTS[language]
    result = data.result or {}
    conn = data.connection
    title = f"{txt['title']}: {txt.get('tab.' + data.tab, data.tab)}"
    version = result.get("version", {}).get("display") or conn.get("server_version") or "—"
    rules = result.get("rules") or {}
    header: list[tuple[str, str]] = [
        (txt["generated"], data.generated_at),
        (txt["connection"], f"{conn['name']} ({conn['engine']} {conn['host']}:{conn['port']})"),
        (txt["database"], conn.get("database") or "—"),
        (txt["user"], conn["username"]),
        (txt["server"], str(version)),
    ]
    if rules.get("package_version"):
        header.append(
            (
                txt["rules"],
                txt["rules.value"].format(
                    version=rules["package_version"],
                    target=rules.get("target") or "—",
                    status=rules.get("status") or "—",
                ),
            )
        )
    if data.app_version:
        header.append((txt["app"], data.app_version))
    blocks: list[Block] = [("h1", title), ("kv", header)]
    findings = result.get("findings", [])
    if result:
        blocks.append(("h2", txt["summary"]))
        blocks.append(
            (
                "p",
                txt["summary.value"].format(
                    findings=len(findings), rules=result.get("rules_run", 0)
                ),
            )
        )
    blocks += _unread_blocks(data, txt)
    blocks += _findings_blocks(txt, findings) if (result or data.tab == "overview") else []
    if data.tab == "tables-indexes" and result.get("inventory"):
        blocks += _tables_blocks(txt, result["inventory"])
    elif data.tab == "clients" and result.get("clients"):
        blocks += _clients_blocks(txt, result["clients"])
    elif data.tab == "access-log" and result.get("access_log"):
        blocks += _access_blocks(txt, result["access_log"])
    blocks.append(("note", txt["footer"]))
    return {
        "filename": report_filename(conn["name"], data.tab, data.generated_at),
        "markdown": _render_markdown(blocks),
        "html": _render_html(blocks, language, title),
        "title": title,
    }
