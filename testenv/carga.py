"""Cenários de carga: dados volumosos e situações reais para validar o app sem produção.

Uso (na raiz do repositório, com o ambiente de pé):
    uv run python -m testenv.carga lista
    uv run python -m testenv.carga fragmentacao --engine mysql
    uv run python -m testenv.carga cadeia-de-bloqueio --engine postgresql --seconds 180
    uv run python -m testenv.carga limpar --engine mysql80

Dois tipos de cenário:
  * PREPARAR: muda o banco e termina (volume, fragmentacao, estatisticas, contas, trafego, consultas-pesadas,
    logs-formato, recusas, derrubadas, indices, acessos). O efeito fica até `limpar`.
  * SEGURAR: abre sessões e as mantém pelo tempo pedido (cadeia-de-bloqueio, transacao-longa,
    sessoes-paradas, muitas-conexoes, transacao-grande, perto-do-timeout, metadata-lock). Ctrl+C ou o fim do tempo desfaz tudo (rollback).
Só dados inventados, só no banco `shop` do ambiente de teste. Os objetos criados começam com
`carga_` (tabelas) para `limpar` saber o que remover.
"""

from __future__ import annotations

import argparse
import contextlib
import socket
import sys
import threading
import time
from collections.abc import Callable, Iterator
from typing import Any

import psycopg
import pymysql

from testenv import acessos, settings
from testenv.settings import SampleDatabase

PASSWORD = "carga"
ACCOUNTS = ("carga_ana", "carga_bia", "carga_caio", "carga_dani")
MYSQL_ROOT_PASSWORD = "dbcheckup"
TABLE_COUNT = 150  # tabelas do cenário `volume`


# ---------------------------------------------------------------- conexões ----------------------


def database(engine: str) -> SampleDatabase:
    if engine == "postgresql":
        return settings.postgres()
    if engine == "mysql":
        return settings.mysql()
    if engine == "mysql80":
        return settings.mysql80()
    raise ValueError(f"banco desconhecido: {engine}")


def _is_pg(db: SampleDatabase) -> bool:
    return db.engine == "postgresql"


class Conn:
    """Conexão fina sobre psycopg/pymysql: execute() e rows(), com autocommit opcional."""

    def __init__(  # noqa: PLR0913
        self,
        db: SampleDatabase,
        *,
        user: str | None = None,
        password: str | None = None,
        admin: bool = False,
        app: str = "dbcheckup-carga",
        autocommit: bool = True,
    ) -> None:
        self.db = db
        if _is_pg(db):
            self.raw: Any = psycopg.connect(
                host=db.host,
                port=db.port,
                user=user or db.user,
                password=password or db.password,
                dbname=db.database,
                application_name=app,
                connect_timeout=5,
                autocommit=autocommit,
            )
            self.pid: int = self.raw.info.backend_pid
        else:
            self.raw = pymysql.connect(
                host=db.host,
                port=db.port,
                user="root" if admin else (user or db.user),
                password=MYSQL_ROOT_PASSWORD if admin else (password or db.password),
                database=db.database,
                connect_timeout=5,
                autocommit=autocommit,
                program_name=app,
                client_flag=pymysql.constants.CLIENT.MULTI_STATEMENTS,
            )
            self.pid = self.raw.thread_id()

    def execute(self, sql: str, *args: Any) -> None:
        if _is_pg(self.db):
            self.raw.execute(sql, args or None)
        else:
            with self.raw.cursor() as cursor:
                cursor.execute(sql, args or None)
                while cursor.nextset():
                    pass

    def rows(self, sql: str) -> list[tuple[Any, ...]]:
        if _is_pg(self.db):
            return list(self.raw.execute(sql).fetchall())
        with self.raw.cursor() as cursor:
            cursor.execute(sql)
            return list(cursor.fetchall())

    def rollback(self) -> None:
        self.raw.rollback()

    def close(self) -> None:
        with contextlib.suppress(Exception):
            self.raw.close()

    def abandon(self) -> None:
        """Some sem se despedir (sem COMMIT, sem QUIT): o servidor percebe que o cliente sumiu."""
        with contextlib.suppress(Exception):
            if _is_pg(self.db):
                self.raw.pgconn.finish()
            else:
                self.raw._sock.shutdown(socket.SHUT_RDWR)
                self.raw._sock.close()


def _admin(db: SampleDatabase) -> Conn:
    """PostgreSQL: o `dbcheckup` já é superusuário. MySQL: precisa do root para mexer em contas."""
    return Conn(db, admin=True, app="dbcheckup-carga-admin")


def _quietly(action: Callable[[], Any]) -> None:
    with contextlib.suppress(Exception):
        action()


def _say(text: str) -> None:
    print(text, flush=True)


# ---------------------------------------------------------------- volume ------------------------


