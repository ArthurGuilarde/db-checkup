"""Catálogo de permissões por recurso: dados estáticos, sem acesso a banco.

Categorias em escada (cada uma inclui a anterior): leitura, monitoramento, operacao,
administracao. Os nomes mostrados ao usuário ficam SÓ aqui (ainda podem mudar).

Formato de `requires` e `partial_without` (por motor): lista de grupos E (AND), cada grupo é uma
lista de alternativas OU (OR) de ids de verificação. O grupo vale se QUALQUER alternativa é
verdadeira; o recurso exige que TODOS os grupos valham. Exemplo:
`[["superuser", "pg_signal_backend"]]` é "superusuário OU pg_signal_backend";
`[["pg_monitor"], ["pg_read_server_files"]]` é "os dois". No PostgreSQL superusuário implica todos
os papéis (as verificações de papel já voltam verdadeiras),
então "superusuário OU (A E B)" se escreve só `[["a"], ["b"]]`.

- `requires`: o que falta bloqueia o recurso (`blocked`).
- `partial_without`: o que falta deixa o recurso `partial` (funciona com menos); o texto do que
  fica de fora vem em `partial_note`.
"""

from __future__ import annotations

from typing import Literal, NotRequired, TypedDict

CATEGORY_IDS = ("leitura", "monitoramento", "operacao", "administracao")
ENGINES = ("postgresql", "mysql")

Groups = list[list[str]]


class Text(TypedDict):
    pt: str
    en: str


class EngineCategory(TypedDict):
    # textos curtos do que a categoria acrescenta à anterior
    privileges: list[Text]
    # SQL de exemplo para `usuario_app` / `'usuario_app'@'%'` (EN: `app_user`), só o que a
    # categoria acrescenta; os comentários do script também têm versão EN
    grant_script: Text
    # verificações recomendadas (mesmo formato de `requires`); a categoria está atendida quando
    # todas valem, junto com as das categorias anteriores
    checks: Groups


class Category(TypedDict):
    id: str
    name: Text
    description: Text
    postgresql: EngineCategory
    mysql: EngineCategory


class EngineRule(TypedDict):
    requires: Groups
    partial_without: NotRequired[Groups]
    partial_note: NotRequired[Text]


class Feature(TypedDict):
    id: str
    kind: Literal["screen", "tab", "action"]
    name: Text
    category: str
    # motor ausente = o recurso não existe nesse motor
    postgresql: NotRequired[EngineRule]
    mysql: NotRequired[EngineRule]


def _t(pt: str, en: str) -> Text:
    return {"pt": pt, "en": en}


