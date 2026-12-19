"""Verificação de privilégios contra o ambiente de teste, com usuários limitados."""

from __future__ import annotations

import contextlib
import dataclasses
from collections.abc import Iterator

from dbcheckup.dbaccess import ConnectionParams, Session, open_session
from dbcheckup.privileges import PrivilegeReport, check_privileges
from testenv.settings import SampleDatabase

LIMITED = "priv_it_monitor"
PASSWORD = "priv-it-pass"


def _params(db: SampleDatabase, **change: object) -> ConnectionParams:
    params = ConnectionParams(
        engine="postgresql" if db.engine == "postgresql" else "mysql",
        host=db.host,
        port=db.port,
        username=db.user,
        password=db.password,
        database=db.database,
    )
    return dataclasses.replace(params, **change)  # type: ignore[arg-type]


def _check(db: SampleDatabase, **change: object) -> PrivilegeReport:
    session: Session = open_session(_params(db, **change))
    try:
        return check_privileges(session, session.server_version.engine, session.server_version)
    finally:
        session.close()


@contextlib.contextmanager
def _limited_user(db: SampleDatabase, statements: list[str], drop: str) -> Iterator[None]:
    admin = open_session(_params(db, read_only=False))
    try:
        with contextlib.suppress(Exception):
            admin.query(drop)
        for sql in statements:
            admin.query(sql)
        yield
    finally:
        with contextlib.suppress(Exception):
            admin.query(drop)
        admin.close()


def test_admin_user_reaches_the_top_level(any_db: SampleDatabase) -> None:
    """O usuário de teste (superusuário ou root) atende todas as categorias."""
    report = _check(any_db)
    assert report["level"] == "administracao"
    assert {s["status"] for s in report["features"].values()} == {"ok"}


def test_postgres_monitoring_role(pg_db: SampleDatabase) -> None:
    """Usuário com pg_monitor fica no nível monitoramento."""
    statements = [
        f"CREATE ROLE {LIMITED} LOGIN PASSWORD '{PASSWORD}'",
        f"GRANT pg_monitor TO {LIMITED}",
    ]
    with _limited_user(pg_db, statements, f"DROP ROLE IF EXISTS {LIMITED}"):
        report = _check(pg_db, username=LIMITED, password=PASSWORD)
    assert report["checks"]["superuser"] is False
    assert report["checks"]["pg_read_all_stats"] is True
    assert report["level"] in ("leitura", "monitoramento")  # depende da extensão no banco
    assert report["features"]["clients"]["status"] == "ok"
    assert report["features"]["extension"]["status"] == "blocked"
    assert report["features"]["sessions.kill"]["status"] == "partial"


def test_mysql_monitoring_user(mysql_db: SampleDatabase) -> None:
    """PROCESS e SELECT nos schemas de sistema: nível monitoramento, sem SUPER."""
    user = f"'{LIMITED}'@'%'"
    statements = [
        f"CREATE USER {user} IDENTIFIED BY '{PASSWORD}'",
        f"GRANT SELECT ON {mysql_db.database}.* TO {user}",
        f"GRANT PROCESS ON *.* TO {user}",
        f"GRANT SELECT ON performance_schema.* TO {user}",
        f"GRANT SELECT ON sys.* TO {user}",
        f"GRANT SELECT ON mysql.* TO {user}",
    ]
    with _limited_user(mysql_db, statements, f"DROP USER IF EXISTS {user}"):
        report = _check(mysql_db, username=LIMITED, password=PASSWORD)
    assert report["level"] == "monitoramento"
    assert report["checks"]["super"] is False
    assert report["features"]["clients"]["status"] == "ok"
    assert report["features"]["config"]["status"] == "blocked"