def volume(db: SampleDatabase, _args: argparse.Namespace) -> None:
    """150 tabelas `carga_t001..`, metade sem chave primária, todas com um índice que ninguém usa."""
    conn = Conn(db)
    for n in range(1, TABLE_COUNT + 1):
        name = f"carga_t{n:03d}"
        pk = "" if n % 2 == 0 else "PRIMARY KEY"
        if _is_pg(db):
            conn.execute(f"DROP TABLE IF EXISTS {name}")
            conn.execute(
                f"CREATE TABLE {name} (id integer {pk}, grp integer NOT NULL, note text, "
                "created_at timestamptz NOT NULL DEFAULT now())"
            )
            conn.execute(
                f"INSERT INTO {name} (id, grp, note) SELECT g, g % 50, 'linha ' || g "
                f"FROM generate_series(1, {2000 + n * 40}) g"
            )
        else:
            conn.execute(f"DROP TABLE IF EXISTS {name}")
            conn.execute(
                f"CREATE TABLE {name} (id INT NOT NULL {pk}, grp INT NOT NULL, note VARCHAR(100), "
                "created_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP) ENGINE = InnoDB"
            )
            conn.execute("SET SESSION cte_max_recursion_depth = 100000")
            conn.execute(
                f"INSERT INTO {name} (id, grp, note) WITH RECURSIVE s(g) AS "
                f"(SELECT 1 UNION ALL SELECT g + 1 FROM s WHERE g < {2000 + n * 40}) "
                "SELECT g, g % 50, CONCAT('linha ', g) FROM s"
            )
        conn.execute(f"CREATE INDEX idx_{name}_grp ON {name} (grp)")
    # uma tabela grande (400 mil linhas), para "tabela grande", tempo de consulta e progresso
    conn.execute("DROP TABLE IF EXISTS carga_eventos")
    if _is_pg(db):
        conn.execute(
            "CREATE TABLE carga_eventos (id bigserial PRIMARY KEY, kind integer NOT NULL, "
            "payload text, happened_at timestamptz NOT NULL DEFAULT now())"
        )
        conn.execute(
            "INSERT INTO carga_eventos (kind, payload) SELECT g % 20, repeat('x', 60) "
            "FROM generate_series(1, 400000) g"
        )
        conn.execute("ANALYZE")
    else:
        conn.execute(
            "CREATE TABLE carga_eventos (id BIGINT AUTO_INCREMENT PRIMARY KEY, kind INT NOT NULL, "
            "payload VARCHAR(100), happened_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP) "
            "ENGINE = InnoDB"
        )
        conn.execute("SET SESSION cte_max_recursion_depth = 1000000")
        conn.execute(
            "INSERT INTO carga_eventos (kind, payload) WITH RECURSIVE s(g) AS "
            "(SELECT 1 UNION ALL SELECT g + 1 FROM s WHERE g < 400000) "
            "SELECT g % 20, REPEAT('x', 60) FROM s"
        )
    conn.close()
    _say(f"criadas {TABLE_COUNT} tabelas carga_t* e a carga_eventos (400 mil linhas)")


# ---------------------------------------------------------------- fragmentacao ------------------


def fragmentacao(db: SampleDatabase, _args: argparse.Namespace) -> None:
    """Tabela com 70% das linhas apagadas: espaço livre (MySQL) e linhas mortas (PostgreSQL)."""
    conn = Conn(db)
    conn.execute("DROP TABLE IF EXISTS carga_fragmentada")
    if _is_pg(db):
        conn.execute(
            "CREATE TABLE carga_fragmentada (id integer PRIMARY KEY, payload text) "
            "WITH (autovacuum_enabled = false)"
        )
        conn.execute(
            "INSERT INTO carga_fragmentada SELECT g, repeat('y', 200) FROM generate_series(1, 300000) g"
        )
        conn.execute("DELETE FROM carga_fragmentada WHERE id % 10 < 7")
        conn.execute("UPDATE carga_fragmentada SET payload = repeat('z', 200) WHERE id % 10 = 8")
    else:
        conn.execute(
            "CREATE TABLE carga_fragmentada (id INT PRIMARY KEY, payload VARCHAR(250)) ENGINE = InnoDB"
        )
        conn.execute("SET SESSION cte_max_recursion_depth = 1000000")
        conn.execute(
            "INSERT INTO carga_fragmentada WITH RECURSIVE s(g) AS "
            "(SELECT 1 UNION ALL SELECT g + 1 FROM s WHERE g < 300000) SELECT g, REPEAT('y', 200) FROM s"
        )
        conn.execute("DELETE FROM carga_fragmentada WHERE id % 10 < 7")
    conn.close()
    time.sleep(3)  # dá tempo de a purga e as estatísticas do servidor andarem
    _say("tabela carga_fragmentada: 70% das linhas apagadas, sem VACUUM/OPTIMIZE")