CATEGORIES: list[Category] = [
    {
        "id": "leitura",
        "name": {"pt": "Leitura", "en": "Read"},
        "description": {
            "pt": "Ver tabelas, índices e dados; usar o editor SQL, o diagrama ER e a comparativa.",
            "en": "See tables, indexes and data; use the SQL editor, the ER diagram and compare.",
        },
        "postgresql": {
            "privileges": [
                _t("CONNECT", "CONNECT"),
                _t("USAGE nos schemas", "USAGE on schemas"),
                _t("SELECT nas tabelas", "SELECT on tables"),
            ],
            "grant_script": _t(
                "GRANT CONNECT ON DATABASE <banco> TO usuario_app;\n"
                "GRANT USAGE ON SCHEMA <schema> TO usuario_app;\n"
                "GRANT SELECT ON ALL TABLES IN SCHEMA <schema> TO usuario_app;",
                "GRANT CONNECT ON DATABASE <database> TO app_user;\n"
                "GRANT USAGE ON SCHEMA <schema> TO app_user;\n"
                "GRANT SELECT ON ALL TABLES IN SCHEMA <schema> TO app_user;",
            ),
            "checks": [],
        },
        "mysql": {
            "privileges": [_t("SELECT", "SELECT"), _t("SHOW VIEW", "SHOW VIEW")],
            "grant_script": _t(
                "GRANT SELECT, SHOW VIEW ON <banco>.* TO 'usuario_app'@'%';",
                "GRANT SELECT, SHOW VIEW ON <database>.* TO 'app_user'@'%';",
            ),
            "checks": [],
        },
    },
    {
        "id": "monitoramento",
        "name": {"pt": "Monitoramento", "en": "Monitoring"},
        "description": {
            "pt": "Ver o que acontece no servidor: sessões de todos, consultas, bloqueios, "
            "configuração, usuários e achados completos.",
            "en": "See what happens on the server: everyone's sessions, queries, locks, "
            "settings, users and complete findings.",
        },
        "postgresql": {
            "privileges": [
                _t(
                    "pg_monitor (inclui pg_read_all_stats, pg_read_all_settings e "
                    "pg_stat_scan_tables)",
                    "pg_monitor (includes pg_read_all_stats, pg_read_all_settings and "
                    "pg_stat_scan_tables)",
                ),
                _t(
                    "extensão pg_stat_statements instalada",
                    "pg_stat_statements extension installed",
                ),
            ],
            "grant_script": _t(
                "GRANT pg_monitor TO usuario_app;\n"
                "-- uma vez, por um superusuário, no banco analisado:\n"
                "CREATE EXTENSION IF NOT EXISTS pg_stat_statements;",
                "GRANT pg_monitor TO app_user;\n"
                "-- once, by a superuser, in the analyzed database:\n"
                "CREATE EXTENSION IF NOT EXISTS pg_stat_statements;",
            ),
            "checks": [["pg_monitor"], ["pg_stat_statements"]],
        },
        "mysql": {
            "privileges": [
                _t("PROCESS", "PROCESS"),
                _t("SELECT em performance_schema", "SELECT on performance_schema"),
                _t("SELECT em sys", "SELECT on sys"),
                _t("SELECT em mysql", "SELECT on mysql"),
            ],
            "grant_script": _t(
                "GRANT PROCESS ON *.* TO 'usuario_app'@'%';\n"
                "GRANT SELECT ON performance_schema.* TO 'usuario_app'@'%';\n"
                "GRANT SELECT ON sys.* TO 'usuario_app'@'%';\n"
                "GRANT SELECT ON mysql.* TO 'usuario_app'@'%';",
                "GRANT PROCESS ON *.* TO 'app_user'@'%';\n"
                "GRANT SELECT ON performance_schema.* TO 'app_user'@'%';\n"
                "GRANT SELECT ON sys.* TO 'app_user'@'%';\n"
                "GRANT SELECT ON mysql.* TO 'app_user'@'%';",
            ),
            "checks": [
                ["process"],
                ["performance_schema_select"],
                ["sys_select"],
                ["mysql_user_select"],
            ],
        },
    },
    {
        "id": "operacao",
        "name": {"pt": "Operação", "en": "Operations"},
        "description": {
            "pt": "Agir no servidor sem mudar a configuração: cancelar e encerrar sessões "
            "e fazer a manutenção de tabelas e índices.",
            "en": "Act on the server without changing its configuration: cancel and end sessions "
            "and maintain tables and indexes.",
        },
        "postgresql": {
            "privileges": [
                _t("pg_signal_backend", "pg_signal_backend"),
                _t(
                    "ser dono das tabelas ou, no PostgreSQL 17+, pg_maintain",
                    "own the tables or, on PostgreSQL 17+, pg_maintain",
                ),
            ],
            "grant_script": _t(
                "GRANT pg_signal_backend TO usuario_app;\n"
                "-- manutenção: ser dono das tabelas ou, no PostgreSQL 17 ou mais novo:\n"
                "GRANT pg_maintain TO usuario_app;",
                "GRANT pg_signal_backend TO app_user;\n"
                "-- maintenance: own the tables or, on PostgreSQL 17 or newer:\n"
                "GRANT pg_maintain TO app_user;",
            ),
            "checks": [["pg_signal_backend"]],
        },
        "mysql": {
            "privileges": [
                _t("CONNECTION_ADMIN", "CONNECTION_ADMIN"),
                _t("INSERT", "INSERT"),
                _t("INDEX", "INDEX"),
                _t("ALTER", "ALTER"),
            ],
            "grant_script": _t(
                "GRANT CONNECTION_ADMIN ON *.* TO 'usuario_app'@'%';\n"
                "-- ANALYZE e OPTIMIZE precisam de SELECT e INSERT; DROP INDEX, de INDEX\n"
                "GRANT INSERT, INDEX, ALTER ON <banco>.* TO 'usuario_app'@'%';",
                "GRANT CONNECTION_ADMIN ON *.* TO 'app_user'@'%';\n"
                "-- ANALYZE and OPTIMIZE need SELECT and INSERT; DROP INDEX needs INDEX\n"
                "GRANT INSERT, INDEX, ALTER ON <database>.* TO 'app_user'@'%';",
            ),
            "checks": [["connection_admin"], ["insert"], ["index"]],
        },
    },
    {
        "id": "administracao",
        "name": {"pt": "Administração", "en": "Administration"},
        "description": {
            "pt": "Controle total: logs de acesso, ligar logs e consumidores, criar extensão, "
            "implantar auditoria e criar e alterar usuários e permissões.",
            "en": "Full control: access logs, turning on logs and consumers, creating extensions, "
            "rolling out auditing and creating and changing users and permissions.",
        },
        "postgresql": {
            "privileges": [
                _t("superusuário", "superuser"),
                _t(
                    "sem superusuário dá para chegar perto com CREATEROLE, pg_read_server_files e "
                    "GRANT ALTER SYSTEM ON PARAMETER (15+), mas criar a extensão e implantar a "
                    "auditoria pedem superusuário",
                    "without superuser you can get close with CREATEROLE, pg_read_server_files "
                    "and GRANT ALTER SYSTEM ON PARAMETER (15+), but creating the extension and "
                    "rolling out auditing need a superuser",
                ),
            ],
            "grant_script": _t(
                "ALTER ROLE usuario_app SUPERUSER;", "ALTER ROLE app_user SUPERUSER;"
            ),
            "checks": [["superuser"]],
        },
        "mysql": {
            "privileges": [
                _t("ALL PRIVILEGES com GRANT OPTION", "ALL PRIVILEGES with GRANT OPTION")
            ],
            "grant_script": _t(
                "GRANT ALL PRIVILEGES ON *.* TO 'usuario_app'@'%' WITH GRANT OPTION;",
                "GRANT ALL PRIVILEGES ON *.* TO 'app_user'@'%' WITH GRANT OPTION;",
            ),
            "checks": [
                ["super"],
                ["system_variables_admin"],
                ["create_user"],
                ["grant_option"],
                ["performance_schema_update"],
                ["general_log_select"],
            ],
        },
    },
]

