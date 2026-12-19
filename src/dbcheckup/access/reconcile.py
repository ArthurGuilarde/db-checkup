"""Reconciliar permissões no PostgreSQL: o que falta ao grupo e como corrigir.

Compara o que o grupo (modelo `read`, `read_write` ou `all`) tem de verdade (`has_*_privilege`,
que já conta herança e `PUBLIC`) com as tabelas, visões e sequências existentes de um schema (ou
de todos os do banco da conexão) e devolve:

- `items`: o que falta (`missing_grant`: objeto sem a permissão esperada; `missing_default`:
  schema sem `ALTER DEFAULT PRIVILEGES` para um dono que cria objetos);
- `actions`: execuções ORDENADAS das intervenções de permissão que corrigem (`grant_schema`,
  `grant_table` ou `grant_all_tables`, `grant_default`), com os parâmetros prontos. A tela roda
  cada uma pelo `interventions.run` (prévia, confirmação, antes/depois e histórico), e o usuário
  pode desmarcar as que não quer. Nenhuma intervenção nova: nada aqui altera o banco.

Leitura somente leitura. No MySQL não se aplica: `GRANT ... ON banco.*` já vale para tabelas
novas, então devolve `applicable=false` com a explicação.
"""

from __future__ import annotations

from typing import Any, TypedDict

from dbcheckup.access.grants import AccessGrantsError
from dbcheckup.dbaccess import Session
from dbcheckup.interventions.access_grants import (
    PG_TABLE_PRIVS,
    model_privileges,
)
from dbcheckup.server.reader import NotReadOnlyError

PG_MAINTAIN_MAJOR = 17
MODELS = ("read", "read_write", "all")
#: acima disso a correção usa um único `ON ALL TABLES IN SCHEMA` em vez de um `GRANT` por tabela
ALL_TABLES_THRESHOLD = 10
_SCHEMA_ALL = ("USAGE", "CREATE")
_SEQUENCE_ALL = ("USAGE", "SELECT", "UPDATE")


class ReconcileWarning:
    MYSQL_NOT_APPLICABLE = "mysql_not_applicable"
    SUPERUSER_OWNER = "superuser_owner"  # dono superusuário: o ALTER DEFAULT exige ser membro dele


class ReconcileItem(TypedDict):
    #: missing_grant | missing_default
    kind: str
    #: `schema` (missing_default ou permissão do schema) ou `schema.objeto`
    object: str
    #: schema | table | view | sequence (missing_grant) ou schema (missing_default)
    type: str
    owner: str
    missing: list[str]


class ReconcileAction(TypedDict):
    intervention: str
    params: dict[str, Any]
    #: o comando principal, sem tradução (o prévia completa vem da própria intervenção)
    summary: str


class ReconcilePlan(TypedDict):
    engine: str
    applicable: bool
    group: str
    schema: str | None
    model: str
    items: list[ReconcileItem]
    actions: list[ReconcileAction]
    warnings: list[str]
    #: por que não se aplica (pt e en); vazio quando se aplica
    explanation: dict[str, str]


MYSQL_EXPLANATION = {
    "pt": "No MySQL não há o que reconciliar: a permissão concedida em `banco.*` já vale para as "
    "tabelas criadas depois, de qualquer dono.",
    "en": "There is nothing to reconcile in MySQL: a permission granted on `database.*` already "
    "covers tables created later, by any owner.",
}

