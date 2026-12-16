"""Intervenções do MVP, declaradas na base das intervenções.

Cada uma tem textos em pt e en e o comando exato com marcadores tipados. Os ids seguem
`<banco>.<área>.<ação>`; a interface escolhe pelo banco da conexão.
"""

from __future__ import annotations

from dbcheckup.interventions.catalog import Intervention, Param, register

PG_SIGNAL_DOCS = (
    (
        "https://www.postgresql.org/docs/17/functions-admin.html#FUNCTIONS-ADMIN-SIGNAL",
        "PostgreSQL 17: Server Signaling Functions",
    ),
)
MYSQL_KILL_DOCS = (
    ("https://dev.mysql.com/doc/refman/8.4/en/kill.html", "MySQL 8.4: KILL Statement"),
)

# --- Sessões ---------------------------------------------------------------------

CANCEL_TITLE = {"pt": "Cancelar a consulta", "en": "Cancel the query"}
TERMINATE_TITLE = {"pt": "Encerrar a sessão", "en": "Terminate the session"}
CANCEL_EFFECT = {
    "pt": "A consulta que está rodando nessa sessão para com erro de cancelamento; a sessão "
    "continua conectada. Se a sessão estava numa transação, o programa dela decide se desfaz. "
    "Se nada estava rodando, não acontece nada.",
    "en": "The query running in that session stops with a cancellation error; the session stays "
    "connected. If the session was in a transaction, its program decides whether to roll back. If "
    "nothing was running, nothing happens.",
}
TERMINATE_EFFECT = {
    "pt": "A sessão é desconectada pelo servidor e a transação aberta dela é desfeita, liberando "
    "os bloqueios. O programa do outro lado recebe um erro de conexão e precisa conectar de novo.",
    "en": "The server disconnects the session and rolls back its open transaction, releasing its "
    "locks. The program on the other side gets a connection error and has to reconnect.",
}

PG_CANCEL = register(
    Intervention(
        id="postgresql.sessions.cancel",
        engine="postgresql",
        title=CANCEL_TITLE,
        description={
            "pt": "Pede ao PostgreSQL para cancelar a consulta atual da sessão (pid) com "
            "pg_cancel_backend. Devolve true quando o pedido foi enviado.",
            "en": "Asks PostgreSQL to cancel the session's (pid) current query with "
            "pg_cancel_backend. Returns true when the request was sent.",
        },
        effect=CANCEL_EFFECT,
        sql="SELECT pg_cancel_backend({pid:int})",
        params=(Param("pid", "int"),),
        docs=PG_SIGNAL_DOCS,
        session_param="pid",
    )
)

PG_TERMINATE = register(
    Intervention(
        id="postgresql.sessions.terminate",
        engine="postgresql",
        title=TERMINATE_TITLE,
        description={
            "pt": "Pede ao PostgreSQL para encerrar a sessão (pid) com pg_terminate_backend. "
            "Devolve false quando a sessão já tinha saído.",
            "en": "Asks PostgreSQL to terminate the session (pid) with pg_terminate_backend. "
            "Returns false when the session had already gone.",
        },
        effect=TERMINATE_EFFECT,
        sql="SELECT pg_terminate_backend({pid:int})",
        params=(Param("pid", "int"),),
        docs=PG_SIGNAL_DOCS,
        session_param="pid",
    )
)

MYSQL_CANCEL = register(
    Intervention(
        id="mysql.sessions.cancel",
        engine="mysql",
        title=CANCEL_TITLE,
        description={
            "pt": "Pede ao MySQL para interromper o comando atual da sessão (id da conexão) com "
            "KILL QUERY. Sessão que não existe mais dá erro de thread desconhecida.",
            "en": "Asks MySQL to stop the session's (connection id) current statement with "
            "KILL QUERY. A session that no longer exists gives an unknown thread error.",
        },
        effect=CANCEL_EFFECT,
        sql="KILL QUERY {pid:int}",
        params=(Param("pid", "int"),),
        docs=MYSQL_KILL_DOCS,
        session_param="pid",
    )
)

MYSQL_TERMINATE = register(
    Intervention(
        id="mysql.sessions.terminate",
        engine="mysql",
        title=TERMINATE_TITLE,
        description={
            "pt": "Pede ao MySQL para encerrar a sessão (id da conexão) com KILL. Sessão que não "
            "existe mais dá erro de thread desconhecida.",
            "en": "Asks MySQL to terminate the session (connection id) with KILL. A session that "
            "no longer exists gives an unknown thread error.",
        },
        effect=TERMINATE_EFFECT,
        sql="KILL {pid:int}",
        params=(Param("pid", "int"),),
        docs=MYSQL_KILL_DOCS,
        session_param="pid",
    )
)

