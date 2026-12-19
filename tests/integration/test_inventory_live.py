"""Inventário de tabelas e índices contra o banco de exemplo."""

from __future__ import annotations

import datetime as dt
from pathlib import Path

from dbcheckup.dbaccess import ConnectionParams, open_session
from dbcheckup.inventory import UsageSnapshots, apply_mysql_usage, apply_usage, read_inventory
from dbcheckup.storage import Database
from testenv.settings import SampleDatabase


def test_inventory_lists_sample_tables_and_indexes(any_db: SampleDatabase) -> None:
    session = open_session(
        ConnectionParams(
            engine="postgresql" if any_db.engine == "postgresql" else "mysql",
            host=any_db.host,
            port=any_db.port,
            username=any_db.user,
            password=any_db.password,
            database=any_db.database,
        )
    )
    try:
        inventory = read_inventory(session)
    finally:
        session.close()
    tables = {t["name"]: t for t in inventory["tables"]}
    assert {"orders", "customers", "order_items", "audit_log"} <= set(tables)
    assert tables["audit_log"]["has_primary_key"] is False
    assert tables["orders"]["has_primary_key"] is True
    assert tables["orders"]["total_bytes"] > 0
    assert tables["orders"]["index_count"] >= 5
    indexes = {i["name"]: i for i in inventory["indexes"]}
    status = indexes["idx_orders_status_created"]
    assert status["columns"] == "status, created_at"
    assert status["table"] == "orders"
    assert not status["is_unique"]
    # o ambiente de teste dá permissão em mysql.innodb_index_stats: tamanho de todo índice
    assert inventory["index_sizes_available"] is True
    assert all(i["bytes"] is not None and i["bytes"] > 0 for i in inventory["indexes"])
    assert inventory["stats_since"]
    assert inventory["truncated"] is False


def test_mysql_inventory_has_maintenance_columns_and_postgres_does_not(
    any_db: SampleDatabase,
) -> None:
    session = open_session(
        ConnectionParams(
            engine="postgresql" if any_db.engine == "postgresql" else "mysql",
            host=any_db.host,
            port=any_db.port,
            username=any_db.user,
            password=any_db.password,
            database=any_db.database,
        )
    )
    try:
        inventory = read_inventory(session)
    finally:
        session.close()
    orders = next(t for t in inventory["tables"] if t["name"] == "orders")
    if any_db.engine == "postgresql":
        assert orders["free_bytes"] is None
        assert orders["stats_updated_at"] is None
        return
    # o seed roda ANALYZE TABLE: as estatísticas têm data e idade
    assert inventory["table_stats_available"] is True
    assert orders["free_bytes"] is not None
    assert orders["free_pct"] is not None
    assert orders["stats_updated_at"] is not None
    assert orders["stats_age_days"] is not None
    assert orders["stats_age_days"] >= 0


def test_postgres_reports_last_use_and_counts(pg_db: SampleDatabase) -> None:
    """Do PostgreSQL 16 em diante o inventário traz o último acesso e as contagens.

    no 15 (sem `last_seq_scan`/`last_idx_scan`) o app não quebra: traz as contagens,
    declara `usage_supported` falso e deixa o selo de uso como "unknown".
    """
    session = open_session(
        ConnectionParams(
            engine="postgresql",
            host=pg_db.host,
            port=pg_db.port,
            username=pg_db.user,
            password=pg_db.password,
            database=pg_db.database,
        )
    )
    try:
        # garante pelo menos uma leitura por varredura em `customers`
        session.fetch_all("SELECT count(*) FROM public.customers")
        inventory = apply_usage(read_inventory(session), {})
        session_major = session.server_version.major
    finally:
        session.close()
    customers = next(t for t in inventory["tables"] if t["name"] == "customers")
    if session_major < 16:
        assert inventory["usage_supported"] is False
        assert customers["inserts"] is not None
        assert {t["usage_status"] for t in inventory["tables"]} == {"unknown"}
        assert {i["usage_status"] for i in inventory["indexes"]} <= {"unknown"}
        assert all(t["last_used_at"] is None for t in inventory["tables"])
        return
    assert inventory["usage_supported"] is True
    # o valor é a contagem do servidor; ela zera depois de uma recuperação de falha, então só
    # se confere que veio um número
    assert customers["inserts"] is not None
    assert customers["inserts"] >= 0
    assert customers["usage_status"] in {"active", "idle", "inactive", "insufficient"}
    statuses = {t["usage_status"] for t in inventory["tables"]}
    assert "unknown" not in statuses
    # as estatísticas acabaram de ser lidas: quem foi usado agora é ativa
    used = [t for t in inventory["tables"] if t["last_used_at"]]
    assert used
    assert all(t["last_used_days"] is not None and t["last_used_days"] >= 0 for t in used)
    assert all(
        i["last_used_at"] is None or i["last_used_days"] is not None for i in inventory["indexes"]
    )


def test_mysql_84_usage_compares_stored_readings(mysql_db: SampleDatabase, tmp_path: Path) -> None:
    """Leituras guardadas em dias diferentes mostram o uso por comparação dos contadores."""
    params = ConnectionParams(
        engine="mysql",
        host=mysql_db.host,
        port=mysql_db.port,
        username=mysql_db.user,
        password=mysql_db.password,
        database=mysql_db.database,
    )
    db = Database(tmp_path / "app.db")
    with db.transaction() as conn:
        conn.execute(
            "INSERT INTO connections (id, name, engine, host, port, username) "
            "VALUES (1, 'c', 'mysql', 'h', 3306, 'u')"
        )
    store = UsageSnapshots(db, 1)
    today = dt.date.today()
    session = open_session(params)
    try:
        first = read_inventory(session)
        apply_mysql_usage(first, session, store, {}, today - dt.timedelta(days=5))
        assert first["usage_supported"] is True
        assert first["usage_note"] == "building"
        # a primeira leitura não tem o que comparar (tabela com contador > 0 fica "sem dados")
        # leitura de uma tabela entre as duas leituras: o contador sobe
        # (audit_log não tem índices: assim os outros testes, que contam índices sem uso, não mudam)
        session.fetch_all("SELECT COUNT(*) FROM shop.audit_log")
        second = read_inventory(session)
        apply_mysql_usage(second, session, store, {}, today)
    finally:
        session.close()
    customers = next(t for t in second["tables"] if t["name"] == "audit_log")
    assert customers["last_used_at"] is not None
    assert customers["usage_status"] in {"active", "idle"}
    assert customers["last_used_days"] is not None
    assert customers["last_used_days"] <= 5
    assert {i["usage_status"] for i in second["indexes"]} <= {
        "active",
        "idle",
        "inactive",
        "insufficient",
    }
    assert len(store.load()) == 2
