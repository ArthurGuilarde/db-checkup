"""Implantação guiada da auditoria (ADR-008).

Monta, a partir da prontidão já lida (`audit.readiness`), o plano do que falta: cada item é

- `apply`: comandos exatos que o app pode rodar como intervenção confirmada (modo seguro
  desligado, `findings.run`), por exemplo a tabela de trilha e os triggers das tabelas críticas;
- `manual`: o que exige reinício ou acesso ao servidor (pgaudit, audit plugin, fuso, contas):
  vira passo a passo, nunca execução.

Sem acesso a banco: o que depende do banco (colunas das tabelas, no MySQL) chega pronto.
"""

from __future__ import annotations

import re
from collections.abc import Mapping
from typing import Any, Literal, TypedDict

from dbcheckup.audit.readiness import TABLES_RULE_SUFFIX

AUDIT_SCHEMA = "dbcheckup_audit"
AUDIT_TABLE = "tb_auditoria"
PG_FUNCTION = "fn_auditar"
PG_TRIGGER = "tg_auditoria"
#: colunas do padrão da trilha: quem, quando, de onde, o quê (antes/depois) e resultado
TRAIL_COLUMNS = (
    "nm_usuario",
    "dh_evento",
    "nm_host",
    "nm_aplicacao",
    "nm_esquema",
    "nm_tabela",
    "tp_acao",
    "vl_antes",
    "vl_depois",
    "st_resultado",
    "qt_linhas",
)
MYSQL_TRIGGER_MAX = 64
MAX_OBJECTS_SHOWN = 8
PGAUDIT_LOG = "write, ddl, role"
PG_SERVER_RULE = "postgresql.audit.server_audit_missing"
MYSQL_SERVER_RULE = "mysql.audit.server_audit_missing"

Kind = Literal["apply", "manual"]


class RolloutItem(TypedDict):
    id: str
    kind: Kind
    title: str
    description: str
    #: comandos exatos (kind=apply); vazio no passo a passo
    statements: list[str]
    #: passos para fazer fora do app (kind=manual); vazio nos itens aplicáveis
    steps: list[str]
    #: regras da prontidão que este item resolve
    rule_ids: list[str]
    object: str


class RolloutPlan(TypedDict):
    engine: str
    items: list[RolloutItem]
    #: tabelas críticas que o plano cobre com trigger
    tables: list[str]


def _q(engine: str, name: str) -> str:
    if engine == "mysql":
        return "`" + name.replace("`", "``") + "`"
    return '"' + name.replace('"', '""') + '"'


def split_key(key: str) -> tuple[str, str]:
    """ "schema.tabela" -> (schema, tabela); o nome da tabela pode ter ponto, o do schema não."""
    schema, _, table = key.partition(".")
    return schema, table


# --- PostgreSQL ------------------------------------------------------------------------------


def pg_trail_statements() -> list[str]:
    schema = _q("postgresql", AUDIT_SCHEMA)
    table = f"{schema}.{_q('postgresql', AUDIT_TABLE)}"
    return [
        f"CREATE SCHEMA IF NOT EXISTS {schema}",
        f"CREATE TABLE IF NOT EXISTS {table} (\n"
        "  id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,\n"
        "  nm_usuario text NOT NULL,\n"
        "  dh_evento timestamptz NOT NULL DEFAULT clock_timestamp(),\n"
        "  nm_host text,\n"
        "  nm_aplicacao text,\n"
        "  nm_esquema text NOT NULL,\n"
        "  nm_tabela text NOT NULL,\n"
        "  tp_acao text NOT NULL,\n"
        "  vl_antes jsonb,\n"
        "  vl_depois jsonb,\n"
        "  st_resultado text NOT NULL DEFAULT 'ok',\n"
        "  qt_linhas bigint NOT NULL DEFAULT 1\n"
        ")",
        f"CREATE INDEX IF NOT EXISTS ix_{AUDIT_TABLE}_evento ON {table} (dh_evento DESC)",
        f"REVOKE ALL ON {table} FROM PUBLIC",
    ]