# Rótulo legível de cada id de verificação, para a tela dizer "falta PROCESS" em vez do id.
CHECK_LABELS: dict[str, Text] = {
    "superuser": _t("superusuário", "superuser"),
    "createrole": _t("CREATEROLE", "CREATEROLE"),
    "pg_monitor": _t("pg_monitor", "pg_monitor"),
    "pg_read_all_stats": _t("pg_read_all_stats", "pg_read_all_stats"),
    "pg_read_all_settings": _t("pg_read_all_settings", "pg_read_all_settings"),
    "pg_signal_backend": _t("pg_signal_backend", "pg_signal_backend"),
    "pg_read_server_files": _t("pg_read_server_files", "pg_read_server_files"),
    "pg_maintain": _t("pg_maintain", "pg_maintain"),
    "pg_stat_statements": _t("extensão pg_stat_statements", "pg_stat_statements extension"),
    "process": _t("PROCESS", "PROCESS"),
    "super": _t("SUPER", "SUPER"),
    "connection_admin": _t("CONNECTION_ADMIN", "CONNECTION_ADMIN"),
    "system_variables_admin": _t("SYSTEM_VARIABLES_ADMIN", "SYSTEM_VARIABLES_ADMIN"),
    "create_user": _t("CREATE USER", "CREATE USER"),
    "grant_option": _t("GRANT OPTION", "GRANT OPTION"),
    "insert": _t("INSERT", "INSERT"),
    "index": _t("INDEX", "INDEX"),
    "performance_schema_select": _t("SELECT em performance_schema", "SELECT on performance_schema"),
    "performance_schema_update": _t("UPDATE em performance_schema", "UPDATE on performance_schema"),
    "sys_select": _t("SELECT em sys", "SELECT on sys"),
    "mysql_user_select": _t("SELECT em mysql.user", "SELECT on mysql.user"),
    "general_log_select": _t("SELECT em mysql.general_log", "SELECT on mysql.general_log"),
}

