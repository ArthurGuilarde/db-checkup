"""Intervenções de permissão: conceder e revogar por banco, schema ou tabela.

Desenho (o mais simples que cabe no `render_sql` e no `_PLACEHOLDER` do catálogo):
- um tipo novo de parâmetro, `privs`: lista de permissões; o catálogo só aceita as palavras
  declaradas em `Param.choices` (nunca texto livre), então `GRANT OPTION` não entra em nenhum
  comando: ninguém ganha o direito de repassar permissão sem uma intervenção própria, pedida
  de forma explícita;
- uma intervenção por nível e por ação (conceder/revogar), com o comando exato;
- os **modelos prontos** (leitura, leitura e escrita, todas) são dados deste módulo
  (`PERMISSION_MODELS`): dizem quais permissões cada modelo inclui em cada tipo de objeto
  (banco, schema, tabela e, no PostgreSQL, sequência). A tela expande o modelo e manda a lista
  pronta no parâmetro `privs`, que o catálogo valida;
- PostgreSQL: `ALTER DEFAULT PRIVILEGES FOR ROLE dono IN SCHEMA s` é uma intervenção à parte
  (`*.access.grant_default` / `revoke_default`), com UM dono por execução: a tela roda uma por
  dono escolhido. O catálogo não tem parâmetro de lista de identificadores, e um comando por
  dono deixa o histórico e o antes/depois claros.
- MySQL: `GRANT ... ON banco.*` já vale para tabelas novas; não há nível de schema (= banco).
O app lê as permissões do alvo antes e depois (`Intervention.grants`, ver `server/grantstate.py`).
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Literal

from dbcheckup.interventions.catalog import Intervention, Param, register

Engine = Literal["postgresql", "mysql"]
Target = Literal["database", "schema", "table", "sequence"]

PG_TABLE_PRIVS = (
    "SELECT",
    "INSERT",
    "UPDATE",
    "DELETE",
    "TRUNCATE",
    "REFERENCES",
    "TRIGGER",
    "ALL",
)
#: só o nível de uma tabela aceita MAINTAIN (PostgreSQL 17+); `PG_TABLE_PRIVS` segue como
#: está porque as fatias da reconciliação e o `ALL TABLES` dependem dele
PG_TABLE_LEVEL_PRIVS = (*PG_TABLE_PRIVS[:-1], "MAINTAIN", "ALL")
PG_SEQUENCE_PRIVS = ("USAGE", "SELECT", "UPDATE", "ALL")
PG_SCHEMA_PRIVS = ("USAGE", "CREATE", "ALL")
PG_DATABASE_PRIVS = ("CONNECT", "CREATE", "TEMPORARY", "ALL")
MYSQL_OBJECT_PRIVS = (
    "SELECT",
    "INSERT",
    "UPDATE",
    "DELETE",
    "CREATE",
    "DROP",
    "ALTER",
    "INDEX",
    "REFERENCES",
    "TRIGGER",
    "CREATE VIEW",
    "SHOW VIEW",
    "ALL PRIVILEGES",
)
#: tudo o que o MySQL guarda no nível de banco (`mysql.db`); os modelos não mudam
MYSQL_DATABASE_PRIVS = (
    *MYSQL_OBJECT_PRIVS[:-1],
    "CREATE TEMPORARY TABLES",
    "LOCK TABLES",
    "EXECUTE",
    "CREATE ROUTINE",
    "ALTER ROUTINE",
    "EVENT",
    "ALL PRIVILEGES",
)
#: permissões estáticas globais do MySQL 8.0 (`ON *.*`)
MYSQL_GLOBAL_STATIC_PRIVS = (
    "SELECT",
    "INSERT",
    "UPDATE",
    "DELETE",
    "CREATE",
    "DROP",
    "RELOAD",
    "SHUTDOWN",
    "PROCESS",
    "FILE",
    "REFERENCES",
    "INDEX",
    "ALTER",
    "SHOW DATABASES",
    "SUPER",
    "CREATE TEMPORARY TABLES",
    "LOCK TABLES",
    "EXECUTE",
    "REPLICATION SLAVE",
    "REPLICATION CLIENT",
    "CREATE VIEW",
    "SHOW VIEW",
    "CREATE ROUTINE",
    "ALTER ROUTINE",
    "CREATE USER",
    "EVENT",
    "TRIGGER",
    "CREATE TABLESPACE",
    "CREATE ROLE",
    "DROP ROLE",
)
#: permissões dinâmicas conhecidas do MySQL 8.0 (`mysql.global_grants`)
MYSQL_GLOBAL_DYNAMIC_PRIVS = (
    "APPLICATION_PASSWORD_ADMIN",
    "AUDIT_ADMIN",
    "BACKUP_ADMIN",
    "BINLOG_ADMIN",
    "BINLOG_ENCRYPTION_ADMIN",
    "CLONE_ADMIN",
    "CONNECTION_ADMIN",
    "ENCRYPTION_KEY_ADMIN",
    "FLUSH_OPTIMIZER_COSTS",
    "FLUSH_STATUS",
    "FLUSH_TABLES",
    "FLUSH_USER_RESOURCES",
    "GROUP_REPLICATION_ADMIN",
    "INNODB_REDO_LOG_ARCHIVE",
    "PERSIST_RO_VARIABLES_ADMIN",
    "REPLICATION_APPLIER",
    "REPLICATION_SLAVE_ADMIN",
    "RESOURCE_GROUP_ADMIN",
    "RESOURCE_GROUP_USER",
    "ROLE_ADMIN",
    "SERVICE_CONNECTION_ADMIN",
    "SESSION_VARIABLES_ADMIN",
    "SET_USER_ID",
    "SHOW_ROUTINE",
    "SYSTEM_USER",
    "SYSTEM_VARIABLES_ADMIN",
    "TABLE_ENCRYPTION_ADMIN",
    "XA_RECOVER_ADMIN",
    "SENSITIVE_VARIABLES_OBSERVER",
    "PASSWORDLESS_USER_ADMIN",
    "TELEMETRY_LOG_ADMIN",
    "AUTHENTICATION_POLICY_ADMIN",
    "FIREWALL_EXEMPT",
)
MYSQL_GLOBAL_PRIVS = (
    *MYSQL_GLOBAL_STATIC_PRIVS,
    *MYSQL_GLOBAL_DYNAMIC_PRIVS,
    "ALL PRIVILEGES",
)


@dataclass(frozen=True)
class PermissionModel:
    id: str
    title: dict[str, str]
    #: motor -> tipo de objeto -> permissões que o modelo inclui
    includes: dict[str, dict[str, tuple[str, ...]]]


PERMISSION_MODELS: tuple[PermissionModel, ...] = (
    PermissionModel(
        "read",
        {"pt": "Leitura", "en": "Read"},
        {
            "postgresql": {
                "database": ("CONNECT",),
                "schema": ("USAGE",),
                "table": ("SELECT",),
                "sequence": ("SELECT",),
            },
            "mysql": {
                "database": ("SELECT", "SHOW VIEW"),
                "table": ("SELECT", "SHOW VIEW"),
            },
        },
    ),
    PermissionModel(
        "read_write",
        {"pt": "Leitura e escrita", "en": "Read and write"},
        {
            "postgresql": {
                "database": ("CONNECT", "TEMPORARY"),
                "schema": ("USAGE",),
                "table": ("SELECT", "INSERT", "UPDATE", "DELETE"),
                "sequence": ("USAGE", "SELECT", "UPDATE"),
            },
            "mysql": {
                "database": ("SELECT", "INSERT", "UPDATE", "DELETE", "SHOW VIEW"),
                "table": ("SELECT", "INSERT", "UPDATE", "DELETE", "SHOW VIEW"),
            },
        },
    ),
    PermissionModel(
        "all",
        {"pt": "Todas", "en": "All"},
        {
            "postgresql": {
                "database": ("ALL",),
                "schema": ("ALL",),
                "table": ("ALL",),
                "sequence": ("ALL",),
            },
            "mysql": {"database": ("ALL PRIVILEGES",), "table": ("ALL PRIVILEGES",)},
        },
    ),
)


def model_privileges(engine: str, model: str, target: Target) -> tuple[str, ...]:
    """As permissões que o modelo (`read`, `read_write`, `all`) inclui naquele tipo de objeto."""
    for item in PERMISSION_MODELS:
        if item.id == model:
            try:
                return item.includes[engine][target]
            except KeyError:
                raise ValueError(f"{engine} não tem {target} no modelo {model}") from None
    raise ValueError(f"modelo desconhecido: {model}")


PG_DOCS = (
    ("https://www.postgresql.org/docs/17/sql-grant.html", "PostgreSQL 17: GRANT"),
    ("https://www.postgresql.org/docs/17/sql-revoke.html", "PostgreSQL 17: REVOKE"),
    (
        "https://www.postgresql.org/docs/17/sql-alterdefaultprivileges.html",
        "PostgreSQL 17: ALTER DEFAULT PRIVILEGES",
    ),
)
MYSQL_DOCS = (
    ("https://dev.mysql.com/doc/refman/8.4/en/grant.html", "MySQL 8.4: GRANT Statement"),
    ("https://dev.mysql.com/doc/refman/8.4/en/revoke.html", "MySQL 8.4: REVOKE Statement"),
)
PG_APPLIES = {
    "pt": "Vale já, para as próximas consultas do papel, e sobrevive ao reinício. Quem já está "
    "conectado passa a ter a permissão na hora, sem reconectar.",
    "en": "Applies right away to the role's next statements and survives a restart. Sessions "
    "already connected get the permission at once, without reconnecting.",
}
MYSQL_APPLIES = {
    "pt": "Vale para as próximas conexões; quem já está conectado só vê a mudança de permissão "
    "de banco ou tabela no próximo comando de uso do banco, e a de nível global ao reconectar. "
    "Fica gravado e sobrevive ao reinício.",
    "en": "Applies to the next connections; sessions already connected see a database- or "
    "table-level change on their next use statement, and a global-level one after reconnecting. "
    "It is saved and survives a restart.",
}

_NO_OPTION_PT = " Não concede GRANT OPTION (o direito de repassar a permissão)."
_NO_OPTION_EN = " It does not grant GRANT OPTION (the right to pass the permission on)."


def _both(pt: str, en: str) -> dict[str, str]:
    return {"pt": pt, "en": en}


def _privs(name: str, choices: tuple[str, ...]) -> Param:
    return Param(name, "privs", choices=choices)


@dataclass(frozen=True)
class _Level:
    key: Literal["database", "schema", "table", "sequence", "all_tables"]
    #: nome em pt e en do nível, para os textos
    pt: str
    en: str
    #: marcador do alvo no comando (PostgreSQL)
    pg_target: str
    pg_params: tuple[Param, ...]
    pg_seq: bool = False


_PG_LEVELS = (
    _Level(
        "database",
        "um banco",
        "a database",
        "DATABASE {database:ident}",
        (Param("database", "ident"), _privs("privs", PG_DATABASE_PRIVS)),
    ),
    _Level(
        "schema",
        "um schema",
        "a schema",
        "SCHEMA {schema:ident}",
        (Param("schema", "ident"), _privs("privs", PG_SCHEMA_PRIVS)),
    ),
    _Level(
        "table",
        "uma tabela",
        "a table",
        "TABLE {schema:ident}.{table:ident}",
        (
            Param("schema", "ident"),
            Param("table", "ident"),
            _privs("privs", PG_TABLE_LEVEL_PRIVS),
        ),
    ),
    _Level(
        "sequence",
        "uma sequência",
        "a sequence",
        "SEQUENCE {schema:ident}.{sequence:ident}",
        (
            Param("schema", "ident"),
            Param("sequence", "ident"),
            _privs("privs", PG_SEQUENCE_PRIVS),
        ),
    ),
    _Level(
        "all_tables",
        "todas as tabelas (e sequências) de um schema",
        "all tables (and sequences) of a schema",
        "ALL TABLES IN SCHEMA {schema:ident}",
        (
            Param("schema", "ident"),
            _privs("privs", PG_TABLE_PRIVS),
            _privs("seq_privs", PG_SEQUENCE_PRIVS),
        ),
        pg_seq=True,
    ),
)


def _register_pg_level(level: _Level, action: str) -> None:
    grant = action == "grant"
    verb, link = ("GRANT", "TO") if grant else ("REVOKE", "FROM")
    sql = f"{verb} {{privs:privs}} ON {level.pg_target} {link} {{grantee:ident}}"
    if level.pg_seq:
        seq_target = level.pg_target.replace("ALL TABLES", "ALL SEQUENCES")
        sql += f";\n{verb} {{seq_privs:privs}} ON {seq_target} {link} {{grantee:ident}}"
    action_pt, action_en = ("Conceder", "Grant") if grant else ("Revogar", "Revoke")
    to_pt, to_en = ("a", "to") if grant else ("de", "from")
    new_objects = level.key in ("schema", "all_tables")
    pt = f"{action_pt} as permissões escolhidas em {level.pt} {to_pt} um usuário ou grupo."
    en = f"{action_en}s the chosen permissions on {level.en} {to_en} a user or group."
    if new_objects:
        pt += " Só vale para os objetos que já existem; para os novos, use as permissões padrão."
        en += " It only covers objects that exist now; for new ones, use the default permissions."
    register(
        Intervention(
            id=f"postgresql.access.{action}_{level.key}",
            engine="postgresql",
            title=_both(
                f"{action_pt} permissões em {level.pt}", f"{action_en} permissions on {level.en}"
            ),
            description=_both(
                pt + (_NO_OPTION_PT if grant else ""), en + (_NO_OPTION_EN if grant else "")
            ),
            effect=_both(
                "A lista de permissões do alvo, lida antes e depois, mostra o que mudou.",
                "The target's permission list, read before and after, shows what changed.",
            ),
            sql=sql,
            params=(*level.pg_params, Param("grantee", "ident")),
            docs=PG_DOCS,
            applies=PG_APPLIES,
            grants=level.key,
        )
    )


def _register_pg_default(action: str) -> None:
    grant = action == "grant"
    verb, link = ("GRANT", "TO") if grant else ("REVOKE", "FROM")
    head = "ALTER DEFAULT PRIVILEGES FOR ROLE {owner:ident} IN SCHEMA {schema:ident}"
    sql = (
        f"{head} {verb} {{privs:privs}} ON TABLES {link} {{grantee:ident}};\n"
        f"{head} {verb} {{seq_privs:privs}} ON SEQUENCES {link} {{grantee:ident}}"
    )
    what_pt = "Define" if grant else "Tira"
    register(
        Intervention(
            id=f"postgresql.access.{action}_default",
            engine="postgresql",
            title=_both(
                "Conceder permissões padrão para objetos novos"
                if grant
                else "Revogar permissões padrão de objetos novos",
                "Grant default permissions for new objects"
                if grant
                else "Revoke default permissions of new objects",
            ),
            description=_both(
                f"{what_pt} as permissões padrão (ALTER DEFAULT PRIVILEGES) de tabelas e "
                "sequências NOVAS de um schema, para que já nasçam com o acesso do usuário ou "
                "grupo. Valem só para objetos criados pelo papel dono indicado: rode uma vez "
                "por dono." + (_NO_OPTION_PT if grant else ""),
                ("Sets" if grant else "Removes")
                + " the default permissions (ALTER DEFAULT PRIVILEGES) of NEW tables and "
                "sequences in a schema, so they are born with the user's or group's access. "
                "They only apply to objects created by the owner role given: run once per "
                "owner." + (_NO_OPTION_EN if grant else ""),
            ),
            effect=_both(
                "Não muda objetos que já existem; só os que o papel dono criar daqui em diante.",
                "Does not change existing objects; only those the owner role creates from now on.",
            ),
            sql=sql,
            params=(
                Param("owner", "ident"),
                Param("schema", "ident"),
                _privs("privs", PG_TABLE_PRIVS),
                _privs("seq_privs", PG_SEQUENCE_PRIVS),
                Param("grantee", "ident"),
            ),
            docs=PG_DOCS,
            applies=PG_APPLIES,
            grants="default",
        )
    )


def _register_pg_default_one(action: str, what: Literal["tables", "sequences"]) -> None:
    """Permissão padrão de um só tipo de objeto: o clone muda cada tipo à parte."""
    grant = action == "grant"
    verb, link = ("GRANT", "TO") if grant else ("REVOKE", "FROM")
    tables = what == "tables"
    sql = (
        "ALTER DEFAULT PRIVILEGES FOR ROLE {owner:ident} IN SCHEMA {schema:ident} "
        f"{verb} {{privs:privs}} ON {what.upper()} {link} {{grantee:ident}}"
    )
    what_pt, what_en = ("tabelas", "tables") if tables else ("sequências", "sequences")
    register(
        Intervention(
            id=f"postgresql.access.{action}_default_{what}",
            engine="postgresql",
            title=_both(
                f"{'Conceder' if grant else 'Revogar'} permissões padrão de {what_pt} novas",
                f"{'Grant' if grant else 'Revoke'} default permissions of new {what_en}",
            ),
            description=_both(
                f"{'Define' if grant else 'Tira'} as permissões padrão (ALTER DEFAULT PRIVILEGES) "
                f"de {what_pt} NOVAS de um schema, só deste tipo de objeto, criadas pelo papel "
                "dono indicado." + (_NO_OPTION_PT if grant else ""),
                f"{'Sets' if grant else 'Removes'} the default permissions (ALTER DEFAULT "
                f"PRIVILEGES) of NEW {what_en} in a schema, for this object type only, created by "
                "the owner role given." + (_NO_OPTION_EN if grant else ""),
            ),
            effect=_both(
                "Não muda objetos que já existem; só os que o papel dono criar daqui em diante.",
                "Does not change existing objects; only those the owner role creates from now on.",
            ),
            sql=sql,
            params=(
                Param("owner", "ident"),
                Param("schema", "ident"),
                _privs("privs", PG_TABLE_LEVEL_PRIVS if tables else PG_SEQUENCE_PRIVS),
                Param("grantee", "ident"),
            ),
            docs=PG_DOCS,
            applies=PG_APPLIES,
            grants="default",
        )
    )


def _register_mysql(level: Literal["global", "database", "table"], action: str) -> None:
    grant = action == "grant"
    verb, link = ("GRANT", "TO") if grant else ("REVOKE", "FROM")
    db = level == "database"
    glob = level == "global"
    target = "*.*" if glob else "{database:ident}.*" if db else "{database:ident}.{table:ident}"
    sql = f"{verb} {{privs:privs}} ON {target} {link} {{user:text}}@{{host:text}}"
    action_pt, action_en = ("Conceder", "Grant") if grant else ("Revogar", "Revoke")
    if glob:
        where_pt, where_en = "todo o servidor (nível global)", "the whole server (global level)"
        cover_pt = " Vale para todos os bancos; quem já está conectado só vê ao reconectar."
        cover_en = (
            " It covers every database; sessions already connected see it after reconnecting."
        )
    elif db:
        where_pt, where_en = "um banco", "a database"
        cover_pt = " Vale também para as tabelas criadas depois neste banco, sem reconceder."
        cover_en = (
            " It also covers tables created later in this database, with no need to grant again."
        )
    else:
        where_pt, where_en = "uma tabela", "a table"
        cover_pt = " Vale só para esta tabela."
        cover_en = " It covers only this table."
    choices = MYSQL_GLOBAL_PRIVS if glob else MYSQL_DATABASE_PRIVS if db else MYSQL_OBJECT_PRIVS
    register(
        Intervention(
            id=f"mysql.access.{action}_{level}",
            engine="mysql",
            title=_both(
                f"{action_pt} permissões em {where_pt}", f"{action_en} permissions on {where_en}"
            ),
            description=_both(
                f"{action_pt} as permissões escolhidas em {where_pt} "
                f"{'a' if grant else 'de'} uma conta ou role."
                + cover_pt
                + (_NO_OPTION_PT if grant else ""),
                f"{action_en}s the chosen permissions on {where_en} "
                f"{'to' if grant else 'from'} an account or role."
                + cover_en
                + (_NO_OPTION_EN if grant else ""),
            ),
            effect=_both(
                "A lista de permissões do alvo, lida antes e depois, mostra o que mudou.",
                "The target's permission list, read before and after, shows what changed.",
            ),
            sql=sql,
            params=(
                *((Param("database", "ident"),) if not glob else ()),
                *((Param("table", "ident"),) if not (db or glob) else ()),
                _privs("privs", choices),
                Param("user", "text"),
                Param("host", "text"),
            ),
            docs=MYSQL_DOCS,
            applies=MYSQL_APPLIES,
            grants=level,
        )
    )


for _action in ("grant", "revoke"):
    for _level in _PG_LEVELS:
        _register_pg_level(_level, _action)
    _register_pg_default(_action)
    _register_pg_default_one(_action, "tables")
    _register_pg_default_one(_action, "sequences")
    _register_mysql("global", _action)
    _register_mysql("database", _action)
    _register_mysql("table", _action)