def pg_function_statement() -> str:
    schema = _q("postgresql", AUDIT_SCHEMA)
    table = f"{schema}.{_q('postgresql', AUDIT_TABLE)}"
    return (
        f"CREATE OR REPLACE FUNCTION {schema}.{PG_FUNCTION}() RETURNS trigger\n"
        "LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, pg_temp AS $audit$\n"
        "BEGIN\n"
        f"  INSERT INTO {table} (nm_usuario, dh_evento, nm_host, nm_aplicacao, nm_esquema,\n"
        "    nm_tabela, tp_acao, vl_antes, vl_depois, st_resultado, qt_linhas)\n"
        "  VALUES (session_user, clock_timestamp(), coalesce(host(inet_client_addr()), 'local'),\n"
        "    nullif(current_setting('application_name', true), ''), TG_TABLE_SCHEMA,\n"
        "    TG_TABLE_NAME, TG_OP,\n"
        "    CASE WHEN TG_OP IN ('UPDATE', 'DELETE') THEN to_jsonb(OLD) END,\n"
        "    CASE WHEN TG_OP IN ('INSERT', 'UPDATE') THEN to_jsonb(NEW) END, 'ok', 1);\n"
        "  RETURN NULL;\n"
        "END\n"
        "$audit$"
    )


def pg_trigger_statements(key: str) -> list[str]:
    schema, table = split_key(key)
    fn = f"{_q('postgresql', AUDIT_SCHEMA)}.{PG_FUNCTION}"
    target = f"{_q('postgresql', schema)}.{_q('postgresql', table)}"
    return [
        f"CREATE OR REPLACE TRIGGER {PG_TRIGGER} AFTER INSERT OR UPDATE OR DELETE ON {target}\n"
        f"FOR EACH ROW EXECUTE FUNCTION {fn}()"
    ]


def pg_pgaudit_statements() -> list[str]:
    return [
        "CREATE EXTENSION IF NOT EXISTS pgaudit",
        f"ALTER SYSTEM SET pgaudit.log = '{PGAUDIT_LOG}'",
        "SELECT pg_reload_conf()",
    ]


# --- MySQL -----------------------------------------------------------------------------------


def mysql_trail_statements() -> list[str]:
    schema = _q("mysql", AUDIT_SCHEMA)
    return [
        f"CREATE DATABASE IF NOT EXISTS {schema}",
        f"CREATE TABLE IF NOT EXISTS {schema}.{_q('mysql', AUDIT_TABLE)} (\n"
        "  id BIGINT AUTO_INCREMENT PRIMARY KEY,\n"
        "  nm_usuario VARCHAR(128) NOT NULL,\n"
        "  dh_evento DATETIME(3) NOT NULL DEFAULT (UTC_TIMESTAMP(3)),\n"
        "  nm_host VARCHAR(255),\n"
        "  nm_aplicacao VARCHAR(255),\n"
        "  nm_esquema VARCHAR(64) NOT NULL,\n"
        "  nm_tabela VARCHAR(64) NOT NULL,\n"
        "  tp_acao VARCHAR(10) NOT NULL,\n"
        "  vl_antes JSON,\n"
        "  vl_depois JSON,\n"
        "  st_resultado VARCHAR(20) NOT NULL DEFAULT 'ok',\n"
        "  qt_linhas BIGINT NOT NULL DEFAULT 1,\n"
        "  KEY ix_tb_auditoria_evento (dh_evento)\n"
        ")",
    ]


def mysql_trigger_name(table: str, action: str) -> str:
    suffix = f"_{action}"
    return f"tg_aud_{table}"[: MYSQL_TRIGGER_MAX - len(suffix)] + suffix


def _mysql_json(row: str, columns: list[str]) -> str:
    pairs = ", ".join(
        f"'{c.replace(chr(39), chr(39) * 2)}', {row}.{_q('mysql', c)}" for c in columns
    )
    return f"JSON_OBJECT({pairs})"


def mysql_trigger_statements(key: str, columns: list[str]) -> list[str]:
    """Remove e recria os três triggers (INSERT, UPDATE, DELETE) da tabela."""
    schema, table = split_key(key)
    target = f"{_q('mysql', schema)}.{_q('mysql', table)}"
    trail = f"{_q('mysql', AUDIT_SCHEMA)}.{_q('mysql', AUDIT_TABLE)}"
    base = (
        f"INSERT INTO {trail} (nm_usuario, nm_host, nm_aplicacao, nm_esquema, nm_tabela, "
        "tp_acao, vl_antes, vl_depois, st_resultado, qt_linhas) VALUES ("
        "SUBSTRING_INDEX(USER(), '@', 1), SUBSTRING_INDEX(USER(), '@', -1), "
        "(SELECT ATTR_VALUE FROM performance_schema.session_connect_attrs "
        "WHERE PROCESSLIST_ID = CONNECTION_ID() AND ATTR_NAME = 'program_name'), "
        f"'{schema.replace(chr(39), chr(39) * 2)}', '{table.replace(chr(39), chr(39) * 2)}', "
    )
    old = _mysql_json("OLD", columns)
    new = _mysql_json("NEW", columns)
    variants = (
        ("INSERT", "ins", "NULL", new),
        ("UPDATE", "upd", old, new),
        ("DELETE", "del", old, "NULL"),
    )
    drops: list[str] = []
    creates: list[str] = []
    for action, short, before, after in variants:
        name = f"{_q('mysql', schema)}.{_q('mysql', mysql_trigger_name(table, short))}"
        drops.append(f"DROP TRIGGER IF EXISTS {name}")
        creates.append(
            f"CREATE TRIGGER {name} AFTER {action} ON {target} FOR EACH ROW "
            f"{base}'{action}', {before}, {after}, 'ok', 1)"
        )
    return [*drops, *creates]