_NOTHING: EngineRule = {"requires": []}


def _feature(  # noqa: PLR0913, PLR0917
    id: str,
    kind: Literal["screen", "tab", "action"],
    pt: str,
    en: str,
    category: str,
    postgresql: EngineRule | None = None,
    mysql: EngineRule | None = None,
) -> Feature:
    item: Feature = {"id": id, "kind": kind, "name": {"pt": pt, "en": en}, "category": category}
    if postgresql is not None:
        item["postgresql"] = postgresql
    if mysql is not None:
        item["mysql"] = mysql
    return item


def _note(pt: str, en: str) -> Text:
    return {"pt": pt, "en": en}


_PG_STATS: EngineRule = {
    "requires": [],
    "partial_without": [["pg_read_all_stats"]],
    "partial_note": _note(
        "Não mostra o texto das consultas de outros usuários.",
        "Does not show other users' query text.",
    ),
}
_MY_PERF: EngineRule = {
    "requires": [["performance_schema_select"]],
    "partial_without": [["process"]],
    "partial_note": _note("Mostra só as próprias sessões.", "Shows only your own sessions."),
}
_MY_LOCKS: EngineRule = {
    "requires": [["performance_schema_select"], ["sys_select"]],
    "partial_without": [["process"]],
    "partial_note": _note("Mostra só as próprias sessões.", "Shows only your own sessions."),
}