_ROLE = "SELECT oid::bigint FROM pg_catalog.pg_roles WHERE rolname = %s"
_SCHEMAS = """
SELECT n.nspname::text FROM pg_catalog.pg_namespace n
WHERE n.nspname <> 'information_schema' AND n.nspname !~ '^pg_'
  AND (%s::text IS NULL OR n.nspname = %s::text)
ORDER BY 1
"""
# faltas de schema, tabela/visão e sequência de uma vez: (tipo, schema, nome, dono, faltantes)
_MISSING = """
SELECT 'schema'::text, n.nspname::text, n.nspname::text,
       pg_catalog.pg_get_userbyid(n.nspowner)::text,
       ARRAY(SELECT p FROM unnest(%s::text[]) p
             WHERE NOT pg_catalog.has_schema_privilege(%s, n.oid, p))
FROM pg_catalog.pg_namespace n WHERE n.nspname = ANY(%s)
UNION ALL
SELECT CASE WHEN c.relkind = 'S' THEN 'sequence'
            WHEN c.relkind IN ('v', 'm') THEN 'view' ELSE 'table' END,
       n.nspname::text, c.relname::text, pg_catalog.pg_get_userbyid(c.relowner)::text,
       CASE WHEN c.relkind = 'S' THEN
         ARRAY(SELECT p FROM unnest(%s::text[]) p
               WHERE NOT pg_catalog.has_sequence_privilege(%s, c.oid, p))
       ELSE
         ARRAY(SELECT p FROM unnest(%s::text[]) p
               WHERE NOT pg_catalog.has_table_privilege(%s, c.oid, p))
       END
FROM pg_catalog.pg_class c JOIN pg_catalog.pg_namespace n ON n.oid = c.relnamespace
WHERE c.relkind IN ('r', 'p', 'v', 'm', 'f', 'S') AND n.nspname = ANY(%s)
ORDER BY 2, 3
"""
# quem cria objetos no schema: donos das relações e o dono do schema (schema, dono, superusuário)
_OWNERS = """
SELECT n.nspname::text, r.rolname::text, r.rolsuper
FROM pg_catalog.pg_namespace n
JOIN pg_catalog.pg_roles r ON r.oid = n.nspowner OR r.oid IN (
  SELECT c.relowner FROM pg_catalog.pg_class c
  WHERE c.relnamespace = n.oid AND c.relkind IN ('r', 'p', 'v', 'm', 'f', 'S'))
WHERE n.nspname = ANY(%s)
ORDER BY 1, 2
"""
# permissões padrão já dadas ao grupo: (schema ou '' para todos, dono, tipo, permissão)
_DEFAULTS = """
SELECT COALESCE(n.nspname, '')::text, pg_catalog.pg_get_userbyid(d.defaclrole)::text,
       d.defaclobjtype::text, x.privilege_type::text
FROM pg_catalog.pg_default_acl d
LEFT JOIN pg_catalog.pg_namespace n ON n.oid = d.defaclnamespace
CROSS JOIN LATERAL pg_catalog.aclexplode(d.defaclacl) x
WHERE x.grantee = %s::oid AND d.defaclobjtype IN ('r', 'S')
"""


def _expand(privs: tuple[str, ...], full: tuple[str, ...]) -> list[str]:
    """`ALL` vira a lista de permissões que ele cobre (para conferir uma a uma)."""
    return list(full) if "ALL" in privs else list(privs)


def _quote(name: str) -> str:
    return '"' + name.replace('"', '""') + '"'


def _summary(verb_privs: tuple[str, ...], target: str, group: str) -> str:
    return f"GRANT {', '.join(verb_privs)} ON {target} TO {_quote(group)}"


def _missing_defaults(  # noqa: PLR0913, PLR0917
    owners: list[tuple[str, str, bool]],
    defaults: list[tuple[str, str, str, str]],
    group: str,
    table_need: list[str],
    seq_need: list[str],
    table_privs: tuple[str, ...],
    seq_privs: tuple[str, ...],
) -> tuple[list[ReconcileItem], list[ReconcileAction], list[str]]:
    given: dict[tuple[str, str], set[str]] = {}
    for schema, owner, objtype, priv in defaults:
        # a regra sem schema (`''`) vale para todos os schemas do dono
        given.setdefault((schema, owner), set()).add(f"{objtype}:{priv}")
    items: list[ReconcileItem] = []
    actions: list[ReconcileAction] = []
    warnings: list[str] = []
    for schema, owner, is_super in owners:
        if owner == group:
            continue  # o próprio grupo já tem tudo nos objetos que cria
        have = given.get((schema, owner), set()) | given.get(("", owner), set())
        missing = [p for p in table_need if f"r:{p}" not in have]
        missing += [p for p in seq_need if f"S:{p}" not in have and p not in missing]
        if not missing:
            continue
        items.append(
            {
                "kind": "missing_default",
                "object": schema,
                "type": "schema",
                "owner": owner,
                "missing": missing,
            }
        )
        actions.append(
            {
                "intervention": "postgresql.access.grant_default",
                "params": {
                    "owner": owner,
                    "schema": schema,
                    "privs": list(table_privs),
                    "seq_privs": list(seq_privs),
                    "grantee": group,
                },
                "summary": f"ALTER DEFAULT PRIVILEGES FOR ROLE {_quote(owner)} IN SCHEMA "
                f"{_quote(schema)} " + _summary(table_privs, "TABLES", group),
            }
        )
        if is_super and ReconcileWarning.SUPERUSER_OWNER not in warnings:
            warnings.append(ReconcileWarning.SUPERUSER_OWNER)
    return items, actions, warnings