# --- Índices e tabelas -------------------------------------------------------------

# manutenção pode demorar em tabela grande: uma hora, em vez dos 15 s das leituras
MAINTENANCE_TIMEOUT_MS = 3_600_000

DROP_TITLE = {"pt": "Apagar o índice", "en": "Drop the index"}
DROP_EFFECT = {
    "pt": "O índice deixa de existir: o espaço dele volta e as escritas na tabela ficam mais "
    "leves. Consultas que dependiam só dele podem ficar mais lentas. Não se desfaz pelo app: "
    "para voltar, rode o comando de recriar mostrado abaixo.",
    "en": "The index stops existing: its space is freed and writes to the table get lighter. "
    "Queries that relied only on it may get slower. It cannot be undone from the app: to bring "
    "it back, run the recreate command shown below.",
}

PG_DROP_INDEX = register(
    Intervention(
        id="postgresql.indexes.drop",
        engine="postgresql",
        title=DROP_TITLE,
        description={
            "pt": "Apaga o índice com DROP INDEX CONCURRENTLY, que não trava leituras nem "
            "escritas na tabela enquanto roda (fora de transação).",
            "en": "Drops the index with DROP INDEX CONCURRENTLY, which does not block reads or "
            "writes on the table while it runs (outside a transaction).",
        },
        effect=DROP_EFFECT,
        sql="DROP INDEX CONCURRENTLY {schema:ident}.{index:ident}",
        params=(Param("schema", "ident"), Param("index", "ident")),
        docs=(
            ("https://www.postgresql.org/docs/17/sql-dropindex.html", "PostgreSQL 17: DROP INDEX"),
        ),
        timeout_ms=MAINTENANCE_TIMEOUT_MS,
    )
)

MYSQL_DROP_INDEX = register(
    Intervention(
        id="mysql.indexes.drop",
        engine="mysql",
        title=DROP_TITLE,
        description={
            "pt": "Apaga o índice com ALTER TABLE … DROP INDEX. No InnoDB a operação é feita no "
            "lugar e quase não trava a tabela; em tabela grande, prefira fora do horário de pico.",
            "en": "Drops the index with ALTER TABLE … DROP INDEX. On InnoDB it runs in place and "
            "barely locks the table; on a large table, prefer off-peak hours.",
        },
        effect=DROP_EFFECT,
        sql="ALTER TABLE {schema:ident}.{table:ident} DROP INDEX {index:ident}",
        params=(Param("schema", "ident"), Param("table", "ident"), Param("index", "ident")),
        docs=(
            ("https://dev.mysql.com/doc/refman/8.4/en/drop-index.html", "MySQL 8.4: DROP INDEX"),
        ),
        timeout_ms=MAINTENANCE_TIMEOUT_MS,
    )
)

PG_ANALYZE = register(
    Intervention(
        id="postgresql.tables.analyze",
        engine="postgresql",
        title={"pt": "Atualizar as estatísticas (ANALYZE)", "en": "Update statistics (ANALYZE)"},
        description={
            "pt": "Lê uma amostra da tabela e atualiza as estatísticas que o planejador usa para "
            "escolher como rodar as consultas.",
            "en": "Reads a sample of the table and updates the statistics the planner uses to "
            "choose how to run queries.",
        },
        effect={
            "pt": "Consultas na tabela passam a usar estatísticas novas (planos melhores depois de "
            "muitas mudanças). Não trava leituras nem escritas; em tabela grande pode demorar.",
            "en": "Queries on the table start using fresh statistics (better plans after many "
            "changes). It does not block reads or writes; on a large table it can take a while.",
        },
        sql="ANALYZE {schema:ident}.{table:ident}",
        params=(Param("schema", "ident"), Param("table", "ident")),
        docs=(("https://www.postgresql.org/docs/17/sql-analyze.html", "PostgreSQL 17: ANALYZE"),),
        timeout_ms=MAINTENANCE_TIMEOUT_MS,
    )
)

PG_VACUUM = register(
    Intervention(
        id="postgresql.tables.vacuum",
        engine="postgresql",
        title={"pt": "Limpar a tabela (VACUUM)", "en": "Clean up the table (VACUUM)"},
        description={
            "pt": "Roda VACUUM (ANALYZE) fora de transação: marca como reaproveitável o espaço das "
            "linhas mortas e atualiza as estatísticas.",
            "en": "Runs VACUUM (ANALYZE) outside a transaction: marks the space of dead rows as "
            "reusable and updates the statistics.",
        },
        effect={
            "pt": "O espaço das linhas apagadas ou atualizadas pode ser reaproveitado pela tabela "
            "(o arquivo não encolhe) e as estatísticas ficam novas. Não trava leituras nem "
            "escritas comuns, mas lê a tabela inteira: em tabela grande pode demorar e pesar no "
            "disco.",
            "en": "The space of deleted or updated rows can be reused by the table (the file does "
            "not shrink) and statistics are refreshed. It does not block ordinary reads or "
            "writes, but it reads the whole table: on a large table it can take a while and load "
            "the disk.",
        },
        sql="VACUUM (ANALYZE) {schema:ident}.{table:ident}",
        params=(Param("schema", "ident"), Param("table", "ident")),
        docs=(("https://www.postgresql.org/docs/17/sql-vacuum.html", "PostgreSQL 17: VACUUM"),),
        timeout_ms=MAINTENANCE_TIMEOUT_MS,
    )
)

