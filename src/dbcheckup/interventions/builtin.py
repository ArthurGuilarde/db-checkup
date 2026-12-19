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

# --- Sessões em lote ----------------------------------------------------------------

CANCEL_MANY_TITLE = {
    "pt": "Cancelar as consultas das sessões marcadas",
    "en": "Cancel the queries of the selected sessions",
}
TERMINATE_MANY_TITLE = {
    "pt": "Encerrar as sessões marcadas",
    "en": "Terminate the selected sessions",
}
MANY_NOTE = {
    "pt": " Roda um comando por sessão, na ordem da lista; se uma sessão já tinha saído, o erro "
    "fica no passo dela e as outras seguem.",
    "en": " Runs one command per session, in list order; if a session had already gone, the error "
    "stays on its step and the others go on.",
}


def _many(texts: dict[str, str]) -> dict[str, str]:
    return {lang: texts[lang] + MANY_NOTE[lang] for lang in ("pt", "en")}


def _batch(base: Intervention, title: dict[str, str], description: dict[str, str]) -> Intervention:
    """A mesma intervenção de sessão, para várias sessões de uma vez."""
    return register(
        Intervention(
            id=f"{base.id}_many",
            engine=base.engine,
            title=title,
            description=description,
            effect=_many(dict(base.effect)),
            sql=base.sql,
            params=(Param("pid", "ints", minimum=0),),
            docs=base.docs,
            session_param="pid",
            repeat_param="pid",
            keep_going=True,
        )
    )


