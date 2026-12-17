"""Monta o relatório de uma aba. Sem acesso a banco: recebe o que o app já leu.

O mesmo documento sai em Markdown (arquivo `.md`) e em HTML imprimível (a janela imprime ou
salva como PDF). Nunca entra senha: só os dados da conexão que a lista de conexões já mostra.
"""

from __future__ import annotations

import html
import re
from dataclasses import dataclass, field
from typing import Any, Literal, TypedDict

Tab = Literal["overview", "tables-indexes", "locks", "clients", "access-log", "server", "users"]
TABS: tuple[str, ...] = (
    "overview",
    "tables-indexes",
    "locks",
    "clients",
    "access-log",
    "server",
    "users",
)

TEXTS: dict[str, dict[str, str]] = {
    "pt": {
        "title": "Relatório do DB-Checkup",
        "tab.overview": "Visão geral",
        "tab.tables-indexes": "Índices e tabelas",
        "tab.locks": "Bloqueios",
        "tab.clients": "Clientes conectados",
        "tab.access-log": "Logs de acesso",
        "tab.server": "Servidor",
        "tab.users": "Usuários",
        "generated": "Gerado em",
        "toc": "Índice",
        "rows.label": "linhas",
        "totals": "Totais por severidade",
        "col.severity": "Severidade",
        "col.count": "Quantidade",
        "col.object": "Objeto",
        "col.finding": "Achado",
        "details.hint": "Clique para abrir ou fechar cada achado.",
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
        "users.title": "Atividade dos usuários",
        "users.since": "Contadores desde {since}; limite de inatividade: {days} dias.",
        "users.observed": "{n} leitura(s) guardadas pelo app, desde {since}.",
        "users.counts": (
            "Ativos: {active} · parados: {idle} · inativos: {inactive} · dados insuficientes: "
            "{unknown}"
        ),
        "col.hosts": "Origem",
        "col.last": "Última atividade vista",
        "col.interactions": "Interações",
        "col.connections": "Conexões",
        "col.now": "Conectada agora",
        "state.active": "ativo",
        "state.idle": "parado",
        "state.inactive": "inativo",
        "state.unknown": "dados insuficientes",
        "users.neverSeen": "sem uso desde {since}",
        "users.sinceCounters": "desde o início dos contadores",
        "users.warning.perf_schema_off": (
            "O performance_schema está desligado: sem os contadores do MySQL, só vale o histórico "
            "do app."
        ),
        "users.warning.no_counters": (
            "Sem pg_stat_statements não há contador de chamadas por usuário: o estado vem só do "
            "histórico de sessões do app."
        ),
        "users.warning.pgss_not_loaded": "A extensão não está em shared_preload_libraries.",
        "users.warning.pgss_partial": (
            "O usuário da conexão só vê as próprias chamadas (precisa ser superusuário ou ter "
            "pg_read_all_stats)."
        ),
        "users.warning.accounts_unreadable": (
            "O usuário da conexão não pode ler a lista de contas: contas sem nenhum uso não "
            "aparecem."
        ),
        "users.warning.counters_unreadable": (
            "O usuário da conexão não pode ler os contadores de atividade."
        ),
        "users.warning.few_data": (
            "Os dados cobrem menos que o limite de inatividade: contas sem uso aparecem como dados "
            "insuficientes."
        ),
        "users.howto": "Para ligar: {howto}",
        "users.aborted": "Conexões derrubadas pelo servidor",
        "users.aborted.user": "Conta",
        "users.aborted.count": "Vezes",
        "users.aborted.reason": "Motivo",
        "users.reason.net_write": "erro ao escrever na rede (cliente sumiu ou rede caiu)",
        "users.reason.net_read": "erro ao ler da rede (cliente sumiu ou rede caiu)",
        "users.reason.read_timeout": "tempo esgotado esperando o cliente",
        "users.reason.idle_timeout": "sessão parada além de wait_timeout ou interactive_timeout",
        "users.reason.other": "outro motivo",
        "users.reason.auth_failed": "acesso recusado",
        "users.errorlog.unavailable": "O app não conseguiu ler o registro de erros: {reason}",
        "server.limits": "Limites configurados",
        "server.connections": "Conexões",
        "server.overrides": "Valores diferentes por usuário ou banco",
        "col.limit": "Limite",
        "col.value": "Valor",
        "col.when": "Quando vale",
        "col.scope": "Onde vale",
        "server.nolimit": "sem limite",
        "server.osdefault": "padrão do sistema",
        "server.max": "Máximo de conexões",
        "server.current": "Sessões agora",
        "server.percent": "Uso do máximo",
        "server.warn": "Atenção: acima de {pct}% do máximo.",
        "server.peak": "Pico de conexões",
        "server.peak.server": "{peak} ({at}), desde {since}",
        "server.peak.history": (
            "{peak} ({at}), no histórico do app desde {since}; só conta com o app aberto"
        ),
        "server.peak.none": (
            "o PostgreSQL não guarda o pico e o app ainda não tem histórico desta conexão"
        ),
        "server.reserved": "Reservadas a superusuários",
        "server.risk.idle_unlimited": "Sessão parada sem limite de tempo.",
        "server.risk.idle_in_transaction_unlimited": (
            "Transação parada sem limite de tempo: segura locks e impede o VACUUM."
        ),
        "server.risk.long_idle": "Sessão parada por mais de 1 dia antes de ser derrubada.",
        "server.restart": "só vale depois de reiniciar o servidor",
        "server.overrides.unreadable": (
            "O usuário da conexão não pode ler os limites por conta (mysql.user)."
        ),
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
        "tab.server": "Server",
        "tab.users": "Users",
        "generated": "Generated at",
        "toc": "Contents",
        "rows.label": "rows",
        "totals": "Totals by severity",
        "col.severity": "Severity",
        "col.count": "Count",
        "col.object": "Object",
        "col.finding": "Finding",
        "details.hint": "Click to open or close each finding.",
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
        "users.title": "User activity",
        "users.since": "Counters since {since}; inactivity limit: {days} days.",
        "users.observed": "{n} reading(s) saved by the app, since {since}.",
        "users.counts": (
            "Active: {active} · idle: {idle} · inactive: {inactive} · not enough data: {unknown}"
        ),
        "col.hosts": "Origin",
        "col.state": "State",
        "col.last": "Last activity seen",
        "col.interactions": "Interactions",
        "col.connections": "Connections",
        "col.now": "Connected now",
        "state.active": "active",
        "state.idle": "idle",
        "state.inactive": "inactive",
        "state.unknown": "not enough data",
        "users.neverSeen": "unused since {since}",
        "users.sinceCounters": "since the counters started",
        "users.warning.perf_schema_off": (
            "performance_schema is off: without MySQL's counters, only the app history counts."
        ),
        "users.warning.no_counters": (
            "Without pg_stat_statements there is no per-user call counter: the state comes only "
            "from the app's session history."
        ),
        "users.warning.pgss_not_loaded": "The extension is not in shared_preload_libraries.",
        "users.warning.pgss_partial": (
            "The connection user only sees its own calls (it needs to be a superuser or have "
            "pg_read_all_stats)."
        ),
        "users.warning.accounts_unreadable": (
            "The connection user cannot read the account list: accounts with no use at all do not "
            "show."
        ),
        "users.warning.counters_unreadable": (
            "The connection user cannot read the activity counters."
        ),
        "users.warning.few_data": (
            "The data covers less than the inactivity limit: accounts with no use show as not "
            "enough data."
        ),
        "users.howto": "To turn it on: {howto}",
        "users.aborted": "Connections dropped by the server",
        "users.aborted.user": "Account",
        "users.aborted.count": "Times",
        "users.aborted.reason": "Reason",
        "users.reason.net_write": "error writing to the network (client gone or network down)",
        "users.reason.net_read": "error reading from the network (client gone or network down)",
        "users.reason.read_timeout": "timed out waiting for the client",
        "users.reason.idle_timeout": "idle past wait_timeout or interactive_timeout",
        "users.reason.other": "other reason",
        "users.reason.auth_failed": "access refused",
        "users.errorlog.unavailable": "The app could not read the error log: {reason}",
        "server.limits": "Configured limits",
        "server.connections": "Connections",
        "server.overrides": "Values that differ per user or database",
        "col.limit": "Limit",
        "col.value": "Value",
        "col.when": "When it applies",
        "col.scope": "Applies to",
        "server.nolimit": "no limit",
        "server.osdefault": "system default",
        "server.max": "Maximum connections",
        "server.current": "Sessions now",
        "server.percent": "Share of the maximum",
        "server.warn": "Warning: above {pct}% of the maximum.",
        "server.peak": "Connection peak",
        "server.peak.server": "{peak} ({at}), since {since}",
        "server.peak.history": (
            "{peak} ({at}), in the app history since {since}; only counts while the app is open"
        ),
        "server.peak.none": (
            "PostgreSQL does not keep the peak and the app has no history for this connection yet"
        ),
        "server.reserved": "Reserved for superusers",
        "server.risk.idle_unlimited": "Idle session with no time limit.",
        "server.risk.idle_in_transaction_unlimited": (
            "Idle transaction with no time limit: it holds locks and blocks VACUUM."
        ),
        "server.risk.long_idle": "Session idle for more than 1 day before being dropped.",
        "server.restart": "only applies after restarting the server",
        "server.overrides.unreadable": (
            "The connection user cannot read the per-account limits (mysql.user)."
        ),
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
SEVERITY_EMOJI = {"critical": "🔴", "warning": "🟡", "info": "🔵"}
SEVERITY_ORDER = ("critical", "warning", "info")
MAX_TABLE_ROWS = 200
MAX_CELL = 160
#: tabelas com mais linhas que isto ficam num bloco recolhível
COLLAPSE_ROWS = 30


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


def _md_table(header: list[str], rows: list[list[Any]]) -> str:
    lines = [
        "| " + " | ".join(_md_escape(h) for h in header) + " |",
        "| " + " | ".join("---" for _ in header) + " |",
    ]
    lines += ["| " + " | ".join(_md_escape(_cell(c)) for c in row) + " |" for row in rows]
    return "\n".join(lines) + "\n"


def _slug(text: str) -> str:
    """Âncora no estilo do GitHub: minúsculas, sem pontuação, espaços viram hífen."""
    cleaned = re.sub(r"[^\w\- ]", "", text.lower(), flags=re.UNICODE)
    return cleaned.replace(" ", "-")


def _render_markdown(blocks: list[Block]) -> str:
    return "\n".join(_markdown_parts(blocks)).rstrip("\n") + "\n"


def _markdown_parts(blocks: list[Block]) -> list[str]:
    out: list[str] = []
    for kind, data in blocks:
        if kind == "toc":
            out.append("\n".join(f"- [{h}](#{_slug(h)})" for h in data) + "\n")
        elif kind == "details":
            summary, inner = data
            body = "\n".join(_markdown_parts(inner)).rstrip("\n")
            head = f"<details>\n<summary>{html.escape(summary, quote=False)}</summary>"
            out.append(f"{head}\n\n{body}\n\n</details>\n")
        elif kind == "lp":
            label, text = data
            out.append(f"**{label}:** {text}".rstrip() + "\n")
        elif kind in ("h1", "h2", "h3"):
            out.append(f"{'#' * int(kind[1])} {data}\n")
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
            out.append(_md_table(*data))
    return out


def _html_parts(blocks: list[Block]) -> list[str]:
    esc = html.escape
    body: list[str] = []
    for kind, data in blocks:
        if kind == "toc":
            items = "".join(f'<li><a href="#{esc(_slug(h))}">{esc(h)}</a></li>' for h in data)
            body.append(f"<ul>{items}</ul>")
        elif kind == "details":
            summary, inner = data
            # aberto: no PDF impresso tudo precisa aparecer
            content = "".join(_html_parts(inner))
            body.append(f"<details open><summary>{esc(summary)}</summary>{content}</details>")
        elif kind == "h2":
            body.append(f'<h2 id="{esc(_slug(str(data)))}">{esc(str(data))}</h2>')
        elif kind in ("h1", "h3"):
            body.append(f"<{kind}>{esc(str(data))}</{kind}>")
        elif kind == "lp":
            label, text = data
            body.append(f"<p><strong>{esc(label)}:</strong> {esc(text)}</p>")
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
    return body


def _render_html(blocks: list[Block], language: str, title: str) -> str:
    esc = html.escape
    body = _html_parts(blocks)
    style = (
        "body{font:13px/1.5 system-ui,Segoe UI,sans-serif;color:#111;margin:24px}"
        "h1{font-size:22px}h2{font-size:17px;border-bottom:1px solid #ccc;padding-bottom:3px}"
        "h3{font-size:14px;margin-bottom:2px}pre{background:#f3f4f6;padding:8px;white-space:pre-wrap;"
        "word-break:break-word;font-size:12px}table{border-collapse:collapse;width:100%;font-size:12px}"
        "th,td{border:1px solid #ccc;padding:3px 6px;text-align:left;vertical-align:top}"
        "th{background:#f3f4f6}summary{cursor:pointer;font-weight:600;margin:6px 0}"
        "details{margin:4px 0 8px;padding:2px 8px;border:1px solid #e5e7eb;border-radius:4px}"
        "blockquote{margin:6px 0;padding:4px 10px;border-left:3px solid #999;"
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


def _severity_label(txt: dict[str, str], severity: str) -> str:
    return f"{SEVERITY_EMOJI.get(severity, '')} {txt.get(f'severity.{severity}', severity)}".strip()


def _totals_blocks(txt: dict[str, str], findings: list[dict[str, Any]]) -> list[Block]:
    counts = {sev: sum(1 for f in findings if f["severity"] == sev) for sev in SEVERITY_ORDER}
    rows = [[_severity_label(txt, sev), counts[sev]] for sev in SEVERITY_ORDER]
    return [("h3", txt["totals"]), ("table", ([txt["col.severity"], txt["col.count"]], rows))]


def _finding_inner(txt: dict[str, str], finding: dict[str, Any]) -> list[Block]:
    blocks: list[Block] = [
        ("kv", [(txt["technical"], finding["technical_term"])]),
        ("lp", (txt["explanation"], finding["explanation"])),
        ("lp", (txt["suggestion"], finding["suggestion"])),
    ]
    if finding.get("suggested_sql"):
        blocks.append(("lp", (txt["command"], "")))
        blocks.append(("code", finding["suggested_sql"]))
        if finding.get("suggested_sql_kind") == "intervention":
            blocks.append(("note", txt["command.intervention"]))
    docs = [f"{d.get('title') or d['url']}: {d['url']}" for d in finding.get("docs", [])]
    if docs:
        blocks.append(("lp", (txt["docs"], "")))
        blocks.append(("list", docs))
    return blocks


def _findings_blocks(txt: dict[str, str], findings: list[dict[str, Any]]) -> list[Block]:
    blocks: list[Block] = [("h2", f"{txt['findings']} ({len(findings)})")]
    if not findings:
        blocks.append(("p", txt["none"]))
        return blocks
    ordered = sorted(findings, key=lambda f: SEVERITY_ORDER.index(f["severity"]))
    blocks.append(
        (
            "table",
            (
                [txt["col.severity"], txt["col.object"], txt["col.finding"]],
                [[_severity_label(txt, f["severity"]), f["object"], f["title"]] for f in ordered],
            ),
        )
    )
    blocks.append(("note", txt["details.hint"]))
    for finding in ordered:
        label = _severity_label(txt, finding["severity"])
        summary = f"{label} · {finding['object']}: {finding['title']}"
        blocks.append(("details", (summary, _finding_inner(txt, finding))))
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


def _fmt_duration(value: int, unit: str, txt: dict[str, str]) -> str:
    seconds = value / 1000 if unit == "ms" else value
    if seconds < 1:
        return f"{value} ms"
    for size, label in ((86_400, "d"), (3_600, "h"), (60, "min")):
        if seconds >= size and seconds % size == 0:
            return f"{int(seconds // size)} {label}"
    return f"{seconds:g} s"


def _fmt_limit(lim: dict[str, Any], txt: dict[str, str]) -> str:
    value = lim.get("value")
    if value is None:
        return str(lim.get("raw", "—"))
    if lim["unit"] == "count":
        if value == 0 and lim["name"].startswith("tcp_keepalives"):
            return txt["server.osdefault"]
        return str(value)
    if lim.get("unlimited"):
        return txt["server.nolimit"]
    if value == 0 and lim["name"].startswith("tcp_keepalives"):
        return txt["server.osdefault"]
    return _fmt_duration(int(value), lim["unit"], txt)


def _server_blocks(txt: dict[str, str], info: dict[str, Any], language: str) -> list[Block]:
    limits = info.get("limits", [])
    rows = []
    for lim in limits:
        note = []
        if lim.get("risk"):
            note.append(txt[f"server.risk.{lim['risk']}"])
        if lim.get("needs_restart"):
            note.append(txt["server.restart"])
        rows.append(
            [
                lim["name"],
                _fmt_limit(lim, txt),
                lim["when"][language] + (" " + " ".join(note) if note else ""),
            ]
        )
    blocks: list[Block] = [
        ("h2", txt["server.limits"]),
        ("table", ([txt["col.limit"], txt["col.value"], txt["col.when"]], rows)),
    ]
    usage = info.get("connections", {})
    facts: list[tuple[str, str]] = [
        (txt["server.max"], str(usage.get("max") if usage.get("max") is not None else "—")),
        (
            txt["server.current"],
            str(usage.get("current") if usage.get("current") is not None else "—"),
        ),
    ]
    if usage.get("percent") is not None:
        facts.append((txt["server.percent"], f"{usage['percent']}%"))
    if usage.get("reserved") is not None:
        facts.append((txt["server.reserved"], str(usage["reserved"])))
    if usage.get("peak_source") == "none" or usage.get("peak") is None:
        facts.append((txt["server.peak"], txt["server.peak.none"]))
    else:
        key = "server.peak.server" if usage["peak_source"] == "server" else "server.peak.history"
        facts.append(
            (
                txt["server.peak"],
                txt[key].format(
                    peak=usage["peak"],
                    at=usage.get("peak_at") or "—",
                    since=usage.get("peak_since") or "—",
                ),
            )
        )
    blocks += [("h2", txt["server.connections"]), ("kv", facts)]
    if usage.get("near_limit"):
        blocks.append(("note", txt["server.warn"].format(pct=usage["warn_percent"])))
    overrides = info.get("overrides", [])
    if overrides:
        blocks += [
            ("h2", txt["server.overrides"]),
            (
                "table",
                (
                    [txt["col.scope"], txt["col.limit"], txt["col.value"]],
                    [
                        [
                            " / ".join(p for p in (o["role"], o["database"]) if p),
                            o["name"],
                            o["value"],
                        ]
                        for o in overrides
                    ],
                ),
            ),
        ]
    if not info.get("overrides_readable", True):
        blocks.append(("note", txt["server.overrides.unreadable"]))
    return blocks


def _users_blocks(
    txt: dict[str, str], info: dict[str, Any], aborted: dict[str, Any] | None
) -> list[Block]:
    users = info.get("users", [])
    shown = users[:MAX_TABLE_ROWS]
    since = info.get("counted_since") or info.get("observed_since") or "—"
    counts = info.get("counts", {})
    blocks: list[Block] = [
        ("h2", f"{txt['users.title']} ({len(users)})"),
        (
            "p",
            txt["users.since"].format(since=since, days=info.get("limit_days", "—"))
            + " "
            + txt["users.counts"].format(
                active=counts.get("active", 0),
                idle=counts.get("idle", 0),
                inactive=counts.get("inactive", 0),
                unknown=counts.get("unknown", 0),
            ),
        ),
    ]
    if info.get("observed_since"):
        blocks.append(
            (
                "note",
                txt["users.observed"].format(
                    n=info.get("snapshots", 0), since=info["observed_since"]
                ),
            )
        )
    for code in info.get("warnings", []):
        blocks.append(("note", txt[f"users.warning.{code}"]))
    if info.get("howto"):
        blocks.append(("note", txt["users.howto"].format(howto=info["howto"])))
    rows = []
    for u in shown:
        last = u.get("last_active_at") or (
            txt["users.sinceCounters"] if u["state"] == "active" else "—"
        )
        if u.get("never_seen") and u["state"] == "inactive":
            last = txt["users.neverSeen"].format(since=info.get("counted_since") or "—")
        rows.append(
            [
                u["user"],
                ", ".join(u.get("hosts", [])),
                txt[f"state.{u['state']}"],
                last,
                u.get("interactions"),
                u.get("connections"),
                u.get("connected_now"),
            ]
        )
    blocks.append(
        (
            "table",
            (
                [
                    txt["col.user"],
                    txt["col.hosts"],
                    txt["col.state"],
                    txt["col.last"],
                    txt["col.interactions"],
                    txt["col.connections"],
                    txt["col.now"],
                ],
                rows,
            ),
        )
    )
    if len(users) > len(shown):
        blocks.append(("note", txt["truncated"]))
    if aborted is not None:
        blocks += _aborted_blocks(txt, aborted)
    return blocks


def _aborted_blocks(txt: dict[str, str], log: dict[str, Any]) -> list[Block]:
    if not log.get("available"):
        return [
            ("h2", txt["users.aborted"]),
            ("note", txt["users.errorlog.unavailable"].format(reason=log.get("reason") or "—")),
        ]
    rows = []
    for item in log.get("by_user", []):
        reasons = ", ".join(
            f"{txt.get('users.reason.' + key, key)} ({count})"
            for key, count in item["reasons"].items()
        )
        rows.append([item["user"], item["aborted"], reasons])
    return [
        ("h2", txt["users.aborted"]),
        (
            "table",
            (
                [
                    txt["users.aborted.user"],
                    txt["users.aborted.count"],
                    txt["users.aborted.reason"],
                ],
                rows,
            ),
        ),
    ]


def _collapse_long_table(txt: dict[str, str], block: Block) -> Block:
    kind, data = block
    if kind == "table" and len(data[1]) > COLLAPSE_ROWS:
        return ("details", (f"{len(data[1])} {txt['rows.label']}", [block]))
    return block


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
    if result and "findings" in result:
        blocks.append(("h2", txt["summary"]))
        blocks.append(
            (
                "p",
                txt["summary.value"].format(
                    findings=len(findings), rules=result.get("rules_run", 0)
                ),
            )
        )
        blocks += _totals_blocks(txt, findings)
    blocks += _unread_blocks(data, txt)
    show_findings = (result and "findings" in result) or data.tab == "overview"
    blocks += _findings_blocks(txt, findings) if show_findings else []
    if data.tab == "tables-indexes" and result.get("inventory"):
        blocks += _tables_blocks(txt, result["inventory"])
    elif data.tab == "clients" and result.get("clients"):
        blocks += _clients_blocks(txt, result["clients"])
    elif data.tab == "access-log" and result.get("access_log"):
        blocks += _access_blocks(txt, result["access_log"])
    elif data.tab == "server" and result.get("server"):
        blocks += _server_blocks(txt, result["server"], language)
    elif data.tab == "users" and result.get("users"):
        blocks += _users_blocks(txt, result["users"], data.extra.get("error_log"))
    blocks = [_collapse_long_table(txt, block) for block in blocks]
    # índice logo depois do cabeçalho: um link para cada seção (h2)
    sections = [str(d) for k, d in blocks if k == "h2"]
    if len(sections) > 1:
        position = next(i for i, (k, _) in enumerate(blocks) if k == "h2")
        blocks.insert(position, ("h2", txt["toc"]))
        blocks.insert(position + 1, ("toc", [h for h in sections if h != txt["toc"]]))
    blocks.append(("note", txt["footer"]))
    return {
        "filename": report_filename(conn["name"], data.tab, data.generated_at),
        "markdown": _render_markdown(blocks),
        "html": _render_html(blocks, language, title),
        "title": title,
    }
