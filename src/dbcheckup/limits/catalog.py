"""Catálogo dos limites do app.

Aqui ficam os limites que o app usa fora das regras do pacote (inventário, selos de uso recente).
Os limites das regras vêm do campo `params` de cada regra e entram na mesma lista.
Cada limite tem um padrão; o usuário muda o valor global ou por conexão.
"""

from __future__ import annotations

from typing import Any, TypedDict

ACTIVE_DAYS = "active_days"
INACTIVITY_DAYS = "inactivity_days"
STALE_STATS_DAYS = "stale_stats_days"
FRAGMENTATION_MIN_MB = "fragmentation_min_mb"
FRAGMENTATION_MIN_PCT = "fragmentation_min_pct"
RULE_TIMEOUT_S = "rule_timeout_s"
EDITOR_TIMEOUT_S = "editor_timeout_s"
CONNECTIONS_WARN_PCT = "connections_warn_pct"
USER_INACTIVITY_DAYS = "user_inactivity_days"
COUNTERS_MIN_AGE_DAYS = "counters_min_age_days"
SESSION_DURATION_MARGIN_PCT = "session_duration_margin_pct"


class Texts(TypedDict):
    pt: str
    en: str


class ParamDef(TypedDict):
    id: str
    group: str
    label: Texts
    explanation: Texts
    unit: str
    default: float
    min: float
    max: float
    # quanto vale 1 unidade do limite na unidade da coluna que a regra compara (padrão 1)
    factor: float
    source: str  # "app" ou "rule"


GROUP_USE = "use"
GROUP_MAINTENANCE = "maintenance"
GROUP_SESSIONS = "sessions"
GROUP_TABLES = "tables"
GROUP_INDEXES = "indexes"
GROUP_LOCKS = "locks"
GROUP_PERFORMANCE = "performance"
GROUPS = (
    GROUP_PERFORMANCE,
    GROUP_USE,
    GROUP_MAINTENANCE,
    GROUP_SESSIONS,
    GROUP_TABLES,
    GROUP_INDEXES,
    GROUP_LOCKS,
)