FEATURES: list[Feature] = [
    # telas da barra lateral (connections, actions e settings são locais: fora do catálogo)
    _feature("diagnostics", "screen", "Diagnóstico", "Diagnostics", "leitura", _NOTHING, _NOTHING),
    _feature("sql-editor", "screen", "Editor SQL", "SQL editor", "leitura", _NOTHING, _NOTHING),
    _feature("er-diagram", "screen", "Diagrama ER", "ER diagram", "leitura", _NOTHING, _NOTHING),
    _feature("compare", "screen", "Comparativa", "Compare", "leitura", _NOTHING, _NOTHING),
    # abas do Diagnóstico
    _feature(
        "overview",
        "tab",
        "Achados",
        "Findings",
        "monitoramento",
        {
            "requires": [],
            "partial_without": [["pg_monitor"], ["pg_stat_statements"]],
            "partial_note": _note(
                "Algumas regras não rodam sem as permissões de monitoramento.",
                "Some rules do not run without the monitoring permissions.",
            ),
        },
        {
            "requires": [],
            "partial_without": [
                ["process"],
                ["performance_schema_select"],
                ["sys_select"],
                ["mysql_user_select"],
            ],
            "partial_note": _note(
                "Algumas regras não rodam sem as permissões de monitoramento.",
                "Some rules do not run without the monitoring permissions.",
            ),
        },
    ),
    _feature(
        "tables-indexes",
        "tab",
        "Inventário",
        "Inventory",
        "leitura",
        _NOTHING,
        {
            "requires": [],
            "partial_without": [["performance_schema_select"]],
            "partial_note": _note(
                "Sem leituras por índice e sem o uso das tabelas: tudo aparece sem uso medido.",
                "No reads per index and no table usage: everything shows as not measured.",
            ),
        },
    ),
    _feature("clients", "tab", "Sessões", "Sessions", "monitoramento", _PG_STATS, _MY_PERF),
    _feature(
        "access-log",
        "tab",
        "Logs de acesso",
        "Access logs",
        "administracao",
        {"requires": [["pg_monitor"], ["pg_read_server_files"]]},
        {"requires": [["general_log_select"]]},
    ),
    _feature("locks", "tab", "Bloqueios", "Locks", "monitoramento", _PG_STATS, _MY_LOCKS),
    _feature(
        "server",
        "tab",
        "Servidor",
        "Server",
        "monitoramento",
        {
            "requires": [],
            "partial_without": [["pg_read_all_settings"]],
            "partial_note": _note(
                "Não mostra o valor de parâmetros restritos.",
                "Does not show the value of restricted settings.",
            ),
        },
        {"requires": [["performance_schema_select"]]},
    ),
    _feature(
        "users",
        "tab",
        "Usuários",
        "Users",
        "monitoramento",
        _NOTHING,
        {"requires": [["mysql_user_select"]]},
    ),
    _feature(
        "access",
        "tab",
        "Acessos",
        "Access",
        "monitoramento",
        _NOTHING,
        {"requires": [["mysql_user_select"]]},
    ),
    _feature(
        "queries",
        "tab",
        "Consultas",
        "Queries",
        "monitoramento",
        {
            "requires": [],
            "partial_without": [["pg_stat_statements"], ["pg_read_all_stats"]],
            "partial_note": _note(
                "Sem a extensão pg_stat_statements não há consultas acumuladas; sem "
                "pg_read_all_stats não aparece o que os outros executam.",
                "Without the pg_stat_statements extension there are no accumulated queries; "
                "without pg_read_all_stats what others run is hidden.",
            ),
        },
        {"requires": [["performance_schema_select"]]},
    ),
    _feature(
        "audit",
        "tab",
        "Auditoria",
        "Audit",
        "monitoramento",
        {
            "requires": [],
            "partial_without": [["pg_monitor"]],
            "partial_note": _note(
                "A prontidão fica incompleta sem as permissões de monitoramento.",
                "Readiness is incomplete without the monitoring permissions.",
            ),
        },
        {
            "requires": [],
            "partial_without": [["performance_schema_select"], ["mysql_user_select"]],
            "partial_note": _note(
                "A prontidão fica incompleta sem as permissões de monitoramento.",
                "Readiness is incomplete without the monitoring permissions.",
            ),
        },
    ),
    _feature("listen", "tab", "Escuta", "Listen", "monitoramento", _PG_STATS, _MY_LOCKS),
    # grupos de ações (ver `action_group`)
    _feature(
        "sessions.kill",
        "action",
        "Cancelar e encerrar sessões",
        "Cancel and end sessions",
        "operacao",
        {
            "requires": [],
            "partial_without": [["superuser", "pg_signal_backend"]],
            "partial_note": _note(
                "Só dá para agir nas próprias sessões.", "You can only act on your own sessions."
            ),
        },
        {
            "requires": [],
            "partial_without": [["connection_admin", "super"]],
            "partial_note": _note(
                "Só dá para agir nas próprias sessões.", "You can only act on your own sessions."
            ),
        },
    ),
    _feature(
        "maintenance",
        "action",
        "Manutenção de tabelas e índices",
        "Table and index maintenance",
        "operacao",
        {
            "requires": [],
            "partial_without": [["superuser", "pg_maintain"]],
            "partial_note": _note(
                "Só nas tabelas de que o usuário é dono.", "Only on tables the user owns."
            ),
        },
        {"requires": [["insert"], ["index"]]},
    ),
    _feature(
        "config",
        "action",
        "Ligar logs e consumidores",
        "Turn on logs and consumers",
        "administracao",
        {"requires": [["superuser"]]},
        {
            "requires": [
                ["system_variables_admin", "super"],
                ["performance_schema_update"],
            ]
        },
    ),
    _feature(
        "extension",
        "action",
        "Criar extensão",
        "Create extension",
        "administracao",
        {"requires": [["superuser"]]},
    ),
    _feature(
        "access.write",
        "action",
        "Criar e alterar usuários e permissões",
        "Create and change users and permissions",
        "administracao",
        {"requires": [["superuser", "createrole"]]},
        {"requires": [["create_user"], ["grant_option"]]},
    ),
    _feature(
        "audit.rollout",
        "action",
        "Implantar auditoria",
        "Roll out auditing",
        "administracao",
        {"requires": [["superuser"]]},
        {"requires": [["super", "system_variables_admin"]]},
    ),
]