def _grant_actions(  # noqa: PLR0913, PLR0917
    schema: str,
    group: str,
    rows: list[tuple[str, str, str, str, list[str]]],
    table_privs: tuple[str, ...],
    seq_privs: tuple[str, ...],
    schema_privs: tuple[str, ...],
) -> tuple[list[ReconcileItem], list[ReconcileAction]]:
    items: list[ReconcileItem] = []
    actions: list[ReconcileAction] = []
    tables: list[str] = []
    has_sequence = False
    for kind, _sch, name, owner, missing in rows:
        if not missing:
            continue
        label = name if kind == "schema" else f"{schema}.{name}"
        items.append(
            {
                "kind": "missing_grant",
                "object": label,
                "type": kind,
                "owner": owner,
                "missing": list(missing),
            }
        )
        if kind == "sequence":
            has_sequence = True
        elif kind != "schema":
            tables.append(name)
    if any(i["type"] == "schema" for i in items):
        actions.append(
            {
                "intervention": "postgresql.access.grant_schema",
                "params": {"schema": schema, "privs": list(schema_privs), "grantee": group},
                "summary": _summary(schema_privs, f"SCHEMA {_quote(schema)}", group),
            }
        )
    if has_sequence or len(tables) > ALL_TABLES_THRESHOLD:
        actions.append(
            {
                "intervention": "postgresql.access.grant_all_tables",
                "params": {
                    "schema": schema,
                    "privs": list(table_privs),
                    "seq_privs": list(seq_privs),
                    "grantee": group,
                },
                "summary": _summary(table_privs, f"ALL TABLES IN SCHEMA {_quote(schema)}", group),
            }
        )
    else:
        actions.extend(
            {
                "intervention": "postgresql.access.grant_table",
                "params": {
                    "schema": schema,
                    "table": table,
                    "privs": list(table_privs),
                    "grantee": group,
                },
                "summary": _summary(table_privs, f"TABLE {_quote(schema)}.{_quote(table)}", group),
            }
            for table in tables
        )
    return items, actions


def _plan_postgres(session: Session, group: str, schema: str | None, model: str) -> ReconcilePlan:
    role = session.fetch_all(_ROLE, (group,))
    if not role:
        raise AccessGrantsError("role_not_found", f"O papel {group} não existe.", {"name": group})
    group_oid = int(role[0][0])
    table_privs = model_privileges("postgresql", model, "table")
    seq_privs = model_privileges("postgresql", model, "sequence")
    schema_privs = model_privileges("postgresql", model, "schema")
    full_table = (
        (*PG_TABLE_PRIVS[:-1], "MAINTAIN")
        if session.server_version.major >= PG_MAINTAIN_MAJOR
        else PG_TABLE_PRIVS[:-1]
    )
    table_need = _expand(table_privs, full_table)
    seq_need = _expand(seq_privs, _SEQUENCE_ALL)
    schema_need = _expand(schema_privs, _SCHEMA_ALL)
    schemas = [str(r[0]) for r in session.fetch_all(_SCHEMAS, (schema, schema))]
    plan: ReconcilePlan = {
        "engine": "postgresql",
        "applicable": True,
        "group": group,
        "schema": schema,
        "model": model,
        "items": [],
        "actions": [],
        "warnings": [],
        "explanation": {},
    }
    if not schemas:
        return plan
    rows = session.fetch_all(
        _MISSING,
        (
            schema_need,
            group,
            schemas,
            seq_need,
            group,
            table_need,
            group,
            schemas,
        ),
    )
    owners = [(str(r[0]), str(r[1]), bool(r[2])) for r in session.fetch_all(_OWNERS, (schemas,))]
    defaults = [
        (str(r[0]), str(r[1]), str(r[2]), str(r[3]))
        for r in session.fetch_all(_DEFAULTS, (group_oid,))
    ]
    by_schema: dict[str, list[tuple[str, str, str, str, list[str]]]] = {}
    for kind, sch, name, owner, missing in rows:
        by_schema.setdefault(str(sch), []).append(
            (str(kind), str(sch), str(name), str(owner), [str(m) for m in missing or []])
        )
    for sch in schemas:
        items, actions = _grant_actions(
            sch, group, by_schema.get(sch, []), table_privs, seq_privs, schema_privs
        )
        plan["items"].extend(items)
        plan["actions"].extend(actions)
    d_items, d_actions, d_warnings = _missing_defaults(
        owners, defaults, group, table_need, seq_need, table_privs, seq_privs
    )
    plan["items"].extend(d_items)
    plan["actions"].extend(d_actions)
    plan["warnings"].extend(d_warnings)
    return plan


def read_reconcile_plan(
    session: Session, group: str, schema: str | None = None, model: str = "read"
) -> ReconcilePlan:
    """O que falta ao grupo (no schema, ou em todos os do banco) e as intervenções que corrigem."""
    if not session.read_only:
        raise NotReadOnlyError("A reconciliação só lê em sessão somente leitura.")
    if not group:
        raise AccessGrantsError("invalid_params", "Informe o grupo.")
    if model not in MODELS:
        raise AccessGrantsError("invalid_params", f"Modelo desconhecido: {model}.")
    if session.server_version.engine == "mysql":
        return {
            "engine": "mysql",
            "applicable": False,
            "group": group,
            "schema": schema,
            "model": model,
            "items": [],
            "actions": [],
            "warnings": [ReconcileWarning.MYSQL_NOT_APPLICABLE],
            "explanation": dict(MYSQL_EXPLANATION),
        }
    return _plan_postgres(session, group, schema or None, model)


__all__ = [
    "ReconcileAction",
    "ReconcileItem",
    "ReconcilePlan",
    "ReconcileWarning",
    "read_reconcile_plan",
]