# ---------------------------------------------------------------- estatisticas ------------------


def estatisticas(db: SampleDatabase, _args: argparse.Namespace) -> None:
    """Tabela analisada quando era pequena e muito alterada depois, sem ANALYZE (estatística velha)."""
    conn = Conn(db)
    conn.execute("DROP TABLE IF EXISTS carga_estatistica_velha")
    if _is_pg(db):
        conn.execute(
            "CREATE TABLE carga_estatistica_velha (id integer PRIMARY KEY, grp integer) "
            "WITH (autovacuum_enabled = false)"
        )
        conn.execute(
            "INSERT INTO carga_estatistica_velha SELECT g, g % 10 FROM generate_series(1, 100) g"
        )
        conn.execute("ANALYZE carga_estatistica_velha")
        conn.execute(
            "INSERT INTO carga_estatistica_velha SELECT g, g % 10 FROM generate_series(101, 200000) g"
        )
    else:
        conn.execute(
            "CREATE TABLE carga_estatistica_velha (id INT PRIMARY KEY, grp INT) ENGINE = InnoDB "
            "STATS_AUTO_RECALC = 0"
        )
        conn.execute("INSERT INTO carga_estatistica_velha VALUES (1, 1), (2, 2)")
        conn.execute("ANALYZE TABLE carga_estatistica_velha")
        conn.execute("SET SESSION cte_max_recursion_depth = 300000")
        conn.execute(
            "INSERT INTO carga_estatistica_velha WITH RECURSIVE s(g) AS "
            "(SELECT 3 UNION ALL SELECT g + 1 FROM s WHERE g < 200000) SELECT g, g % 10 FROM s"
        )
        # envelhece a estatística para 90 dias atrás (só no ambiente de teste, com o root)
        admin = _admin(db)
        admin.execute(
            "UPDATE mysql.innodb_table_stats SET last_update = NOW() - INTERVAL 90 DAY "
            "WHERE database_name = 'shop' AND table_name = 'carga_estatistica_velha'"
        )
        admin.close()
    conn.close()
    _say("tabela carga_estatistica_velha: 200 mil linhas novas desde o último ANALYZE")


# ---------------------------------------------------------------- contas ------------------------


def contas(db: SampleDatabase, _args: argparse.Namespace) -> None:
    """Várias contas: uma ativa, uma que nunca entrou, uma com limites e uma bloqueada."""
    admin = _admin(db)
    if _is_pg(db):
        for acc in ACCOUNTS:
            admin.execute(f"DROP ROLE IF EXISTS {acc}")
            admin.execute(f"CREATE ROLE {acc} LOGIN PASSWORD '{PASSWORD}'")
        admin.execute("ALTER ROLE carga_caio CONNECTION LIMIT 2")
        admin.execute("ALTER ROLE carga_caio SET statement_timeout = '30s'")
        admin.execute("ALTER ROLE carga_dani NOLOGIN")
        admin.execute("GRANT SELECT ON ALL TABLES IN SCHEMA public TO carga_ana, carga_caio")
    else:
        admin.execute("SET GLOBAL log_error_verbosity = 3")
        for acc in ACCOUNTS:
            admin.execute(f"DROP USER IF EXISTS '{acc}'@'%'")
            admin.execute(f"CREATE USER '{acc}'@'%' IDENTIFIED BY '{PASSWORD}'")
        admin.execute("GRANT SELECT ON shop.* TO 'carga_ana'@'%', 'carga_caio'@'%'")
        admin.execute("ALTER USER 'carga_caio'@'%' WITH MAX_USER_CONNECTIONS 2")
        admin.execute("ALTER USER 'carga_dani'@'%' ACCOUNT LOCK")
        # sem isto o app só vê consultas por conta se ligar o consumidor (intervenção do app)
        admin.execute(
            "UPDATE performance_schema.setup_consumers SET ENABLED = 'YES' "
            "WHERE NAME = 'events_statements_history_long'"
        )
    admin.close()
    # atividade da ana (várias consultas em tabelas diferentes) e uma entrada do caio
    queries = [
        "SELECT count(*) FROM orders WHERE status = 'new'",
        "SELECT count(*) FROM customers WHERE city = 'Recife'",
        "SELECT p.name FROM products p JOIN categories c ON c.id = p.category_id LIMIT 5",
        "SELECT count(*) FROM order_items WHERE product_id = 3",
        "SELECT count(*) FROM audit_log WHERE action = 'login'",
    ]
    for acc, how_many in (("carga_ana", 40), ("carga_caio", 5)):
        conn = Conn(db, user=acc, password=PASSWORD, app=f"carga-app-{acc[6:]}")
        for i in range(how_many):
            conn.rows(queries[i % len(queries)])
        conn.close()
    _say(
        "contas: carga_ana (ativa), carga_bia (nunca entrou), carga_caio (limite de 2 conexões),"
        " carga_dani (bloqueada). Senha de todas: carga"
    )