ACTION_GROUPS = tuple(f["id"] for f in FEATURES if f["kind"] == "action")

# segmento do id da intervenção (`<motor>.<segmento>.…`) -> grupo de ações
_SEGMENT_GROUP = {
    "sessions": "sessions.kill",
    "indexes": "maintenance",
    "tables": "maintenance",
    "logs": "config",
    "perf": "config",
    "pgss": "extension",
    "access": "access.write",
    # limites do servidor (SET GLOBAL / ALTER SYSTEM): como ligar logs
    "server": "config",
    # limites por usuário (ALTER USER / ALTER ROLE ... SET): como criar e alterar usuários
    "user": "access.write",
}


def action_group(intervention_id: str) -> str:
    """Grupo de ações de uma intervenção (`postgresql.sessions.cancel` -> `sessions.kill`).

    Ids de implantação da auditoria (`audit.*` ou `<motor>.audit.*`) vão para `audit.rollout`.
    Id desconhecido levanta `KeyError`: toda intervenção registrada precisa de um grupo.
    """
    parts = intervention_id.split(".")
    if parts[0] == "audit" or (len(parts) > 1 and parts[1] == "audit"):
        return "audit.rollout"
    if len(parts) > 1 and parts[1] in _SEGMENT_GROUP:
        return _SEGMENT_GROUP[parts[1]]
    raise KeyError(intervention_id)


class CatalogCategory(TypedDict):
    id: str
    name: Text
    description: Text
    privileges: list[Text]
    grant_script: Text
    checks: Groups


class CatalogFeature(TypedDict):
    id: str
    kind: str
    name: Text
    category: str
    requires: Groups
    partial_without: Groups
    partial_note: Text | None


class Catalog(TypedDict):
    engine: str
    check_labels: dict[str, Text]
    # id da intervenção do motor -> grupo de ações (ver `action_group`)
    intervention_groups: dict[str, str]
    # segmento do id de uma regra ou intervenção (`<motor>.<segmento>.…`) -> grupo de ações; serve
    # aos achados, que sugerem SQL sem ser uma intervenção registrada
    segment_groups: dict[str, str]
    categories: list[CatalogCategory]
    features: list[CatalogFeature]


def _intervention_groups(engine: str) -> dict[str, str]:
    # import tardio: as intervenções importam este módulo (ciclo)
    from dbcheckup.interventions import all_interventions  # noqa: PLC0415

    return {item.id: action_group(item.id) for item in all_interventions(engine)}


def engine_rule(feature: Feature, engine: str) -> EngineRule | None:
    return feature.get("postgresql") if engine == "postgresql" else feature.get("mysql")


def catalog_for(engine: str) -> Catalog:
    """Categorias e recursos de um motor (`mysql` vale também para MariaDB)."""
    key = "postgresql" if engine == "postgresql" else "mysql"
    categories: list[CatalogCategory] = []
    for cat in CATEGORIES:
        part = cat["postgresql"] if key == "postgresql" else cat["mysql"]
        categories.append(
            {
                "id": cat["id"],
                "name": cat["name"],
                "description": cat["description"],
                "privileges": part["privileges"],
                "grant_script": part["grant_script"],
                "checks": part["checks"],
            }
        )
    features: list[CatalogFeature] = []
    for feat in FEATURES:
        rule = engine_rule(feat, key)
        if rule is None:
            continue
        features.append(
            {
                "id": feat["id"],
                "kind": feat["kind"],
                "name": feat["name"],
                "category": feat["category"],
                "requires": rule["requires"],
                "partial_without": rule.get("partial_without", []),
                "partial_note": rule.get("partial_note"),
            }
        )
    return {
        "engine": key,
        "check_labels": CHECK_LABELS,
        "intervention_groups": _intervention_groups(key),
        "segment_groups": dict(_SEGMENT_GROUP),
        "categories": categories,
        "features": features,
    }