# --- Textos ----------------------------------------------------------------------------------

TEXTS: dict[str, dict[str, str]] = {
    "pt": {
        "trail.title": "Criar a tabela de trilha de auditoria",
        "trail.desc": (
            "Cria {table} no padrão nm_usuario, dh_evento, nm_host, nm_aplicacao, tp_acao, "
            "vl_antes, vl_depois, st_resultado e qt_linhas. É onde os triggers gravam quem fez "
            "o quê, quando e de onde."
        ),
        "fn.title": "Criar a função que grava a trilha",
        "fn.desc": (
            "Função de trigger que grava cada INSERT, UPDATE e DELETE na tabela de trilha, "
            "com o valor antes e depois."
        ),
        "trigger.title": "Criar o trigger de auditoria em {table}",
        "trigger.desc": (
            "Grava na trilha toda mudança de linhas de {table}: usuário, hora, origem, ação, "
            "valor antes e depois."
        ),
        "pgaudit.title": "Ativar e configurar o pgaudit",
        "pgaudit.desc": (
            "Cria a extensão e define pgaudit.log = '{log}', recarregando a configuração."
        ),
        "pgaudit.install.title": "Instalar o pgaudit no servidor",
        "pgaudit.install.desc": "O pgaudit precisa ser carregado na subida do servidor.",
        "mysql.audit.title": "Instalar e configurar a auditoria do servidor",
        "mysql.audit.desc": "O plugin de auditoria é instalado e configurado no servidor.",
        "accounts.title": "Separar contas nominais",
        "accounts.desc": "Contas compartilhadas impedem saber quem fez o quê: {objects}.",
        "app.title": "Identificar a aplicação nas conexões",
        "app.desc": "Conexões sem nome de aplicação escondem de onde veio o comando: {objects}.",
        "clock.title": "Padronizar o relógio e o fuso",
        "clock.desc": "Fuso diferente entre o banco e o log atrapalha cruzar horários: {objects}.",
        "pg.pgaudit.install": (
            "Instale o pacote do pgaudit no servidor (ex.: apt install postgresql-17-pgaudit)."
        ),
        "pg.pgaudit.preload": (
            "Em postgresql.conf, inclua pgaudit em shared_preload_libraries "
            "(shared_preload_libraries = 'pgaudit')."
        ),
        "pg.pgaudit.restart": "Reinicie o PostgreSQL (o pgaudit só carrega na subida).",
        "pg.pgaudit.again": "Volte a esta tela e atualize: o app passa a oferecer CREATE EXTENSION.",
        "my.audit.edition": (
            "O MySQL Community não traz o plugin audit_log; ele vem no MySQL Enterprise ou em "
            "alternativas (Percona Server audit_log, plugin server_audit do MariaDB). "
            "Escolha uma e instale o pacote no servidor."
        ),
        "my.audit.install": (
            "Com o plugin disponível: INSTALL PLUGIN audit_log SONAME 'audit_log.so'."
        ),
        "my.audit.config": (
            "No my.cnf, em [mysqld], defina audit_log_policy = ALL (e audit_log_format = JSON "
            "se a edição aceitar) para registrar quem, o quê e o resultado."
        ),
        "my.audit.restart": "Reinicie o MySQL e atualize esta tela para conferir.",
        "accounts.1": "Crie uma conta nominal para cada pessoa e cada aplicação, com o mínimo de privilégios.",
        "accounts.2": "Troque as conexões das pessoas e aplicações para as contas novas.",
        "accounts.3": "Deixe a conta genérica só para emergências e retire o acesso de quem não precisa.",
        "app.1": "Defina application_name (PostgreSQL) ou o atributo program_name (MySQL) no driver de cada aplicação.",
        "app.2": "No PostgreSQL, inclua %a no log_line_prefix para o nome aparecer no log.",
        "clock.1": "Padronize em UTC: TimeZone/log_timezone (PostgreSQL) ou time_zone/log_timestamps (MySQL).",
        "clock.2": "Mantenha o relógio do servidor sincronizado por NTP (chrony ou systemd-timesyncd).",
    },
    "en": {
        "trail.title": "Create the audit trail table",
        "trail.desc": (
            "Creates {table} in the standard nm_usuario, dh_evento, nm_host, nm_aplicacao, "
            "tp_acao, vl_antes, vl_depois, st_resultado and qt_linhas. This is where the "
            "triggers record who did what, when and from where."
        ),
        "fn.title": "Create the function that writes the trail",
        "fn.desc": (
            "Trigger function that records every INSERT, UPDATE and DELETE in the trail table, "
            "with the value before and after."
        ),
        "trigger.title": "Create the audit trigger on {table}",
        "trigger.desc": (
            "Records every row change of {table} in the trail: user, time, origin, action, "
            "value before and after."
        ),
        "pgaudit.title": "Enable and configure pgaudit",
        "pgaudit.desc": (
            "Creates the extension and sets pgaudit.log = '{log}', reloading the configuration."
        ),
        "pgaudit.install.title": "Install pgaudit on the server",
        "pgaudit.install.desc": "pgaudit has to be loaded when the server starts.",
        "mysql.audit.title": "Install and configure the server audit",
        "mysql.audit.desc": "The audit plugin is installed and configured on the server.",
        "accounts.title": "Split into named accounts",
        "accounts.desc": "Shared accounts make it impossible to tell who did what: {objects}.",
        "app.title": "Identify the application on connections",
        "app.desc": "Connections without an application name hide where a command came from: {objects}.",
        "clock.title": "Standardize the clock and time zone",
        "clock.desc": "A different time zone between the database and the log breaks time matching: {objects}.",
        "pg.pgaudit.install": (
            "Install the pgaudit package on the server (e.g. apt install postgresql-17-pgaudit)."
        ),
        "pg.pgaudit.preload": (
            "In postgresql.conf, add pgaudit to shared_preload_libraries "
            "(shared_preload_libraries = 'pgaudit')."
        ),
        "pg.pgaudit.restart": "Restart PostgreSQL (pgaudit only loads at startup).",
        "pg.pgaudit.again": "Come back to this screen and refresh: the app then offers CREATE EXTENSION.",
        "my.audit.edition": (
            "MySQL Community does not ship the audit_log plugin; it comes with MySQL Enterprise "
            "or alternatives (Percona Server audit_log, MariaDB server_audit plugin). "
            "Pick one and install its package on the server."
        ),
        "my.audit.install": (
            "With the plugin available: INSTALL PLUGIN audit_log SONAME 'audit_log.so'."
        ),
        "my.audit.config": (
            "In my.cnf, under [mysqld], set audit_log_policy = ALL (and audit_log_format = JSON "
            "if the edition supports it) to record who, what and the result."
        ),
        "my.audit.restart": "Restart MySQL and refresh this screen to check.",
        "accounts.1": "Create a named account for each person and each application, with minimal privileges.",
        "accounts.2": "Switch people's and applications' connections to the new accounts.",
        "accounts.3": "Keep the generic account for emergencies only and remove access from who does not need it.",
        "app.1": "Set application_name (PostgreSQL) or the program_name attribute (MySQL) in each application's driver.",
        "app.2": "On PostgreSQL, add %a to log_line_prefix so the name shows in the log.",
        "clock.1": "Standardize on UTC: TimeZone/log_timezone (PostgreSQL) or time_zone/log_timestamps (MySQL).",
        "clock.2": "Keep the server clock synchronized by NTP (chrony or systemd-timesyncd).",
    },
}