# ---------------------------------------------------------------- trafego -----------------------


def trafego(db: SampleDatabase, _args: argparse.Namespace) -> None:
    """Consultas que varrem tabelas inteiras e um índice que passa a ser usado."""
    conn = Conn(db, app="carga-app-trafego")
    for i in range(60):
        conn.rows(f"SELECT count(*) FROM audit_log WHERE action = 'acao-{i % 7}'")
        conn.rows(f"SELECT count(*) FROM customers WHERE city = 'cidade-{i % 9}'")
        conn.rows(f"SELECT count(*) FROM orders WHERE customer_id = {i + 1}")
    conn.close()
    _say("tráfego gerado: varreduras completas em audit_log e customers; idx_orders_customer usado")


# ---------------------------------------------------------------- logs --------------------------


def logs_formato(db: SampleDatabase, args: argparse.Namespace) -> None:
    """PostgreSQL: troca o formato do log (stderr, csvlog, jsonlog ou lista) e liga log_connections."""
    if not _is_pg(db):
        raise SystemExit("logs-formato só vale para o PostgreSQL")
    admin = _admin(db)
    admin.execute(f"ALTER SYSTEM SET log_destination = '{args.formato}'")
    admin.execute("ALTER SYSTEM SET log_connections = on")
    admin.execute("ALTER SYSTEM SET log_disconnections = on")
    admin.execute("SELECT pg_reload_conf()")
    admin.close()
    time.sleep(1)
    for i in range(5):
        Conn(db, app=f"carga-app-formato-{i}").close()
    _say(f"log_destination = {args.formato}, log_connections ligado; abra Logs de acesso")


def recusas(db: SampleDatabase, _args: argparse.Namespace) -> None:
    """Liga o registro de acessos e provoca recusas: senha errada, conta inexistente, conta bloqueada."""
    admin = _admin(db)
    if _is_pg(db):
        admin.execute("ALTER SYSTEM SET log_connections = on")
        admin.execute("ALTER SYSTEM SET log_disconnections = on")
        admin.execute("SELECT pg_reload_conf()")
    else:
        admin.execute("SET GLOBAL log_output = 'TABLE'")
        admin.execute("SET GLOBAL general_log = 'ON'")
    admin.close()
    time.sleep(1)
    attempts = [
        ("carga_ana", "senha-errada"),
        ("carga_ana", "outra-errada"),
        ("usuario_que_nao_existe", "x"),
        ("carga_dani", PASSWORD),
        ("admin", "admin"),
    ]
    refused = 0
    for user, password in attempts:
        try:
            Conn(db, user=user, password=password, app="carga-app-recusa").close()
        except Exception:
            refused += 1
    ok = Conn(db, user="dbcheckup", app="carga-app-ok")
    ok.rows("SELECT 1")
    ok.close()
    _say(f"{refused} tentativas recusadas e 1 acesso normal; registro de acessos ligado")


# ---------------------------------------------------------------- derrubadas --------------------


def derrubadas(db: SampleDatabase, _args: argparse.Namespace) -> None:
    """Conexões que o servidor derruba (tempo de ociosidade) e que somem sem avisar."""
    admin = _admin(db)
    if not _is_pg(db):
        admin.execute("SET GLOBAL log_error_verbosity = 3")
    admin.close()
    sessions: list[Conn] = []
    for i in range(3):
        c = Conn(db, app=f"carga-app-ocioso-{i}", autocommit=False)
        if _is_pg(db):
            c.execute("SET idle_in_transaction_session_timeout = '3s'")
            c.execute("SELECT 1")  # abre a transação e fica parado: o servidor encerra
        else:
            c.execute("SET SESSION wait_timeout = 3")
        sessions.append(c)
    for i in range(3):
        c = Conn(db, app=f"carga-app-sumiu-{i}", autocommit=False)
        c.execute("SELECT 1")
        c.abandon()  # o cliente some sem se despedir
    time.sleep(6)
    for c in sessions:
        c.close()
    _say("3 sessões derrubadas por tempo e 3 que sumiram sem se despedir (veja Servidor/Usuários)")


# ---------------------------------------------------------------- consultas-pesadas -------------


