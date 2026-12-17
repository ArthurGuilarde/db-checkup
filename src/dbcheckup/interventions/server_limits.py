"""Intervenções que mudam os limites do servidor (ADR-008).

Uma intervenção por limite e por ação (mudar e voltar ao padrão), cada uma com o comando exato:
- MySQL: `SET PERSIST <limite> = N` (vale já para sessões novas e sobrevive ao reinício) e
  `SET PERSIST <limite> = DEFAULT`;
- PostgreSQL: `ALTER SYSTEM SET <limite> = N` seguido de `SELECT pg_reload_conf()` e
  `ALTER SYSTEM RESET <limite>` seguido do recarregamento.
O valor é sempre na unidade do servidor (ms ou s) e vai com faixa validada antes do comando.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Literal

from dbcheckup.interventions.catalog import Intervention, Param, register

_INT32 = 2_147_483_647
_YEAR_S = 31_536_000


@dataclass(frozen=True)
class _Limit:
    name: str
    minimum: int
    maximum: int
    pt: str
    en: str
    restart: bool = False


PG_LIMITS = (
    _Limit(
        "idle_session_timeout",
        0,
        _INT32,
        "o tempo (ms) que uma sessão parada, fora de transação, pode ficar sem pedir nada antes "
        "de o servidor encerrá-la (0 = sem limite)",
        "how long (ms) an idle session outside a transaction can go without a request before "
        "the server ends it (0 = no limit)",
    ),
    _Limit(
        "idle_in_transaction_session_timeout",
        0,
        _INT32,
        "o tempo (ms) que uma sessão parada com transação aberta pode ficar sem pedir nada "
        "antes de o servidor encerrá-la (0 = sem limite)",
        "how long (ms) an idle session with an open transaction can go without a request "
        "before the server ends it (0 = no limit)",
    ),
    _Limit(
        "statement_timeout",
        0,
        _INT32,
        "o tempo (ms) máximo de cada comando; o que passar disso é cancelado (0 = sem limite)",
        "the maximum time (ms) of each statement; one that runs longer is cancelled (0 = no limit)",
    ),
    _Limit(
        "lock_timeout",
        0,
        _INT32,
        "o tempo (ms) máximo esperando um lock antes de o comando desistir (0 = sem limite)",
        "the maximum time (ms) waiting for a lock before the statement gives up (0 = no limit)",
    ),
    _Limit(
        "max_connections",
        1,
        262_143,
        "o máximo de sessões ao mesmo tempo",
        "the maximum number of simultaneous sessions",
        restart=True,
    ),
)

MYSQL_LIMITS = (
    _Limit(
        "wait_timeout",
        1,
        _YEAR_S,
        "os segundos que uma sessão parada de um programa comum pode ficar sem pedir nada antes "
        "de o servidor derrubá-la",
        "the seconds an idle session of a regular program can go without a request before the "
        "server drops it",
    ),
    _Limit(
        "interactive_timeout",
        1,
        _YEAR_S,
        "os segundos que uma sessão parada de um cliente interativo pode ficar sem pedir nada "
        "antes de o servidor derrubá-la",
        "the seconds an idle session of an interactive client can go without a request before "
        "the server drops it",
    ),
    _Limit(
        "max_execution_time",
        0,
        4_294_967_295,
        "os milissegundos máximos de cada SELECT; o que passar disso é interrompido "
        "(0 = sem limite). Não vale para INSERT, UPDATE nem DELETE",
        "the maximum milliseconds of each SELECT; one that runs longer is stopped "
        "(0 = no limit). It does not apply to INSERT, UPDATE or DELETE",
    ),
    _Limit(
        "net_read_timeout",
        1,
        _YEAR_S,
        "os segundos que o servidor espera dados do cliente no meio de um comando",
        "the seconds the server waits for data from the client in the middle of a statement",
    ),
    _Limit(
        "net_write_timeout",
        1,
        _YEAR_S,
        "os segundos que o servidor espera para conseguir enviar dados ao cliente",
        "the seconds the server waits to be able to send data to the client",
    ),
    _Limit(
        "lock_wait_timeout",
        1,
        _YEAR_S,
        "os segundos esperando um metadata lock antes de o comando desistir",
        "the seconds waiting for a metadata lock before the statement gives up",
    ),
    _Limit(
        "innodb_lock_wait_timeout",
        1,
        1_073_741_824,
        "os segundos esperando o lock de uma linha antes de o comando desistir",
        "the seconds waiting for a row lock before the statement gives up",
    ),
    _Limit(
        "max_connections",
        1,
        100_000,
        "o máximo de sessões ao mesmo tempo",
        "the maximum number of simultaneous sessions",
    ),
)

PG_DOCS = (
    (
        "https://www.postgresql.org/docs/17/runtime-config-client.html#RUNTIME-CONFIG-CLIENT-STATEMENT",
        "PostgreSQL 17: Statement Behavior",
    ),
    (
        "https://www.postgresql.org/docs/17/sql-altersystem.html",
        "PostgreSQL 17: ALTER SYSTEM",
    ),
)
MYSQL_DOCS = (
    (
        "https://dev.mysql.com/doc/refman/8.4/en/set-variable.html",
        "MySQL 8.4: SET Syntax for Variable Assignment",
    ),
    (
        "https://dev.mysql.com/doc/refman/8.4/en/server-system-variables.html",
        "MySQL 8.4: Server System Variables",
    ),
)

PG_APPLIES = {
    "pt": "Vale logo depois do recarregamento da configuração (feito junto, sem reiniciar), para "
    "todas as sessões que não definiram o próprio valor. Fica gravado em postgresql.auto.conf.",
    "en": "Applies right after the configuration reload (done together, no restart), for every "
    "session that did not set its own value. It is saved in postgresql.auto.conf.",
}
PG_RESTART = {
    "pt": "Só vale depois de reiniciar o PostgreSQL, e o app não reinicia o servidor: fica "
    "gravado em postgresql.auto.conf e o servidor avisa que o valor está pendente.",
    "en": "Only applies after restarting PostgreSQL, and the app does not restart the server: "
    "it is saved in postgresql.auto.conf and the server flags the value as pending.",
}
MYSQL_APPLIES = {
    "pt": "Vale já para as conexões novas e sobrevive ao reinício (gravado em mysqld-auto.cnf). "
    "Sessões que já estão conectadas mantêm o valor que tinham ao conectar.",
    "en": "Applies right away to new connections and survives a restart (saved in "
    "mysqld-auto.cnf). Sessions already connected keep the value they had when they connected.",
}
MYSQL_APPLIES_NOW = {
    "pt": "Vale já para todo o servidor e sobrevive ao reinício (gravado em mysqld-auto.cnf).",
    "en": "Applies right away to the whole server and survives a restart (saved in "
    "mysqld-auto.cnf).",
}


def _register(engine: Literal["postgresql", "mysql"], item: _Limit) -> None:
    pg = engine == "postgresql"
    docs = PG_DOCS if pg else MYSQL_DOCS
    if pg:
        applies = PG_RESTART if item.restart else PG_APPLIES
        set_sql = f"ALTER SYSTEM SET {item.name} = {{value:int}};\nSELECT pg_reload_conf()"
        reset_sql = f"ALTER SYSTEM RESET {item.name};\nSELECT pg_reload_conf()"
    else:
        applies = MYSQL_APPLIES_NOW if item.name == "max_connections" else MYSQL_APPLIES
        set_sql = f"SET PERSIST {item.name} = {{value:int}}"
        reset_sql = f"SET PERSIST {item.name} = DEFAULT"
    register(
        Intervention(
            id=f"{engine}.server.set_{item.name}",
            engine=engine,
            title={"pt": f"Mudar {item.name}", "en": f"Change {item.name}"},
            description={
                "pt": f"Muda {item.name} para todo o servidor: {item.pt}.",
                "en": f"Changes {item.name} for the whole server: {item.en}.",
            },
            effect={
                "pt": f"O servidor passa a usar o novo valor de {item.name}; o valor de antes "
                "aparece no resultado.",
                "en": f"The server starts using the new value of {item.name}; the previous "
                "value shows in the result.",
            },
            sql=set_sql,
            params=(Param("value", "int", item.minimum, item.maximum),),
            docs=docs,
            applies=applies,
            setting=item.name,
        )
    )
    register(
        Intervention(
            id=f"{engine}.server.reset_{item.name}",
            engine=engine,
            title={"pt": f"Voltar {item.name} ao padrão", "en": f"Reset {item.name} to default"},
            description={
                "pt": f"Tira o valor que alguém definiu para {item.name} e volta ao padrão do "
                "servidor.",
                "en": f"Removes the value someone set for {item.name} and goes back to the "
                "server default.",
            },
            effect={
                "pt": f"O servidor volta a usar o padrão de {item.name}.",
                "en": f"The server goes back to the default of {item.name}.",
            },
            sql=reset_sql,
            docs=docs,
            applies=applies,
            setting=item.name,
        )
    )


for _item in PG_LIMITS:
    _register("postgresql", _item)
for _item in MYSQL_LIMITS:
    _register("mysql", _item)
