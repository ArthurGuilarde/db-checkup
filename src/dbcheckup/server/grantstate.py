"""Permissões diretas de um alvo, antes e depois de conceder ou revogar.

Só leitura. Devolve a lista de permissões que o usuário ou grupo tem DIRETAMENTE no alvo (sem as
herdadas de grupos): é exatamente o que um GRANT/REVOKE naquele alvo muda.
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from dbcheckup.dbaccess import Session

_PG_ACL = {
    "database": (
        "SELECT a.privilege_type FROM pg_catalog.pg_database o "
        "CROSS JOIN LATERAL aclexplode(o.datacl) a "
        "JOIN pg_catalog.pg_roles g ON g.oid = a.grantee "
        "WHERE o.datname = %s AND g.rolname = %s"
    ),
    "schema": (
        "SELECT a.privilege_type FROM pg_catalog.pg_namespace o "
        "CROSS JOIN LATERAL aclexplode(o.nspacl) a "
        "JOIN pg_catalog.pg_roles g ON g.oid = a.grantee "
        "WHERE o.nspname = %s AND g.rolname = %s"
    ),
    "table": (
        "SELECT a.privilege_type FROM pg_catalog.pg_class o "
        "JOIN pg_catalog.pg_namespace n ON n.oid = o.relnamespace "
        "CROSS JOIN LATERAL aclexplode(o.relacl) a "
        "JOIN pg_catalog.pg_roles g ON g.oid = a.grantee "
        "WHERE n.nspname = %s AND o.relname = %s AND g.rolname = %s"
    ),
}
# permissões que o papel tem em TODOS os objetos do tipo no schema (a interseção)
_PG_ALL = (
    "SELECT privilege_type FROM ("
    " SELECT a.privilege_type, o.oid FROM pg_catalog.pg_class o"
    " JOIN pg_catalog.pg_namespace n ON n.oid = o.relnamespace"
    " CROSS JOIN LATERAL aclexplode(o.relacl) a"
    " JOIN pg_catalog.pg_roles g ON g.oid = a.grantee"
    " WHERE n.nspname = %s AND g.rolname = %s AND o.relkind = ANY(%s)) t "
    "GROUP BY privilege_type "
    "HAVING count(DISTINCT oid) = ("
    " SELECT count(*) FROM pg_catalog.pg_class o2"
    " JOIN pg_catalog.pg_namespace n2 ON n2.oid = o2.relnamespace"
    " WHERE n2.nspname = %s AND o2.relkind = ANY(%s))"
)
_PG_DEFAULT = (
    "SELECT d.defaclobjtype, a.privilege_type FROM pg_catalog.pg_default_acl d "
    "JOIN pg_catalog.pg_namespace n ON n.oid = d.defaclnamespace "
    "JOIN pg_catalog.pg_roles o ON o.oid = d.defaclrole "
    "CROSS JOIN LATERAL aclexplode(d.defaclacl) a "
    "JOIN pg_catalog.pg_roles g ON g.oid = a.grantee "
    "WHERE n.nspname = %s AND o.rolname = %s AND g.rolname = %s"
)
MYSQL_ROLES_MAJOR = 8
_TABLE_KINDS = ["r", "p", "v", "m", "f"]
_SEQUENCE_KINDS = ["S"]


def _names(rows: list[tuple[Any, ...]], prefix: str = "") -> list[str]:
    return [f"{prefix}{row[0]}" for row in rows]


def _postgres(session: Session, level: str, p: Mapping[str, Any]) -> list[str]:
    who = str(p.get("grantee", ""))
    if level == "database":
        return _names(session.fetch_all(_PG_ACL["database"], (p["database"], who)))
    if level == "schema":
        return _names(session.fetch_all(_PG_ACL["schema"], (p["schema"], who)))
    if level in ("table", "sequence"):
        # pg_class guarda tabelas e sequências; o parâmetro da sequência tem outro nome
        relation = p["sequence"] if level == "sequence" else p["table"]
        return _names(session.fetch_all(_PG_ACL["table"], (p["schema"], relation, who)))
    schema = p["schema"]
    if level == "all_tables":
        tables = session.fetch_all(_PG_ALL, (schema, who, _TABLE_KINDS, schema, _TABLE_KINDS))
        seqs = session.fetch_all(_PG_ALL, (schema, who, _SEQUENCE_KINDS, schema, _SEQUENCE_KINDS))
        return _names(tables, "tables:") + _names(seqs, "sequences:")
    rows = session.fetch_all(_PG_DEFAULT, (schema, p["owner"], who))
    kinds = {"r": "tables:", "S": "sequences:"}
    return [f"{kinds.get(str(k), str(k) + ':')}{priv}" for k, priv in rows]


def _mysql_global(session: Session, user: str, host: str) -> list[str]:
    """Permissões globais diretas da conta: colunas `*_priv` de `mysql.user` e as dinâmicas."""
    # import local: `access.grants` importa o pacote `server` (ciclo se fosse no topo)
    from dbcheckup.access.grants import my_priv_name  # noqa: PLC0415

    result = session.query(
        "SELECT * FROM mysql.user WHERE `User` = %s AND `Host` = %s", (user, host)
    )
    found: list[str] = []
    for row in result.dicts():
        found.extend(
            my_priv_name(column)
            for column, value in row.items()
            if column.endswith("_priv") and column != "grant_priv" and str(value) == "Y"
        )
    if session.server_version.major >= MYSQL_ROLES_MAJOR:
        rows = session.fetch_all(
            "SELECT PRIV FROM mysql.global_grants WHERE `USER` = %s AND `HOST` = %s", (user, host)
        )
        found.extend(str(r[0]) for r in rows)
    return found


def _mysql(session: Session, level: str, p: Mapping[str, Any]) -> list[str]:
    account = f"'{p['user']}'@'{p['host']}'"
    if level == "global":
        return _mysql_global(session, str(p["user"]), str(p["host"]))
    if level == "database":
        rows = session.fetch_all(
            "SELECT PRIVILEGE_TYPE FROM information_schema.SCHEMA_PRIVILEGES "
            "WHERE GRANTEE = %s AND TABLE_SCHEMA = %s",
            (account, p["database"]),
        )
    else:
        rows = session.fetch_all(
            "SELECT PRIVILEGE_TYPE FROM information_schema.TABLE_PRIVILEGES "
            "WHERE GRANTEE = %s AND TABLE_SCHEMA = %s AND TABLE_NAME = %s",
            (account, p["database"], p["table"]),
        )
    return _names(rows)


def read_grant_state(
    session: Session, engine: str, level: str, params: Mapping[str, Any]
) -> list[str]:
    """As permissões diretas do alvo, em ordem alfabética (lista vazia: nenhuma)."""
    found = (
        _postgres(session, level, params)
        if engine == "postgresql"
        else _mysql(session, level, params)
    )
    return sorted(set(found))