def consultas_pesadas(db: SampleDatabase, _args: argparse.Namespace) -> None:
    """Consultas com ranking previsível: uma lenta, uma muito frequente e uma que lê a tabela toda."""
    admin = _admin(db)
    if _is_pg(db):
        admin.execute("CREATE EXTENSION IF NOT EXISTS pg_stat_statements")
    else:
        admin.execute(
            "UPDATE performance_schema.setup_consumers SET ENABLED = 'YES' "
            "WHERE NAME = 'statements_digest'"
        )
    admin.close()
    conn = Conn(db, app="carga-app-consultas")
    for name in ("carga_consulta_a", "carga_consulta_b"):
        conn.execute(f"DROP TABLE IF EXISTS {name}")
    if _is_pg(db):
        conn.execute("CREATE TABLE carga_consulta_a (id integer PRIMARY KEY, payload text)")
        conn.execute(
            "INSERT INTO carga_consulta_a SELECT g, 'item-' || g FROM generate_series(1, 100000) g"
        )
        conn.execute("CREATE TABLE carga_consulta_b (id integer PRIMARY KEY)")
        conn.execute("INSERT INTO carga_consulta_b VALUES (1)")
        slow = "SELECT pg_sleep(0.5), count(*) FROM carga_consulta_b"
    else:
        conn.execute("CREATE TABLE carga_consulta_a (id INT PRIMARY KEY, payload VARCHAR(40))")
        conn.execute("SET SESSION cte_max_recursion_depth = 1000000")
        conn.execute(
            "INSERT INTO carga_consulta_a WITH RECURSIVE s(g) AS "
            "(SELECT 1 UNION ALL SELECT g + 1 FROM s WHERE g < 100000) "
            "SELECT g, CONCAT('item-', g) FROM s"
        )
        conn.execute("CREATE TABLE carga_consulta_b (id INT PRIMARY KEY)")
        conn.execute("INSERT INTO carga_consulta_b VALUES (1)")
        slow = "SELECT SLEEP(0.5), count(*) FROM carga_consulta_b"
    for _ in range(4):  # lenta: 4 vezes, ~0,5 s cada (maior tempo total e médio)
        conn.rows(slow)
    for i in range(500):  # frequente e barata: 500 vezes (mais execuções)
        conn.rows(f"SELECT count(*) FROM carga_consulta_a WHERE id = {i + 1}")
    for _ in range(6):  # lê a tabela toda, sem índice (mais linhas lidas)
        conn.rows("SELECT count(*) FROM carga_consulta_a WHERE payload LIKE '%99%'")
    conn.close()
    _say(
        "consultas geradas: 4 lentas em carga_consulta_b, 500 frequentes e 6 varreduras em "
        "carga_consulta_a (veja a aba Consultas; filtre por carga_consulta_a)"
    )


# ---------------------------------------------------------------- limpar ------------------------


def limpar(db: SampleDatabase, _args: argparse.Namespace) -> None:
    """Remove tudo o que os cenários criaram e devolve as configurações ao padrão."""
    conn = Conn(db)
    if _is_pg(db):
        tables = [
            r[0]
            for r in conn.rows("SELECT tablename FROM pg_tables WHERE tablename LIKE 'carga\\_%'")
        ]
    else:
        tables = [
            r[0]
            for r in conn.rows(
                "SELECT table_name FROM information_schema.tables WHERE table_schema = 'shop' AND table_name LIKE 'carga\\_%'"
            )
        ]
    for t in tables:
        conn.execute(f"DROP TABLE IF EXISTS {t}" + (" CASCADE" if _is_pg(db) else ""))
    conn.close()
    admin = _admin(db)
    for acc in (*ACCOUNTS, "carga_ocioso"):
        if _is_pg(db):
            if admin.rows(f"SELECT 1 FROM pg_roles WHERE rolname = '{acc}'"):
                admin.execute(f"DROP OWNED BY {acc}")
            admin.execute(f"DROP ROLE IF EXISTS {acc}")
        else:
            admin.execute(f"DROP USER IF EXISTS '{acc}'@'%'")
    if _is_pg(db):
        for name in ("log_destination", "log_connections", "log_disconnections"):
            admin.execute(f"ALTER SYSTEM RESET {name}")
        admin.execute("SELECT pg_reload_conf()")
    else:
        admin.execute("SET GLOBAL general_log = 'OFF'")
        admin.execute("SET GLOBAL log_output = 'FILE'")
        admin.execute("SET GLOBAL log_error_verbosity = 2")
        admin.execute(
            "UPDATE performance_schema.setup_consumers SET ENABLED = 'NO' "
            "WHERE NAME = 'events_statements_history_long'"
        )
    admin.close()
    _say(f"removidas {len(tables)} tabelas carga_*, contas e configurações de teste")


def cenario_acessos(db: SampleDatabase, args: argparse.Namespace) -> None:
    """Módulo Acessos: grupos aninhados, usuários e tabelas de donos diferentes, com um
    estado inconsistente (tabela sem permissão do grupo). Objetos `acc_`; `--limpar` remove."""
    admin = _admin(db)
    try:
        if args.limpar:
            if _is_pg(db):
                acessos.limpar_postgresql(admin)
            else:
                acessos.limpar_mysql(admin)
            _say("acessos: removidos os grupos, usuários e schemas acc_*")
            return
        if _is_pg(db):
            acessos.preparar_postgresql(admin, db.database)
        else:
            acessos.preparar_mysql(admin)
    finally:
        admin.close()
    _say(
        "acessos: grupos acc_leitura <- acc_equipe, usuários acc_ana (no grupo), acc_bia, "
        f"acc_dono; schema/banco acc_vendas e acc_estoque. Senha: {acessos.PASSWORD}. "
        "O grupo lê acc_vendas.pedidos mas NÃO acc_vendas.itens (inconsistente de propósito)."
    )