def _item(  # noqa: PLR0913, PLR0917
    item_id: str,
    kind: Kind,
    title: str,
    description: str,
    rule_ids: list[str],
    statements: list[str] | None = None,
    steps: list[str] | None = None,
    obj: str = "",
) -> RolloutItem:
    return {
        "id": item_id,
        "kind": kind,
        "title": title,
        "description": description,
        "statements": statements or [],
        "steps": steps or [],
        "rule_ids": rule_ids,
        "object": obj,
    }


def _missing(result: Mapping[str, Any]) -> list[Mapping[str, Any]]:
    seen: set[tuple[str, str]] = set()
    found: list[Mapping[str, Any]] = []
    for question in result.get("questions", []):
        for item in question.get("missing", []):
            key = (item.get("rule_id", ""), item.get("object", ""))
            if key not in seen:
                seen.add(key)
                found.append(item)
    return found


def _objects(items: list[Mapping[str, Any]]) -> str:
    names = [str(i["object"]) for i in items if i.get("object")]
    shown = ", ".join(names[:MAX_OBJECTS_SHOWN])
    return shown + (
        f" (+{len(names) - MAX_OBJECTS_SHOWN})" if len(names) > MAX_OBJECTS_SHOWN else ""
    )


def build_plan(
    engine: str,
    result: Mapping[str, Any],
    columns: Mapping[str, list[str]] | None = None,
    language: str = "pt",
) -> RolloutPlan:
    """O plano de implantação a partir do que a prontidão apontou como faltando.

    `columns` (MySQL) traz as colunas de cada tabela crítica ("schema.tabela"), para o JSON de
    antes e depois dos triggers. Tabela sem colunas lidas fica de fora do plano.
    """
    lang = language if language in TEXTS else "pt"
    txt = TEXTS[lang]
    mysql = engine == "mysql"
    items: list[RolloutItem] = []
    missing = _missing(result)
    tables = [
        str(m["object"])
        for m in missing
        if str(m["rule_id"]).endswith(TABLES_RULE_SUFFIX) and m["kind"] == "finding" and m["object"]
    ]
    covered: list[str] = []
    trail = f"{AUDIT_SCHEMA}.{AUDIT_TABLE}"
    if tables:
        rule = [f"{engine}.{TABLES_RULE_SUFFIX}"]
        items.append(
            _item(
                "trail_table",
                "apply",
                txt["trail.title"],
                txt["trail.desc"].format(table=trail),
                rule,
                mysql_trail_statements() if mysql else pg_trail_statements(),
                obj=trail,
            )
        )
        if not mysql:
            items.append(
                _item(
                    "trail_function",
                    "apply",
                    txt["fn.title"],
                    txt["fn.desc"],
                    rule,
                    [pg_function_statement()],
                    obj=f"{AUDIT_SCHEMA}.{PG_FUNCTION}",
                )
            )
        for key in tables:
            if mysql:
                cols = (columns or {}).get(key) or []
                if not cols:
                    continue
                statements = mysql_trigger_statements(key, cols)
            else:
                statements = pg_trigger_statements(key)
            covered.append(key)
            items.append(
                _item(
                    f"trigger:{key}",
                    "apply",
                    txt["trigger.title"].format(table=key),
                    txt["trigger.desc"].format(table=key),
                    rule,
                    statements,
                    obj=key,
                )
            )
    items.extend(_server_items(engine, missing, txt))
    for rule_suffix, key, steps in (
        ("shared_accounts", "accounts", ["accounts.1", "accounts.2", "accounts.3"]),
        ("application_name_missing", "app", ["app.1", "app.2"]),
        ("clock_timezone", "clock", ["clock.1", "clock.2"]),
    ):
        found = [m for m in missing if str(m["rule_id"]).endswith(f"audit.{rule_suffix}")]
        if found:
            items.append(
                _item(
                    f"manual:{key}",
                    "manual",
                    txt[f"{key}.title"],
                    txt[f"{key}.desc"].format(objects=_objects(found)),
                    sorted({str(m["rule_id"]) for m in found}),
                    steps=[txt[s] for s in steps],
                )
            )
    return {"engine": engine, "items": items, "tables": covered}