APP_PARAMS: tuple[ParamDef, ...] = (
    {
        "id": RULE_TIMEOUT_S,
        "group": GROUP_PERFORMANCE,
        "label": {"pt": "Tempo limite de cada regra (s)", "en": "Time limit per rule (s)"},
        "explanation": {
            "pt": (
                "Se a consulta de uma regra passar deste tempo, só aquela regra vira um aviso "
                "e o diagnóstico continua com as outras."
            ),
            "en": (
                "If a rule's query takes longer than this, only that rule becomes a warning "
                "and the diagnostic goes on with the others."
            ),
        },
        "unit": "s",
        "default": 15,
        "min": 1,
        "max": 120,
        "factor": 1,
        "source": "app",
    },
    {
        "id": EDITOR_TIMEOUT_S,
        "group": GROUP_PERFORMANCE,
        "label": {
            "pt": "Tempo limite do Editor SQL (s; 0 = sem limite)",
            "en": "SQL editor time limit (s; 0 = no limit)",
        },
        "explanation": {
            "pt": (
                "Um comando do Editor SQL que passar deste tempo é interrompido. Com 0 o app "
                "não impõe limite: o comando roda até terminar ou até você apertar Parar, e só "
                "vale o limite do próprio servidor, se houver (max_execution_time no MySQL, só "
                "para SELECT; statement_timeout no PostgreSQL)."
            ),
            "en": (
                "A SQL editor command that runs longer than this is stopped. With 0 the app sets "
                "no limit: the command runs until it ends or until you press Stop, and only the "
                "server's own limit applies, if any (max_execution_time on MySQL, SELECT only; "
                "statement_timeout on PostgreSQL)."
            ),
        },
        "unit": "s",
        "default": 60,
        "min": 0,
        "max": 86400,
        "factor": 1,
        "source": "app",
    },
    {
        "id": CONNECTIONS_WARN_PCT,
        "group": GROUP_SESSIONS,
        "label": {
            "pt": "Aviso de conexões em uso (%)",
            "en": "Connections in use warning (%)",
        },
        "explanation": {
            "pt": (
                "Na aba Servidor, avisa quando as sessões de agora passam desta porcentagem "
                "do máximo de conexões configurado."
            ),
            "en": (
                "On the Server tab, warns when the current sessions exceed this percentage "
                "of the configured maximum connections."
            ),
        },
        "unit": "%",
        "default": 80,
        "min": 1,
        "max": 100,
        "factor": 1,
        "source": "app",
    },
    {
        "id": SESSION_DURATION_MARGIN_PCT,
        "group": GROUP_SESSIONS,
        "label": {
            "pt": "Margem da duração em relação ao limite do servidor (%)",
            "en": "Duration margin around the server limit (%)",
        },
        "explanation": {
            "pt": (
                "Na aba Sessões, o filtro de Duração compara cada sessão com o limite de tempo do "
                "servidor (max_execution_time e wait_timeout no MySQL; idle_session_timeout, "
                "idle_in_transaction_session_timeout ou statement_timeout no PostgreSQL), com "
                "esta margem para mais e para menos. Se o servidor não limita a sessão ativa ou "
                "a transação parada, vale o limite de Consulta longa ou de Sessão parada com "
                "transação daqui."
            ),
            "en": (
                "On the Sessions tab, the Duration filter compares each session with the server "
                "time limit (max_execution_time and wait_timeout on MySQL; idle_session_timeout, "
                "idle_in_transaction_session_timeout or statement_timeout on PostgreSQL), with "
                "this margin above and below. If the server does not limit active sessions or "
                "idle transactions, the Long query or Idle session with transaction limit from "
                "here applies."
            ),
        },
        "unit": "%",
        "default": 20,
        "min": 1,
        "max": 100,
        "factor": 1,
        "source": "app",
    },
    {
        "id": COUNTERS_MIN_AGE_DAYS,
        "group": GROUP_USE,
        "label": {
            "pt": "Idade mínima dos contadores (dias)",
            "en": "Minimum counter age (days)",
        },
        "explanation": {
            "pt": (
                "Achados que dependem dos contadores do servidor (índice sem uso, tabela lida "
                "inteira) avisam que os contadores são recentes quando acumulam há menos "
                "que isso. O padrão é 7 dias."
            ),
            "en": (
                "Findings that depend on the server counters (unused index, full table read) "
                "warn that the counters are recent when they have been accumulating for less "
                "than this. The default is 7 days."
            ),
        },
        "unit": "days",
        "default": 7,
        "min": 0,
        "max": 3650,
        "factor": 1,
        "source": "app",
    },
    {
        "id": USER_INACTIVITY_DAYS,
        "group": GROUP_SESSIONS,
        "label": {
            "pt": "Usuário inativo (dias sem atividade)",
            "en": "Inactive user (days without activity)",
        },
        "explanation": {
            "pt": (
                "Na aba Usuários e Acessos, uma conta sem nenhuma atividade há mais que "
                "isso aparece como sem uso. O padrão é 2 meses (60 dias)."
            ),
            "en": (
                "On the Users and Access tab, an account with no activity for longer than "
                "this shows as unused. The default is 2 months (60 days)."
            ),
        },
        "unit": "days",
        "default": 60,
        "min": 7,
        "max": 3650,
        "factor": 1,
        "source": "app",
    },
    {
        "id": INACTIVITY_DAYS,
        "group": GROUP_USE,
        "label": {"pt": "Inatividade (dias sem uso)", "en": "Inactivity (days without use)"},
        "explanation": {
            "pt": (
                "Uma tabela ou índice sem nenhum uso há mais que isso é marcado como "
                "inativo. O padrão é 2 meses (60 dias)."
            ),
            "en": (
                "A table or index with no use for longer than this is marked inactive. "
                "The default is 2 months (60 days)."
            ),
        },
        "unit": "days",
        "default": 60,
        "min": 7,
        "max": 3650,
        "factor": 1,
        "source": "app",
    },
    {
        "id": ACTIVE_DAYS,
        "group": GROUP_USE,
        "label": {"pt": "Ativa (dias desde o último uso)", "en": "Active (days since last use)"},
        "explanation": {
            "pt": (
                "Usada dentro deste prazo, a tabela ou o índice aparece como ativo. "
                "Entre este prazo e o de inatividade aparece como parado."
            ),
            "en": (
                "Used within this period, a table or index shows as active. Between "
                "this and the inactivity limit it shows as idle."
            ),
        },
        "unit": "days",
        "default": 30,
        "min": 1,
        "max": 3650,
        "factor": 1,
        "source": "app",
    },
    {
        "id": STALE_STATS_DAYS,
        "group": GROUP_MAINTENANCE,
        "label": {
            "pt": "Estatísticas antigas (dias)",
            "en": "Stale statistics (days)",
        },
        "explanation": {
            "pt": "MySQL: estatísticas do otimizador mais velhas que isso pedem ANALYZE TABLE.",
            "en": "MySQL: optimizer statistics older than this call for ANALYZE TABLE.",
        },
        "unit": "days",
        "default": 30,
        "min": 1,
        "max": 3650,
        "factor": 1,
        "source": "app",
    },
    {
        "id": FRAGMENTATION_MIN_MB,
        "group": GROUP_MAINTENANCE,
        "label": {
            "pt": "Fragmentação: espaço livre mínimo (MB)",
            "en": "Fragmentation: minimum free space (MB)",
        },
        "explanation": {
            "pt": (
                "MySQL: só aponta fragmentação quando o espaço livre preso na tabela passa disso."
            ),
            "en": (
                "MySQL: only flags fragmentation when the free space stuck in the table "
                "exceeds this."
            ),
        },
        "unit": "MB",
        "default": 100,
        "min": 0,
        "max": 10_000_000,
        "factor": 1_048_576,
        "source": "app",
    },
    {
        "id": FRAGMENTATION_MIN_PCT,
        "group": GROUP_MAINTENANCE,
        "label": {
            "pt": "Fragmentação: % livre mínimo",
            "en": "Fragmentation: minimum % free",
        },
        "explanation": {
            "pt": (
                "MySQL: só aponta fragmentação quando a parte livre da tabela passa "
                "desta porcentagem."
            ),
            "en": (
                "MySQL: only flags fragmentation when the free share of the table "
                "exceeds this percentage."
            ),
        },
        "unit": "%",
        "default": 20,
        "min": 1,
        "max": 100,
        "factor": 1,
        "source": "app",
    },
)


def app_params() -> list[ParamDef]:
    return [dict(p) for p in APP_PARAMS]  # type: ignore[misc]


def rule_param_defs(rules: list[dict[str, Any]]) -> list[ParamDef]:
    """Limites declarados em `params` pelas regras, sem repetir o mesmo id."""
    found: dict[str, ParamDef] = {}
    for rule in rules:
        for p in rule.get("params", []):
            if p["id"] in found:
                continue
            found[p["id"]] = {
                "id": p["id"],
                "group": p.get("group", GROUP_TABLES),
                "label": p["label"],
                "explanation": p.get("explanation", p["label"]),
                "unit": p.get("unit", ""),
                "default": p["default"],
                "min": p.get("min", 0),
                "max": p.get("max", 1e12),
                "factor": p.get("factor", 1),
                "source": "rule",
            }
    return list(found.values())


def merge_params(app: list[ParamDef], from_rules: list[ParamDef]) -> list[ParamDef]:
    """Lista única: o catálogo do app vence quando o id é o mesmo."""
    ids = {p["id"] for p in app}
    return [*app, *[p for p in from_rules if p["id"] not in ids]]