# ---------------------------------------------------------------- cenários que seguram ----------


@contextlib.contextmanager
def cadeia_de_bloqueio(db: SampleDatabase, seconds: float) -> Iterator[str]:
    """A segura o pedido 1; B segura o pedido 2 e espera o 1; C espera o 2 (A -> B -> C)."""
    a = Conn(db, app="carga-cadeia-A", autocommit=False)
    b = Conn(db, app="carga-cadeia-B", autocommit=False)
    c = Conn(db, app="carga-cadeia-C", autocommit=False)
    wait = max(1, int(seconds) + 5)
    for conn in (b, c):
        conn.execute(
            "SET lock_timeout = 0"
            if _is_pg(db)
            else f"SET SESSION innodb_lock_wait_timeout = {wait}"
        )
    a.execute("UPDATE orders SET status = 'shipped' WHERE id = 1")
    b.execute("UPDATE orders SET status = 'shipped' WHERE id = 2")
    threads = [
        threading.Thread(
            target=_quietly,
            args=(lambda: b.execute("UPDATE orders SET status = 'paid' WHERE id = 1"),),
        ),
    ]
    threads[0].start()
    time.sleep(1)
    threads.append(
        threading.Thread(
            target=_quietly,
            args=(lambda: c.execute("UPDATE orders SET status = 'paid' WHERE id = 2"),),
        )
    )
    threads[1].start()
    try:
        yield "A (pedido 1) bloqueia B, que bloqueia C (pedido 2)"
    finally:
        # libera em ordem: A solta B, B solta C; cada um só desfaz depois de terminar de esperar
        _quietly(a.rollback)
        threads[0].join(timeout=10)
        _quietly(b.rollback)
        threads[1].join(timeout=10)
        _quietly(c.rollback)
        for conn in (a, b, c):
            conn.close()


@contextlib.contextmanager
def transacao_longa(db: SampleDatabase, _seconds: float) -> Iterator[str]:
    """Transação que altera 15 mil pedidos e fica aberta: segura locks sem ninguém esperando."""
    conn = Conn(db, app="carga-transacao-longa", autocommit=False)
    conn.execute("UPDATE orders SET status = status WHERE id <= 15000")
    try:
        yield "transação aberta com 15 mil linhas travadas, ninguém esperando"
    finally:
        _quietly(conn.rollback)
        conn.close()


@contextlib.contextmanager
def sessoes_paradas(db: SampleDatabase, _seconds: float) -> Iterator[str]:
    """20 sessões paradas: metade dentro de transação aberta, metade só conectada sem fazer nada."""
    sessions: list[Conn] = []
    for i in range(20):
        c = Conn(db, app=f"carga-parada-{i:02d}", autocommit=False)
        if i % 2 == 0:
            c.execute(f"UPDATE products SET stock = stock WHERE id = {i + 1}")
        else:
            c.rows("SELECT 1")
            c.rollback()  # sem transação aberta: PG idle, MySQL Sleep
        sessions.append(c)
    try:
        yield "10 sessões em transação parada e 10 só conectadas (idle / Sleep)"
    finally:
        for c in sessions:
            _quietly(c.rollback)
            c.close()


@contextlib.contextmanager
def muitas_conexoes(db: SampleDatabase, seconds: float) -> Iterator[str]:
    """60 conexões ao mesmo tempo, para o pico de conexões da aba Servidor."""
    sessions = [Conn(db, app=f"carga-pico-{i:02d}") for i in range(60)]
    for c in sessions:
        c.rows("SELECT 1")
    try:
        yield "60 conexões abertas ao mesmo tempo (o pico fica registrado no servidor)"
    finally:
        for c in sessions:
            c.close()


# ---------------------------------------------------------------- critérios ampliados ---


def _fill(  # noqa: PLR0913, PLR0917
    conn: Conn, table: str, rows: int, columns: str, expr_pg: str, expr_my: str
) -> None:
    """Enche `table` com `rows` linhas geradas pelas expressões de cada banco."""
    if _is_pg(conn.db):
        conn.execute(
            f"INSERT INTO {table} ({columns}) SELECT {expr_pg} FROM generate_series(1, {rows}) g"
        )
    else:
        conn.execute("SET SESSION cte_max_recursion_depth = 1000000")
        conn.execute(
            f"INSERT INTO {table} ({columns}) WITH RECURSIVE s(g) AS "
            f"(SELECT 1 UNION ALL SELECT g + 1 FROM s WHERE g < {rows}) SELECT {expr_my} FROM s"
        )