PG_CANCEL_MANY = _batch(
    PG_CANCEL,
    CANCEL_MANY_TITLE,
    {
        "pt": "Pede ao PostgreSQL para cancelar a consulta atual de cada sessão marcada (pid) com "
        "pg_cancel_backend. Cada comando devolve true quando o pedido foi enviado.",
        "en": "Asks PostgreSQL to cancel the current query of each selected session (pid) with "
        "pg_cancel_backend. Each command returns true when the request was sent.",
    },
)
PG_TERMINATE_MANY = _batch(
    PG_TERMINATE,
    TERMINATE_MANY_TITLE,
    {
        "pt": "Pede ao PostgreSQL para encerrar cada sessão marcada (pid) com "
        "pg_terminate_backend. Devolve false para a sessão que já tinha saído.",
        "en": "Asks PostgreSQL to terminate each selected session (pid) with "
        "pg_terminate_backend. Returns false for a session that had already gone.",
    },
)
MYSQL_CANCEL_MANY = _batch(
    MYSQL_CANCEL,
    CANCEL_MANY_TITLE,
    {
        "pt": "Pede ao MySQL para interromper o comando atual de cada sessão marcada "
        "(id da conexão) com KILL QUERY.",
        "en": "Asks MySQL to stop the current statement of each selected session (connection id) "
        "with KILL QUERY.",
    },
)
MYSQL_TERMINATE_MANY = _batch(
    MYSQL_TERMINATE,
    TERMINATE_MANY_TITLE,
    {
        "pt": "Pede ao MySQL para encerrar cada sessão marcada (id da conexão) com KILL.",
        "en": "Asks MySQL to terminate each selected session (connection id) with KILL.",
    },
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

MYSQL_ANALYZE = register(
    Intervention(
        id="mysql.tables.analyze",
        engine="mysql",
        title={"pt": "Atualizar as estatísticas (ANALYZE)", "en": "Update statistics (ANALYZE)"},
        description={
            "pt": "Roda ANALYZE TABLE: o InnoDB relê uma amostra da tabela e atualiza as "
            "estatísticas que o otimizador usa para escolher os planos. Devolve o resultado "
            "(Table, Op, Msg_type, Msg_text).",
            "en": "Runs ANALYZE TABLE: InnoDB re-reads a sample of the table and updates the "
            "statistics the optimizer uses to choose plans. It returns the result "
            "(Table, Op, Msg_type, Msg_text).",
        },
        effect={
            "pt": "As consultas na tabela passam a usar estatísticas novas. É leve perto do "
            "OPTIMIZE: lê uma amostra, e a tabela continua aceitando leituras e escritas. Em "
            "tabela muito grande ainda pode demorar um pouco.",
            "en": "Queries on the table start using fresh statistics. It is light compared to "
            "OPTIMIZE: it reads a sample, and the table keeps accepting reads and writes. On a "
            "very large table it can still take a little while.",
        },
        sql="ANALYZE TABLE {schema:ident}.{table:ident}",
        params=(Param("schema", "ident"), Param("table", "ident")),
        docs=(
            (
                "https://dev.mysql.com/doc/refman/8.4/en/analyze-table.html",
                "MySQL 8.4: ANALYZE TABLE",
            ),
        ),
        timeout_ms=MAINTENANCE_TIMEOUT_MS,
    )
)

MYSQL_OPTIMIZE = register(
    Intervention(
        id="mysql.tables.optimize",
        engine="mysql",
        title={"pt": "Desfragmentar a tabela (OPTIMIZE)", "en": "Defragment the table (OPTIMIZE)"},
        description={
            "pt": "Roda OPTIMIZE TABLE: no InnoDB a tabela é recriada (ALTER TABLE ... FORCE) e "
            "analisada, devolvendo ao disco o espaço livre preso nela.",
            "en": "Runs OPTIMIZE TABLE: on InnoDB the table is rebuilt (ALTER TABLE ... FORCE) and "
            "analyzed, giving the free space stuck in it back to the disk.",
        },
        effect={
            "pt": "ATENÇÃO: o InnoDB recria a tabela inteira numa cópia. Isso pode demorar muito e "
            "pesar no disco e no servidor em tabelas grandes, precisa de espaço livre em disco "
            "para a cópia e bloqueia escritas por um instante no começo e no fim. Rode numa janela "
            "de manutenção.",
            "en": "WARNING: InnoDB rebuilds the whole table into a copy. This can take very long "
            "and load the disk and the server on large tables, needs free disk space for the copy "
            "and blocks writes for a moment at the start and at the end. Run it in a maintenance "
            "window.",
        },
        sql="OPTIMIZE TABLE {schema:ident}.{table:ident}",
        params=(Param("schema", "ident"), Param("table", "ident")),
        docs=(
            (
                "https://dev.mysql.com/doc/refman/8.4/en/optimize-table.html",
                "MySQL 8.4: OPTIMIZE TABLE",
            ),
        ),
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


MYSQL_ENABLE_HISTORY_LONG = register(
    Intervention(
        id="mysql.perf.enable_history_long",
        engine="mysql",
        title={
            "pt": "Ligar o histórico longo de consultas (performance_schema)",
            "en": "Turn on the long statement history (performance_schema)",
        },
        description={
            "pt": "Liga o consumidor events_statements_history_long, que guarda as últimas "
            "consultas com usuário, schema e texto. É daí que o DB-Checkup tira os schemas e "
            "tabelas por usuário.",
            "en": "Turns on the events_statements_history_long consumer, which keeps the latest "
            "statements with user, schema and text. This is where DB-Checkup gets the schemas "
            "and tables per user.",
        },
        effect={
            "pt": "O servidor passa a guardar em memória as últimas consultas de todas as "
            "sessões (por padrão 10 mil). O custo é pequeno, mas o texto das consultas fica "
            "legível por quem lê o performance_schema.",
            "en": "The server starts keeping the latest statements of every session in memory "
            "(10 thousand by default). The cost is small, but the query text becomes readable "
            "by anyone who reads performance_schema.",
        },
        sql="UPDATE performance_schema.setup_consumers SET ENABLED = 'YES' "
        "WHERE NAME = 'events_statements_history_long'",
        docs=(
            (
                "https://dev.mysql.com/doc/refman/8.4/en/performance-schema-statement-tables.html",
                "MySQL 8.4: Performance Schema Statement Event Tables",
            ),
        ),
        applies={
            "pt": "Vale na hora e só até o servidor reiniciar. Para valer sempre, ponha "
            "performance_schema_consumer_events_statements_history_long = ON no my.cnf.",
            "en": "It applies right away and only until the server restarts. To keep it, set "
            "performance_schema_consumer_events_statements_history_long = ON in my.cnf.",
        },
    )
)


MYSQL_ENABLE_STATEMENTS_DIGEST = register(
    Intervention(
        id="mysql.perf.enable_statements_digest",
        engine="mysql",
        title={
            "pt": "Ligar o resumo de consultas por digest (performance_schema)",
            "en": "Turn on the per-digest statement summary (performance_schema)",
        },
        description={
            "pt": "Liga o consumidor statements_digest, que soma execuções, tempo e linhas de "
            "cada consulta normalizada. É daí que o DB-Checkup tira o ranking das consultas "
            "mais pesadas.",
            "en": "Turns on the statements_digest consumer, which sums executions, time and rows "
            "of each normalized statement. This is where DB-Checkup gets the heaviest-queries "
            "ranking.",
        },
        effect={
            "pt": "O servidor passa a acumular, em memória, um resumo por consulta normalizada. "
            "O custo é pequeno e o texto guardado não tem os valores das consultas. Os números "
            "começam do zero a partir de agora.",
            "en": "The server starts accumulating, in memory, one summary per normalized "
            "statement. The cost is small and the stored text has no query values. The numbers "
            "start from zero now.",
        },
        sql="UPDATE performance_schema.setup_consumers SET ENABLED = 'YES' "
        "WHERE NAME = 'statements_digest'",
        docs=(
            (
                "https://dev.mysql.com/doc/refman/8.4/en/performance-schema-statement-summary-tables.html",
                "MySQL 8.4: Statement Summary Tables",
            ),
        ),
        applies={
            "pt": "Vale na hora e só até o servidor reiniciar. Para valer sempre, ponha "
            "performance_schema_consumer_statements_digest = ON no my.cnf.",
            "en": "It applies right away and only until the server restarts. To keep it, set "
            "performance_schema_consumer_statements_digest = ON in my.cnf.",
        },
    )
)

POSTGRES_CREATE_PGSS = register(
    Intervention(
        id="postgresql.pgss.create_extension",
        engine="postgresql",
        title={
            "pt": "Criar a extensão pg_stat_statements neste banco",
            "en": "Create the pg_stat_statements extension in this database",
        },
        description={
            "pt": "Cria a extensão pg_stat_statements, que soma execuções, tempo e linhas de cada "
            "consulta. É daí que o DB-Checkup tira o ranking das consultas mais pesadas. A "
            "biblioteca já está carregada no servidor; falta criar a extensão.",
            "en": "Creates the pg_stat_statements extension, which sums executions, time and rows "
            "of each query. This is where DB-Checkup gets the heaviest-queries ranking. The "
            "library is already loaded on the server; the extension is what is missing.",
        },
        effect={
            "pt": "Cria views e funções no schema do banco atual e passa a acumular as consultas "
            "de todos os bancos. O custo é pequeno. Pede o privilégio de criar extensões "
            "(superusuário ou extensão confiável).",
            "en": "Creates views and functions in the current database's schema and starts "
            "accumulating the queries of all databases. The cost is small. Requires the "
            "privilege to create extensions (superuser or trusted extension).",
        },
        sql="CREATE EXTENSION IF NOT EXISTS pg_stat_statements",
        docs=(
            (
                "https://www.postgresql.org/docs/17/pgstatstatements.html",
                "PostgreSQL 17: pg_stat_statements",
            ),
        ),
        applies={
            "pt": "Vale na hora, só neste banco. Se shared_preload_libraries não incluir "
            "pg_stat_statements, é preciso editar o postgresql.conf e reiniciar o servidor.",
            "en": "It applies right away, in this database only. If shared_preload_libraries does "
            "not include pg_stat_statements, edit postgresql.conf and restart the server.",
        },
    )
)