def _server_items(
    engine: str, missing: list[Mapping[str, Any]], txt: dict[str, str]
) -> list[RolloutItem]:
    rule_id = MYSQL_SERVER_RULE if engine == "mysql" else PG_SERVER_RULE
    found = [m for m in missing if m["rule_id"] == rule_id]
    if not found:
        return []
    if engine == "mysql":
        return [
            _item(
                "manual:server_audit",
                "manual",
                txt["mysql.audit.title"],
                txt["mysql.audit.desc"],
                [rule_id],
                steps=[
                    txt[k]
                    for k in (
                        "my.audit.edition",
                        "my.audit.install",
                        "my.audit.config",
                        "my.audit.restart",
                    )
                ],
            )
        ]
    state = re.search(r"\((\w+)\)", str(found[0].get("object", "")))
    if state and state.group(1) == "not_configured":
        return [
            _item(
                "pgaudit",
                "apply",
                txt["pgaudit.title"],
                txt["pgaudit.desc"].format(log=PGAUDIT_LOG),
                [rule_id],
                pg_pgaudit_statements(),
                obj="pgaudit",
            )
        ]
    return [
        _item(
            "manual:pgaudit",
            "manual",
            txt["pgaudit.install.title"],
            txt["pgaudit.install.desc"],
            [rule_id],
            steps=[
                txt[k]
                for k in (
                    "pg.pgaudit.install",
                    "pg.pgaudit.preload",
                    "pg.pgaudit.restart",
                    "pg.pgaudit.again",
                )
            ],
        )
    ]