def indices(db: SampleDatabase, _args: argparse.Namespace) -> None:
    """Índice de baixa cardinalidade, tabela com índices demais, FK sem índice e invisível."""
    conn = Conn(db, app="carga-indices")
    for name in ("carga_filho", "carga_pai", "carga_indices"):
        conn.execute(f"DROP TABLE IF EXISTS {name}")
    pg = _is_pg(db)
    text = "text" if pg else "VARCHAR(40)"
    conn.execute(
        f"CREATE TABLE carga_indices (id INT PRIMARY KEY, status {text}, a INT, b INT, c INT, "
        "d INT, e INT, f INT, g INT, h INT, i INT, j INT, k INT)"
    )
    _fill(
        conn,
        "carga_indices",
        20000,
        "id, status, a, b, c, d, e, f, g, h, i, j, k",
        "g, (ARRAY['novo','pago','enviado'])[g % 3 + 1], g, g, g, g, g, g, g, g, g, g, g",
        "g, ELT(g % 3 + 1, 'novo', 'pago', 'enviado'), g, g, g, g, g, g, g, g, g, g, g",
    )
    conn.execute("CREATE INDEX carga_ix_status ON carga_indices (status)")  # baixa cardinalidade
    for col in "abcdefghijk":  # 12 índices com a chave primária: excesso por tabela
        conn.execute(f"CREATE INDEX carga_ix_{col} ON carga_indices ({col})")
    if not pg:
        conn.execute("CREATE INDEX carga_ix_invisivel ON carga_indices (a, b) INVISIBLE")
    conn.execute("CREATE TABLE carga_pai (id INT PRIMARY KEY)")
    conn.execute("INSERT INTO carga_pai VALUES (1)")
    if pg:  # PostgreSQL não cria índice sozinho na coluna da FK (no MySQL o InnoDB cria)
        conn.execute(
            "CREATE TABLE carga_filho (id INT PRIMARY KEY, pai_id INT REFERENCES carga_pai (id))"
        )
        conn.execute("INSERT INTO carga_filho VALUES (1, 1)")
    if pg:
        conn.execute("ANALYZE carga_indices")
    else:
        conn.execute("ANALYZE TABLE carga_indices")
    conn.close()
    _say(
        "criadas carga_indices (baixa cardinalidade em carga_ix_status, 12 índices"
        + ("" if pg else ", índice invisível carga_ix_invisivel")
        + ")"
        + (" e carga_filho (FK sem índice)" if pg else "")
        + "; veja Diagnóstico > Índices e tabelas"
    )


@contextlib.contextmanager
def transacao_grande(db: SampleDatabase, seconds: float) -> Iterator[str]:
    """Transação que mexe em 100 mil linhas e fica trabalhando (ativa, não parada)."""
    setup = Conn(db, app="carga-grande-prep")
    setup.execute("DROP TABLE IF EXISTS carga_grande")
    setup.execute("CREATE TABLE carga_grande (id INT PRIMARY KEY, v INT)")
    _fill(setup, "carga_grande", 100000, "id, v", "g, 0", "g, 0")
    setup.close()
    conn = Conn(db, app="carga-transacao-grande", autocommit=False)
    conn.execute("UPDATE carga_grande SET v = v + 1")  # 100 mil linhas modificadas e travadas
    nap = f"SELECT pg_sleep({int(seconds)})" if _is_pg(db) else f"SELECT SLEEP({int(seconds)})"
    worker = threading.Thread(target=_quietly, args=(lambda: conn.rows(nap),))
    worker.start()  # a sessão segue ativa dentro da transação
    try:
        yield (
            "transação ativa com 100 mil linhas alteradas; baixe 'transação longa' em "
            "Configurações (ex.: 5 s) para ela aparecer logo"
        )
    finally:
        worker.join(timeout=seconds + 5)
        _quietly(conn.rollback)
        conn.close()


@contextlib.contextmanager
def perto_do_timeout(db: SampleDatabase, _seconds: float) -> Iterator[str]:
    """3 sessões paradas com limite de ociosidade de 90 s; passam de 80% em 72 s."""
    sessions: list[Conn] = []
    if _is_pg(db):  # o limite fica no papel (é onde a regra o lê), não num SET da própria sessão
        admin = _admin(db)
        admin.execute("DROP ROLE IF EXISTS carga_ocioso")
        admin.execute(f"CREATE ROLE carga_ocioso LOGIN PASSWORD '{PASSWORD}'")
        admin.execute("ALTER ROLE carga_ocioso SET idle_session_timeout = '90s'")
        admin.close()
    for i in range(3):
        if _is_pg(db):
            c = Conn(db, user="carga_ocioso", password=PASSWORD, app=f"carga-timeout-{i}")
        else:
            c = Conn(db, app=f"carga-timeout-{i}")
            c.execute("SET SESSION wait_timeout = 90")
        c.rows("SELECT 1")
        sessions.append(c)
    try:
        yield "3 sessões paradas com limite de 90 s: aparecem como 'perto do limite' após ~72 s"
    finally:
        for c in sessions:
            c.close()
        if _is_pg(db):
            admin = _admin(db)
            admin.execute("DROP ROLE IF EXISTS carga_ocioso")
            admin.close()


