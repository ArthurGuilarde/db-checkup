"""Intervenções que mudam os limites de UM usuário (ADR-008).

- PostgreSQL: `ALTER ROLE <papel> SET <limite> = N` / `RESET <limite>` (idle_session_timeout,
  idle_in_transaction_session_timeout, statement_timeout; valem para as sessões NOVAS do papel) e
  `ALTER ROLE <papel> CONNECTION LIMIT N` (voltar = -1, sem limite).
- MySQL: `ALTER USER 'u'@'h' WITH MAX_USER_CONNECTIONS|MAX_CONNECTIONS_PER_HOUR|
  MAX_QUERIES_PER_HOUR N` (voltar = 0, que devolve a conta ao valor do servidor).
Uma intervenção por limite e por ação, cada uma com o comando exato.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Literal

from dbcheckup.interventions.catalog import Intervention, Param, register

_INT32 = 2_147_483_647
_ROLE_CONN_MAX = 262_143


@dataclass(frozen=True)
class UserLimit:
    name: str
    #: palavra do comando (MySQL) ou parâmetro (PostgreSQL)
    keyword: str
    minimum: int
    maximum: int
    pt: str
    en: str


PG_USER_LIMITS = (
    UserLimit(
        "idle_session_timeout",
        "idle_session_timeout",
        0,
        _INT32,
        "o tempo (ms) que uma sessão deste papel pode ficar parada, fora de transação, antes de "
        "ser encerrada (0 = sem limite)",
        "how long (ms) a session of this role can stay idle outside a transaction before it is "
        "ended (0 = no limit)",
    ),
    UserLimit(
        "idle_in_transaction_session_timeout",
        "idle_in_transaction_session_timeout",
        0,
        _INT32,
        "o tempo (ms) que uma sessão deste papel pode ficar parada com transação aberta antes de "
        "ser encerrada (0 = sem limite)",
        "how long (ms) a session of this role can stay idle with an open transaction before it "
        "is ended (0 = no limit)",
    ),
    UserLimit(
        "statement_timeout",
        "statement_timeout",
        0,
        _INT32,
        "o tempo (ms) máximo de cada comando deste papel; o que passar disso é cancelado "
        "(0 = sem limite)",
        "the maximum time (ms) of each statement of this role; one that runs longer is "
        "cancelled (0 = no limit)",
    ),
)
PG_CONNECTION_LIMIT = UserLimit(
    "connection_limit",
    "CONNECTION LIMIT",
    1,
    _ROLE_CONN_MAX,
    "quantas conexões ao mesmo tempo este papel pode ter (sem limite por padrão)",
    "how many simultaneous connections this role can have (no limit by default)",
)
MYSQL_USER_LIMITS = (
    UserLimit(
        "max_user_connections",
        "MAX_USER_CONNECTIONS",
        1,
        _INT32,
        "quantas conexões ao mesmo tempo esta conta pode ter (0 = vale o do servidor)",
        "how many simultaneous connections this account can have (0 = the server value)",
    ),
    UserLimit(
        "max_connections_per_hour",
        "MAX_CONNECTIONS_PER_HOUR",
        1,
        _INT32,
        "quantas vezes por hora esta conta pode abrir conexão (0 = sem limite)",
        "how many times per hour this account can open a connection (0 = no limit)",
    ),
    UserLimit(
        "max_queries_per_hour",
        "MAX_QUERIES_PER_HOUR",
        1,
        _INT32,
        "quantos comandos por hora esta conta pode mandar (0 = sem limite)",
        "how many statements per hour this account can send (0 = no limit)",
    ),
)

PG_DOCS = (
    (
        "https://www.postgresql.org/docs/17/sql-alterrole.html",
        "PostgreSQL 17: ALTER ROLE",
    ),
)
MYSQL_DOCS = (
    (
        "https://dev.mysql.com/doc/refman/8.4/en/user-resources.html",
        "MySQL 8.4: Setting Account Resource Limits",
    ),
    (
        "https://dev.mysql.com/doc/refman/8.4/en/alter-user.html",
        "MySQL 8.4: ALTER USER Statement",
    ),
)
PG_APPLIES = {
    "pt": "Vale para as sessões NOVAS do papel; quem já está conectado mantém o valor que tinha "
    "ao conectar. Fica gravado no servidor (pg_db_role_setting) e sobrevive ao reinício.",
    "en": "Applies to the role's NEW sessions; sessions already connected keep the value they had "
    "when they connected. It is saved in the server (pg_db_role_setting) and survives a restart.",
}
PG_APPLIES_NOW = {
    "pt": "Vale já para as próximas conexões do papel e sobrevive ao reinício.",
    "en": "Applies right away to the role's next connections and survives a restart.",
}
MYSQL_APPLIES = {
    "pt": "Vale para as próximas conexões da conta (e, nos limites por hora, já na contagem "
    "atual). Fica gravado em mysql.user e sobrevive ao reinício.",
    "en": "Applies to the account's next connections (and, for hourly limits, already in the "
    "current count). It is saved in mysql.user and survives a restart.",
}

_PG_PARAMS = (Param("role", "ident"),)
_MY_PARAMS = (Param("user", "text"), Param("host", "text"))


def _both(pt: str, en: str) -> dict[str, str]:
    return {"pt": pt, "en": en}


def _register_pg(item: UserLimit) -> None:
    connection = item is PG_CONNECTION_LIMIT
    set_sql = (
        "ALTER ROLE {role:ident} CONNECTION LIMIT {value:int}"
        if connection
        else f"ALTER ROLE {{role:ident}} SET {item.keyword} = {{value:int}}"
    )
    reset_sql = (
        "ALTER ROLE {role:ident} CONNECTION LIMIT -1"
        if connection
        else f"ALTER ROLE {{role:ident}} RESET {item.keyword}"
    )
    applies = PG_APPLIES_NOW if connection else PG_APPLIES
    _register("postgresql", item, set_sql, reset_sql, _PG_PARAMS, PG_DOCS, applies)


def _register_mysql(item: UserLimit) -> None:
    set_sql = f"ALTER USER {{user:text}}@{{host:text}} WITH {item.keyword} {{value:int}}"
    reset_sql = f"ALTER USER {{user:text}}@{{host:text}} WITH {item.keyword} 0"
    _register("mysql", item, set_sql, reset_sql, _MY_PARAMS, MYSQL_DOCS, MYSQL_APPLIES)


def _register(  # noqa: PLR0913, PLR0917
    kind: Literal["postgresql", "mysql"],
    item: UserLimit,
    set_sql: str,
    reset_sql: str,
    params: tuple[Param, ...],
    docs: tuple[tuple[str, str], ...],
    applies: dict[str, str],
) -> None:
    who_pt, who_en = (
        ("do papel", "of the role") if kind == "postgresql" else ("da conta", "of the account")
    )
    register(
        Intervention(
            id=f"{kind}.user.set_{item.name}",
            engine=kind,
            title=_both(f"Mudar {item.name} por usuário", f"Change {item.name} per user"),
            description=_both(
                f"Muda {item.name} só {who_pt} escolhido: {item.pt}.",
                f"Changes {item.name} only {who_en} you pick: {item.en}.",
            ),
            effect=_both(
                f"O valor de {item.name} {who_pt} passa a ser o novo; o do servidor e o dos "
                "outros usuários não mudam. O valor de antes aparece no resultado.",
                f"The {item.name} value {who_en} becomes the new one; the server's and the "
                "other users' do not change. The previous value shows in the result.",
            ),
            sql=set_sql,
            params=(*params, Param("value", "int", item.minimum, item.maximum)),
            docs=docs,
            applies=applies,
            user_setting=item.name,
        )
    )
    register(
        Intervention(
            id=f"{kind}.user.reset_{item.name}",
            engine=kind,
            title=_both(
                f"Voltar {item.name} ao do servidor", f"Reset {item.name} to the server value"
            ),
            description=_both(
                f"Tira o valor próprio de {item.name} {who_pt} e volta ao valor do servidor.",
                f"Removes the own {item.name} value {who_en} and goes back to the server value.",
            ),
            effect=_both(
                f"{item.name} {who_pt} volta a seguir o valor do servidor.",
                f"{item.name} {who_en} goes back to following the server value.",
            ),
            sql=reset_sql,
            params=params,
            docs=docs,
            applies=applies,
            user_setting=item.name,
        )
    )


for _item in (*PG_USER_LIMITS, PG_CONNECTION_LIMIT):
    _register_pg(_item)
for _item in MYSQL_USER_LIMITS:
    _register_mysql(_item)