# --- Log de acesso -------------------------------------------------------------------

ENABLE_LOG_TITLE = {"pt": "Ligar o log de acesso", "en": "Turn on the access log"}

PG_ENABLE_LOG = register(
    Intervention(
        id="postgresql.logs.enable_connections",
        engine="postgresql",
        title=ENABLE_LOG_TITLE,
        description={
            "pt": "Liga log_connections com ALTER SYSTEM (grava em postgresql.auto.conf) e "
            "recarrega a configuração com pg_reload_conf, sem reiniciar o servidor.",
            "en": "Turns on log_connections with ALTER SYSTEM (written to postgresql.auto.conf) "
            "and reloads the configuration with pg_reload_conf, without restarting the server.",
        },
        effect={
            "pt": "Cada conexão nova passa a deixar uma linha no log do servidor (quem, de onde, "
            "em qual banco). O custo é baixo: uma linha por conexão.",
            "en": "Each new connection leaves a line in the server log (who, from where, which "
            "database). The cost is low: one line per connection.",
        },
        sql="ALTER SYSTEM SET log_connections = on;\nSELECT pg_reload_conf()",
        docs=(
            (
                "https://www.postgresql.org/docs/17/runtime-config-logging.html#GUC-LOG-CONNECTIONS",
                "PostgreSQL 17: log_connections",
            ),
            (
                "https://www.postgresql.org/docs/17/sql-altersystem.html",
                "PostgreSQL 17: ALTER SYSTEM",
            ),
        ),
        applies={
            "pt": "Precisa de recarregar a configuração (reload), que o próprio comando faz: "
            "vale para as conexões novas, sem reiniciar. Continua ligado depois de reiniciar o "
            "servidor. Exige superusuário ou permissão de ALTER SYSTEM no parâmetro.",
            "en": "Needs a configuration reload, which the command itself does: it applies to new "
            "connections, without a restart. It stays on after a server restart. Requires a "
            "superuser or ALTER SYSTEM permission on the parameter.",
        },
    )
)

MYSQL_ENABLE_LOG = register(
    Intervention(
        id="mysql.logs.enable_general_log",
        engine="mysql",
        title=ENABLE_LOG_TITLE,
        description={
            "pt": "Liga o general log gravando na tabela mysql.general_log (log_output = TABLE), "
            "que é onde o DB-Checkup consegue ler os acessos.",
            "en": "Turns on the general log writing to the mysql.general_log table "
            "(log_output = TABLE), which is where DB-Checkup can read the accesses.",
        },
        effect={
            "pt": "O servidor passa a registrar cada conexão, e também TODAS as consultas: num "
            "servidor movimentado isso pesa no disco e no desempenho. Use por um tempo e desligue "
            "(SET GLOBAL general_log = 'OFF'). Se log_output gravava em arquivo, deixa de gravar.",
            "en": "The server starts recording each connection, and also EVERY query: on a busy "
            "server this weighs on disk and performance. Use it for a while and turn it off "
            "(SET GLOBAL general_log = 'OFF'). If log_output wrote to a file, it stops doing so.",
        },
        sql="SET GLOBAL log_output = 'TABLE';\nSET GLOBAL general_log = 'ON'",
        docs=(
            (
                "https://dev.mysql.com/doc/refman/8.4/en/query-log.html",
                "MySQL 8.4: The General Query Log",
            ),
            (
                "https://dev.mysql.com/doc/refman/8.4/en/log-destinations.html",
                "MySQL 8.4: Log Destinations",
            ),
        ),
        applies={
            "pt": "Vale na hora, sem reiniciar. SET GLOBAL não sobrevive a um reinício: depois de "
            "reiniciar o MySQL, o general log volta a ficar desligado. Exige o privilégio "
            "SYSTEM_VARIABLES_ADMIN (ou SUPER).",
            "en": "It applies right away, without a restart. SET GLOBAL does not survive a "
            "restart: after restarting MySQL, the general log is off again. Requires the "
            "SYSTEM_VARIABLES_ADMIN (or SUPER) privilege.",
        },
    )
)