@contextlib.contextmanager
def metadata_lock(db: SampleDatabase, seconds: float) -> Iterator[str]:
    """A lê a tabela numa transação aberta; B tenta ALTER TABLE e espera o lock de tabela."""
    setup = Conn(db, app="carga-mdl-prep")
    setup.execute("DROP TABLE IF EXISTS carga_mdl")
    setup.execute("CREATE TABLE carga_mdl (id INT PRIMARY KEY, v INT)")
    setup.execute("INSERT INTO carga_mdl VALUES (1, 1)")
    setup.close()
    a = Conn(db, app="carga-mdl-A", autocommit=False)
    a.rows("SELECT * FROM carga_mdl")  # segura o lock de leitura da tabela até o fim da transação
    b = Conn(db, app="carga-mdl-B", autocommit=True)
    if _is_pg(db):
        b.execute("SET lock_timeout = 0")
    else:
        b.execute(f"SET SESSION lock_wait_timeout = {max(1, int(seconds) + 5)}")
    waiter = threading.Thread(
        target=_quietly, args=(lambda: b.execute("ALTER TABLE carga_mdl ADD COLUMN extra INT"),)
    )
    waiter.start()
    time.sleep(1)
    try:
        yield "A segura carga_mdl numa transação aberta e B espera o lock para fazer ALTER TABLE"
    finally:
        _quietly(a.rollback)
        waiter.join(timeout=10)
        a.close()
        b.close()


PREPARE: dict[str, Callable[[SampleDatabase, argparse.Namespace], None]] = {
    "volume": volume,
    "fragmentacao": fragmentacao,
    "estatisticas": estatisticas,
    "contas": contas,
    "trafego": trafego,
    "consultas-pesadas": consultas_pesadas,
    "indices": indices,
    "logs-formato": logs_formato,
    "recusas": recusas,
    "derrubadas": derrubadas,
    "acessos": cenario_acessos,
    "limpar": limpar,
}
HOLD: dict[str, Callable[[SampleDatabase, float], contextlib.AbstractContextManager[str]]] = {
    "cadeia-de-bloqueio": cadeia_de_bloqueio,
    "transacao-longa": transacao_longa,
    "sessoes-paradas": sessoes_paradas,
    "muitas-conexoes": muitas_conexoes,
    "transacao-grande": transacao_grande,
    "perto-do-timeout": perto_do_timeout,
    "metadata-lock": metadata_lock,
}


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m testenv.carga", description=__doc__)
    parser.add_argument("cenario", choices=["lista", *sorted(PREPARE), *sorted(HOLD)])
    parser.add_argument(
        "--engine", choices=["postgresql", "mysql", "mysql80"], default="postgresql"
    )
    parser.add_argument(
        "--seconds",
        type=float,
        default=180.0,
        help="quanto tempo os cenários que seguram ficam ativos",
    )
    parser.add_argument(
        "--limpar", action="store_true", help="acessos: remove o cenário em vez de criar"
    )
    parser.add_argument(
        "--formato", default="csvlog", help="logs-formato: stderr, csvlog, jsonlog ou lista"
    )
    args = parser.parse_args(argv)
    if args.cenario == "lista":
        print("preparam e terminam:", ", ".join(sorted(PREPARE)))
        print("seguram até Ctrl+C ou --seconds:", ", ".join(sorted(HOLD)))
        return 0
    db = database(args.engine)
    if not db.is_up():
        print(
            f"{db.engine} não responde em {db.host}:{db.port}. Suba o ambiente:\n"
            "  docker compose -f testenv/compose.yaml up -d --wait",
            file=sys.stderr,
        )
        return 2
    if args.cenario in PREPARE:
        PREPARE[args.cenario](db, args)
        return 0
    with HOLD[args.cenario](db, args.seconds) as message:
        _say(f"cenário '{args.cenario}' ativo em {args.engine} por {args.seconds:.0f}s: {message}")
        _say("Ctrl+C encerra antes; ao sair, tudo é desfeito")
        with contextlib.suppress(KeyboardInterrupt):
            time.sleep(args.seconds)
    _say("cenário encerrado, tudo desfeito")
    return 0


if __name__ == "__main__":
    sys.exit(main())
