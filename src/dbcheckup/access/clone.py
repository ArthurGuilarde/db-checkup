"""Clonar permissões: deixar o destino com as mesmas permissões da origem.

Compara as permissões DIRETAS da origem e do destino (as herdadas de grupos não entram: o grupo
vem pela associação) e devolve:

- `items`: o que muda, por objeto (`grant`: o destino ganha o que falta; `revoke`: perde o que tem
  a mais; `join`/`leave`: entra ou sai de um grupo);
- `actions`: as intervenções do catálogo, ORDENADAS, com os parâmetros prontos e o comando exato
  (`summary`, montado pelo próprio catálogo): entrar nos grupos, conceder, revogar e sair dos
  grupos, para o destino nunca ficar sem acesso no meio. Uma ação por objeto, com a lista exata
  de permissões a mudar;
- `warnings`: o que ficou fora e o usuário precisa saber (dono de objetos, atributos do papel,
  GRANT OPTION, permissões por coluna e em rotinas, outro banco, permissão que o app não
  conhece...), cada um com a contagem.

Leitura somente leitura: nada aqui altera o banco; a tela roda as ações uma a uma pelo
`interventions.run` (modo seguro e histórico de cada passo).

PostgreSQL: bancos (todos), schemas, tabelas/visões/tabelas estrangeiras e sequências do banco da
conexão, permissões padrão (`ALTER DEFAULT PRIVILEGES`, por dono e schema) e grupos. Objetos de que
a origem ou o destino é dono ficam fora (ser dono não é permissão), e `PUBLIC` é ignorado.
MySQL: globais (estáticas e dinâmicas), banco e tabela, e roles com a marca de role padrão.
"""

from __future__ import annotations

from collections.abc import Callable, Iterable
from typing import Any, Literal, TypedDict

from dbcheckup.access.grants import (
    AccessGrantsError,
    my_priv_name,
    resolve_account,
)
from dbcheckup.dbaccess import DbAccessError, ErrorKind, Session
from dbcheckup.interventions.access_grants import (
    MYSQL_DATABASE_PRIVS,
    MYSQL_GLOBAL_PRIVS,
    MYSQL_OBJECT_PRIVS,
    MYSQL_REVOKE_OPTION,
    PG_DATABASE_PRIVS,
    PG_SCHEMA_PRIVS,
    PG_SEQUENCE_PRIVS,
    PG_TABLE_LEVEL_PRIVS,
)
from dbcheckup.interventions.catalog import get_intervention, render_statements
from dbcheckup.server.reader import NotReadOnlyError

MYSQL_ROLES_MAJOR = 8
_SYSTEM = "n.nspname <> 'information_schema' AND n.nspname !~ '^pg_'"

CloneKind = Literal["grant", "revoke", "join", "leave"]
#: ordem em que as ações rodam
_PHASES: tuple[CloneKind, ...] = ("join", "grant", "revoke", "leave")


class CloneWarning:
    ATTRIBUTES_NOT_CLONED = "attributes_not_cloned"  # LOGIN, SUPERUSER, senha... (sempre)
    OWNED_OBJECTS = "owned_objects"  # PostgreSQL: dono não é permissão
    GRANT_OPTION = "grant_option"  # ADMIN OPTION de grupos não é clonado (GRANT OPTION é)
    COLUMN_PRIVILEGES = "column_privileges"
    ROUTINE_PRIVILEGES = "routine_privileges"
    OTHER_DATABASE = "other_database"  # PostgreSQL: só lê o banco da conexão
    SUPERUSER = "superuser"  # PostgreSQL: superusuário pode tudo sem permissão guardada
    GLOBAL_DEFAULTS = "global_defaults"  # padrão sem schema, de função, tipo ou schema
    UNKNOWN_PRIVILEGE = "unknown_privilege"
    SELF_MEMBERSHIP = "self_membership"  # grupo é a própria origem ou o destino
    ROLE_HOST = "role_host"  # MySQL: role com host que não seja % não cabe no comando
    NO_ROLES = "no_roles"  # MySQL 5.7: não há roles


class CloneWarningInfo(TypedDict):
    code: str
    #: quantos itens ficaram de fora (0 nos avisos só informativos)
    count: int
    #: números ou nomes de apoio ao texto (ex.: `source`/`target`, `privileges`)
    details: dict[str, Any]


class CloneItem(TypedDict):
    kind: CloneKind
    #: database | schema | table | sequence | default_tables | default_sequences | group |
    #: global (MySQL)
    type: str
    #: nome do objeto (`schema.tabela`, `banco.*`, grupo...)
    object: str
    #: PostgreSQL: dono das permissões padrão
    owner: str
    #: permissões a conceder ou revogar (vazio em join/leave)
    privileges: list[str]
    #: o item mexe só no direito de repassar (GRANT OPTION): `grant` = conceder com ele,
    #: `revoke` = tirar só ele
    option: bool
    #: posição da ação do plano que executa o item
    action: int


class CloneAction(TypedDict):
    intervention: str
    params: dict[str, Any]
    #: o comando exato, como o catálogo monta (mais de um comando: separados por `;` e quebra)
    summary: str


class CloneCounts(TypedDict):
    grant: int
    revoke: int
    join: int
    leave: int


class ClonePlan(TypedDict):
    engine: str
    source: str
    target: str
    items: list[CloneItem]
    actions: list[CloneAction]
    warnings: list[CloneWarningInfo]
    counts: CloneCounts


def _warn(code: str, count: int = 0, **details: Any) -> CloneWarningInfo:
    return {"code": code, "count": count, "details": details}


class _Builder:
    """Junta itens e ações, com a ordem das fases (entrar, conceder, revogar, sair)."""

    def __init__(self, engine: str) -> None:
        self.engine = engine
        self.entries: list[tuple[CloneKind, CloneItem, CloneAction]] = []

    def add(  # noqa: PLR0913, PLR0917
        self,
        kind: CloneKind,
        type_: str,
        label: str,
        intervention: str,
        params: dict[str, Any],
        privileges: list[str],
        owner: str = "",
        option: bool = False,
    ) -> None:
        item: CloneItem = {
            "kind": kind,
            "type": type_,
            "object": label,
            "owner": owner,
            "privileges": privileges,
            "option": option,
            "action": -1,
        }
        statements = render_statements(get_intervention(intervention), params)
        action: CloneAction = {
            "intervention": intervention,
            "params": params,
            "summary": ";\n".join(statements),
        }
        self.entries.append((kind, item, action))

    def build(self, source: str, target: str, warnings: list[CloneWarningInfo]) -> ClonePlan:
        items: list[CloneItem] = []
        actions: list[CloneAction] = []
        counts: CloneCounts = {"grant": 0, "revoke": 0, "join": 0, "leave": 0}
        for phase in _PHASES:
            for kind, item, action in self.entries:
                if kind != phase:
                    continue
                item["action"] = len(actions)
                items.append(item)
                actions.append(action)
                counts[kind] += 1
        return {
            "engine": self.engine,
            "source": source,
            "target": target,
            "items": items,
            "actions": actions,
            "warnings": warnings,
            "counts": counts,
        }


def _ordered(privileges: Iterable[str], choices: tuple[str, ...]) -> list[str]:
    """Na ordem das opções da intervenção, para o comando sair sempre igual."""
    rank = {c.upper(): i for i, c in enumerate(choices)}
    return sorted(set(privileges), key=lambda p: (rank.get(p.upper(), len(rank)), p))


def _diff(  # noqa: PLR0913, PLR0917
    builder: _Builder,
    key_label: str,
    type_: str,
    source: set[str],
    target: set[str],
    choices: tuple[str, ...],
    unknown: set[str],
    make: Callable[[str, list[str], bool], tuple[str, dict[str, Any]]],
    owner: str = "",
    source_option: set[str] | None = None,
    target_option: set[str] | None = None,
) -> None:
    """Conceder (origem − destino), revogar (destino − origem) e o GRANT OPTION.

    `source_option`/`target_option`: as permissões que cada lado tem com direito de repassar.
    Conceder com GRANT OPTION: o que a origem tem com ele e o destino não. Revogar só o direito:
    o que o destino tem com ele e a origem não, mas as duas têm a permissão.
    """
    allowed = {c.upper() for c in choices if not c.upper().startswith("ALL")}
    unknown.update(f"{key_label}: {p}" for p in (source | target) if p.upper() not in allowed)
    source = {p for p in source if p.upper() in allowed}
    target = {p for p in target if p.upper() in allowed}
    s_opt = {p for p in (source_option or set()) if p in source}
    t_opt = {p for p in (target_option or set()) if p in target}
    plans: tuple[tuple[str, bool, set[str]], ...] = (
        ("grant", False, (source - target) - s_opt),
        ("grant", True, {p for p in s_opt if p not in t_opt}),
        ("revoke", False, target - source),
        ("revoke", True, {p for p in (source & t_opt) if p not in s_opt}),
    )
    for kind, option, privs in plans:
        if not privs:
            continue
        listed = _ordered(privs, choices)
        intervention, params = make(kind, listed, option)
        builder.add(kind, type_, key_label, intervention, params, listed, owner, option)  # type: ignore[arg-type]


def _unknown_warning(unknown: set[str]) -> list[CloneWarningInfo]:
    if not unknown:
        return []
    return [_warn(CloneWarning.UNKNOWN_PRIVILEGE, len(unknown), privileges=sorted(unknown))]


# --- PostgreSQL ------------------------------------------------------------------------------

_PG_ROLES = "SELECT rolname::text, rolsuper FROM pg_catalog.pg_roles WHERE rolname = ANY(%s)"
# permissões diretas dos dois papéis: (tipo, schema, nome, dono, papel, permissão, com GRANT OPTION)
_PG_ACLS = f"""
SELECT 'database'::text, ''::text, d.datname::text, pg_catalog.pg_get_userbyid(d.datdba)::text,
       g.rolname::text, x.privilege_type::text, x.is_grantable
FROM pg_catalog.pg_database d
CROSS JOIN LATERAL pg_catalog.aclexplode(d.datacl) x
JOIN pg_catalog.pg_roles g ON g.oid = x.grantee
WHERE NOT d.datistemplate AND g.rolname = ANY(%s)
UNION ALL
SELECT 'schema', n.nspname::text, n.nspname::text, pg_catalog.pg_get_userbyid(n.nspowner)::text,
       g.rolname::text, x.privilege_type::text, x.is_grantable
FROM pg_catalog.pg_namespace n
CROSS JOIN LATERAL pg_catalog.aclexplode(n.nspacl) x
JOIN pg_catalog.pg_roles g ON g.oid = x.grantee
WHERE {_SYSTEM} AND g.rolname = ANY(%s)
UNION ALL
SELECT CASE WHEN c.relkind = 'S' THEN 'sequence' ELSE 'table' END, n.nspname::text,
       c.relname::text, pg_catalog.pg_get_userbyid(c.relowner)::text,
       g.rolname::text, x.privilege_type::text, x.is_grantable
FROM pg_catalog.pg_class c
JOIN pg_catalog.pg_namespace n ON n.oid = c.relnamespace
CROSS JOIN LATERAL pg_catalog.aclexplode(c.relacl) x
JOIN pg_catalog.pg_roles g ON g.oid = x.grantee
WHERE c.relkind IN ('r', 'p', 'v', 'm', 'f', 'S') AND {_SYSTEM} AND g.rolname = ANY(%s)
"""
# objetos de que cada papel é dono (fora da comparação): bancos, schemas e relações
_PG_OWNED = f"""
SELECT r.rolname::text,
  (SELECT count(*) FROM pg_catalog.pg_database d
   WHERE d.datdba = r.oid AND NOT d.datistemplate)
  + (SELECT count(*) FROM pg_catalog.pg_namespace n WHERE n.nspowner = r.oid AND {_SYSTEM})
  + (SELECT count(*) FROM pg_catalog.pg_class c
     JOIN pg_catalog.pg_namespace n ON n.oid = c.relnamespace
     WHERE c.relowner = r.oid AND c.relkind IN ('r', 'p', 'v', 'm', 'f', 'S') AND {_SYSTEM})
FROM pg_catalog.pg_roles r WHERE r.rolname = ANY(%s)
"""
# permissões por coluna e em funções (só contadas): (tipo, papel, quantidade)
_PG_COLUMN_FUNCTION = f"""
SELECT 'column'::text, g.rolname::text, count(*)
FROM pg_catalog.pg_attribute a
JOIN pg_catalog.pg_class c ON c.oid = a.attrelid
JOIN pg_catalog.pg_namespace n ON n.oid = c.relnamespace
CROSS JOIN LATERAL pg_catalog.aclexplode(a.attacl) x
JOIN pg_catalog.pg_roles g ON g.oid = x.grantee
WHERE a.attacl IS NOT NULL AND NOT a.attisdropped AND {_SYSTEM} AND g.rolname = ANY(%s)
  AND pg_catalog.pg_get_userbyid(c.relowner)::text <> ALL(%s)
GROUP BY g.rolname
UNION ALL
SELECT 'routine', g.rolname::text, count(*)
FROM pg_catalog.pg_proc p
JOIN pg_catalog.pg_namespace n ON n.oid = p.pronamespace
CROSS JOIN LATERAL pg_catalog.aclexplode(p.proacl) x
JOIN pg_catalog.pg_roles g ON g.oid = x.grantee
WHERE p.proacl IS NOT NULL AND {_SYSTEM} AND g.rolname = ANY(%s)
  AND pg_catalog.pg_get_userbyid(p.proowner)::text <> ALL(%s)
GROUP BY g.rolname
"""
# permissões padrão dadas aos dois papéis: (dono, schema ou '', tipo, papel, permissão, opção)
_PG_DEFAULTS = """
SELECT pg_catalog.pg_get_userbyid(d.defaclrole)::text, COALESCE(n.nspname, '')::text,
       d.defaclobjtype::text, g.rolname::text, x.privilege_type::text, x.is_grantable
FROM pg_catalog.pg_default_acl d
LEFT JOIN pg_catalog.pg_namespace n ON n.oid = d.defaclnamespace
CROSS JOIN LATERAL pg_catalog.aclexplode(d.defaclacl) x
JOIN pg_catalog.pg_roles g ON g.oid = x.grantee
WHERE g.rolname = ANY(%s)
"""
_PG_MEMBERSHIPS = """
SELECT g.rolname::text, m.rolname::text, am.admin_option
FROM pg_catalog.pg_auth_members am
JOIN pg_catalog.pg_roles g ON g.oid = am.roleid
JOIN pg_catalog.pg_roles m ON m.oid = am.member
WHERE m.rolname = ANY(%s)
"""
_PG_OBJECT_CHOICES = {
    "database": PG_DATABASE_PRIVS,
    "schema": PG_SCHEMA_PRIVS,
    "table": PG_TABLE_LEVEL_PRIVS,
    "sequence": PG_SEQUENCE_PRIVS,
}
_PG_DEFAULT_TYPES = {"r": "tables", "S": "sequences"}


def _pg_make(
    kind: str, schema: str, name: str, target: str
) -> Callable[[str, list[str], bool], tuple[str, dict[str, Any]]]:
    def make(action: str, privs: list[str], option: bool) -> tuple[str, dict[str, Any]]:
        prefix = f"postgresql.access.{action}_{kind}"
        params: dict[str, Any]
        if kind == "database":
            params = {"database": name, "privs": privs, "grantee": target}
        elif kind == "schema":
            params = {"schema": name, "privs": privs, "grantee": target}
        else:
            key = "sequence" if kind == "sequence" else "table"
            params = {"schema": schema, "privs": privs, key: name, "grantee": target}
        return prefix, _with_option(action, params, option)

    return make


def _with_option(action: str, params: dict[str, Any], option: bool) -> dict[str, Any]:
    """`with_option` ao conceder, `option_only` ao tirar só o direito de repassar."""
    if option:
        params["with_option" if action == "grant" else "option_only"] = True
    return params


def _pg_objects(  # noqa: PLR0913, PLR0917
    builder: _Builder,
    session: Session,
    names: list[str],
    source: str,
    target: str,
    warnings: list[CloneWarningInfo],
) -> None:
    excluded = {source, target}
    rows = session.fetch_all(_PG_ACLS, (names, names, names))
    held: dict[tuple[str, str, str], dict[str, set[str]]] = {}
    opts: dict[tuple[str, str, str], dict[str, set[str]]] = {}
    for kind, schema, name, owner, who, priv, grantable in rows:
        if str(owner) in excluded:
            continue
        key = (str(kind), str(schema), str(name))
        sides = held.setdefault(key, {source: set(), target: set()})
        sides[str(who)].add(str(priv))
        if grantable:
            opts.setdefault(key, {source: set(), target: set()})[str(who)].add(str(priv))
    unknown: set[str] = set()
    order = {"database": 0, "schema": 1, "table": 2, "sequence": 3}
    for (kind, schema, name), sides in sorted(held.items(), key=lambda e: (order[e[0][0]], e[0])):
        label = name if kind in ("database", "schema") else f"{schema}.{name}"
        _diff(
            builder,
            label,
            kind,
            sides[source],
            sides[target],
            _PG_OBJECT_CHOICES[kind],
            unknown,
            _pg_make(kind, schema, name, target),
            source_option=opts.get((kind, schema, name), {}).get(source),
            target_option=opts.get((kind, schema, name), {}).get(target),
        )
    warnings.extend(_unknown_warning(unknown))


def _pg_defaults(  # noqa: PLR0913, PLR0917
    builder: _Builder,
    session: Session,
    names: list[str],
    source: str,
    target: str,
    warnings: list[CloneWarningInfo],
) -> None:
    held: dict[tuple[str, str, str], dict[str, set[str]]] = {}
    other = 0
    opts: dict[tuple[str, str, str], dict[str, set[str]]] = {}
    for raw_owner, raw_schema, raw_type, raw_who, priv, grantable in session.fetch_all(
        _PG_DEFAULTS, (names,)
    ):
        owner, schema, objtype, who = str(raw_owner), str(raw_schema), str(raw_type), str(raw_who)
        if owner in (source, target) or who == owner:
            continue  # o dono já tem o que cria; ser dono não é permissão
        if schema == "" or objtype not in _PG_DEFAULT_TYPES:
            other += 1
            continue
        sides = held.setdefault((owner, schema, objtype), {source: set(), target: set()})
        sides[who].add(str(priv))
        if grantable:
            opts.setdefault((owner, schema, objtype), {source: set(), target: set()})[who].add(
                str(priv)
            )
    unknown: set[str] = set()
    for (owner, schema, objtype), sides in sorted(
        held.items(), key=lambda e: (e[0][0], e[0][1], e[0][2] != "r")
    ):
        what = _PG_DEFAULT_TYPES[objtype]
        choices = PG_TABLE_LEVEL_PRIVS if what == "tables" else PG_SEQUENCE_PRIVS

        def make(  # noqa: PLR0913, PLR0917
            action: str,
            privs: list[str],
            option: bool,
            owner: str = owner,
            schema: str = schema,
            what: str = what,
        ) -> tuple[str, dict[str, Any]]:
            return f"postgresql.access.{action}_default_{what}", _with_option(
                action,
                {"owner": owner, "schema": schema, "privs": privs, "grantee": target},
                option,
            )

        _diff(
            builder,
            f"{owner} → {schema}",
            f"default_{what}",
            sides[source],
            sides[target],
            choices,
            unknown,
            make,
            owner,
            source_option=opts.get((owner, schema, objtype), {}).get(source),
            target_option=opts.get((owner, schema, objtype), {}).get(target),
        )
    warnings.extend(_unknown_warning(unknown))
    if other:
        warnings.append(_warn(CloneWarning.GLOBAL_DEFAULTS, other))


def _pg_groups(  # noqa: PLR0913, PLR0917
    builder: _Builder,
    session: Session,
    names: list[str],
    source: str,
    target: str,
    warnings: list[CloneWarningInfo],
) -> None:
    groups: dict[str, set[str]] = {source: set(), target: set()}
    option = 0
    for group, member, admin in session.fetch_all(_PG_MEMBERSHIPS, (names,)):
        groups[str(member)].add(str(group))
        option += 1 if admin else 0
    skipped = 0
    for kind, names_ in (
        ("join", sorted(groups[source] - groups[target])),
        ("leave", sorted(groups[target] - groups[source])),
    ):
        for group in names_:
            if group in (source, target):
                skipped += 1
                continue
            add = kind == "join"
            builder.add(
                kind,  # type: ignore[arg-type]
                "group",
                group,
                f"postgresql.access.group.{'add' if add else 'remove'}_member",
                {"group": group, "user": target},
                [],
            )
    if skipped:
        warnings.append(_warn(CloneWarning.SELF_MEMBERSHIP, skipped))
    if option:
        warnings.append(_warn(CloneWarning.GRANT_OPTION, option))


def _pg_extra_warnings(  # noqa: PLR0913, PLR0917
    session: Session,
    names: list[str],
    source: str,
    target: str,
    supers: dict[str, bool],
    warnings: list[CloneWarningInfo],
) -> None:
    owned = {str(r[0]): int(r[1]) for r in session.fetch_all(_PG_OWNED, (names,))}
    if owned.get(source) or owned.get(target):
        warnings.append(
            _warn(
                CloneWarning.OWNED_OBJECTS,
                owned.get(source, 0) + owned.get(target, 0),
                source=owned.get(source, 0),
                target=owned.get(target, 0),
            )
        )
    counts: dict[str, dict[str, int]] = {"column": {}, "routine": {}}
    for kind, who, count in session.fetch_all(_PG_COLUMN_FUNCTION, (names, names, names, names)):
        counts[str(kind)][str(who)] = int(count)
    for kind, code in (
        ("column", CloneWarning.COLUMN_PRIVILEGES),
        ("routine", CloneWarning.ROUTINE_PRIVILEGES),
    ):
        found = counts[kind]
        if found:
            warnings.append(
                _warn(
                    code,
                    sum(found.values()),
                    source=found.get(source, 0),
                    target=found.get(target, 0),
                )
            )
    if supers.get(source):
        warnings.append(
            _warn(CloneWarning.SUPERUSER, 1, source=True, target=supers.get(target, False))
        )
    warnings.append(_warn(CloneWarning.OTHER_DATABASE))


_PG_SESSION_USER = "SELECT session_user::text"
_MY_CURRENT_USER = "SELECT CURRENT_USER()"
#: permissões globais que fazem da conta um administrador no MySQL (destino protegido)
MYSQL_ADMIN_PRIVS = frozenset({"SUPER", "SYSTEM_USER", "ALL PRIVILEGES"})
PROTECTED_REASONS = {
    "connection_user": "é o usuário que o app usa nesta conexão: o clone poderia tirar o acesso "
    "do próprio app no meio da execução",
    "superuser": "é superusuário: revogar o que ele tem por engano é difícil de desfazer",
    "admin": "é administrador (root, SUPER ou SYSTEM_USER): revogar o que ele tem por engano é "
    "difícil de desfazer",
    # A origem é admin e o destino não: o clone daria a ele o poder de admin
    # (só com o destino já admin antes, dado por fora do clone)
    "source_superuser": "não é superusuário e a origem é: dê antes o SUPERUSER ao destino, por "
    "fora do clone",
    "source_admin": "não é administrador e a origem é (SUPER, SYSTEM_USER ou ALL global): dê "
    "antes esse poder ao destino, por fora do clone",
}


def _refuse_target(label: str, reason: str) -> None:
    """Destino protegido. Para clonar para ele, tire antes o poder de admin, por fora."""
    raise AccessGrantsError(
        "protected_target",
        f"O destino {label} {PROTECTED_REASONS[reason]}.",
        {"name": label, "reason": reason},
    )


def _plan_postgres(session: Session, source: str, target: str) -> ClonePlan:
    names = [source, target]
    supers = {str(r[0]): bool(r[1]) for r in session.fetch_all(_PG_ROLES, (names,))}
    for name in names:
        if name not in supers:
            raise AccessGrantsError("role_not_found", f"O papel {name} não existe.", {"name": name})
    me = session.fetch_all(_PG_SESSION_USER)
    if me and str(me[0][0]) == target:
        _refuse_target(target, "connection_user")
    # Superusuário só com superusuário (os dois lados iguais); senão recusa
    if supers.get(target) and not supers.get(source):
        _refuse_target(target, "superuser")
    if supers.get(source) and not supers.get(target):
        _refuse_target(target, "source_superuser")
    builder = _Builder("postgresql")
    warnings: list[CloneWarningInfo] = [_warn(CloneWarning.ATTRIBUTES_NOT_CLONED)]
    _pg_objects(builder, session, names, source, target, warnings)
    _pg_defaults(builder, session, names, source, target, warnings)
    _pg_groups(builder, session, names, source, target, warnings)
    _pg_extra_warnings(session, names, source, target, supers, warnings)
    return builder.build(source, target, _finish_option(warnings))


def _finish_option(warnings: list[CloneWarningInfo]) -> list[CloneWarningInfo]:
    """Soma o ADMIN OPTION de grupos dos dois lados num só aviso (o GRANT OPTION das permissões é
    clonado; o de grupos não, porque tornaria o destino administrador do grupo)."""
    total = sum(w["count"] for w in warnings if w["code"] == CloneWarning.GRANT_OPTION)
    result = [w for w in warnings if w["code"] != CloneWarning.GRANT_OPTION]
    if total:
        result.append(_warn(CloneWarning.GRANT_OPTION, total))
    return result


# --- MySQL -----------------------------------------------------------------------------------

Account = tuple[str, str]
_MY_USER = "SELECT * FROM mysql.user WHERE (`User`, `Host`) IN ((%s, %s), (%s, %s))"
_MY_GLOBAL = (
    "SELECT `USER` AS `User`, `HOST` AS `Host`, PRIV, WITH_GRANT_OPTION "
    "FROM mysql.global_grants WHERE (`USER`, `HOST`) IN ((%s, %s), (%s, %s))"
)
_MY_DB = "SELECT * FROM mysql.db WHERE (`User`, `Host`) IN ((%s, %s), (%s, %s))"
_MY_TABLES = (
    "SELECT `User`, `Host`, `Db`, Table_name, Table_priv FROM mysql.tables_priv "
    "WHERE (`User`, `Host`) IN ((%s, %s), (%s, %s))"
)
_MY_COLUMNS = (
    "SELECT `User`, `Host`, count(*) FROM mysql.columns_priv "
    "WHERE (`User`, `Host`) IN ((%s, %s), (%s, %s)) GROUP BY `User`, `Host`"
)
_MY_ROUTINES = (
    "SELECT `User`, `Host`, count(*) FROM mysql.procs_priv "
    "WHERE (`User`, `Host`) IN ((%s, %s), (%s, %s)) GROUP BY `User`, `Host`"
)
_MY_EDGES = (
    "SELECT FROM_USER, FROM_HOST, TO_USER, TO_HOST, WITH_ADMIN_OPTION FROM mysql.role_edges "
    "WHERE (TO_USER, TO_HOST) IN ((%s, %s), (%s, %s))"
)
_MY_DEFAULT_ROLES = (
    "SELECT DEFAULT_ROLE_USER, DEFAULT_ROLE_HOST, `USER`, `HOST` FROM mysql.default_roles "
    "WHERE (`USER`, `HOST`) IN ((%s, %s), (%s, %s))"
)


def _text(value: Any) -> str:
    return "" if value is None else str(value)


class _MyHeld:
    """Permissões diretas de cada conta, por nível."""

    def __init__(self, accounts: tuple[Account, Account]) -> None:
        self.accounts = accounts
        self.global_: dict[Account, set[str]] = {a: set() for a in accounts}
        self.database: dict[tuple[str, str], dict[Account, set[str]]] = {}
        self.table: dict[tuple[str, str, str], dict[Account, set[str]]] = {}
        # o que cada conta tem com direito de repassar (GRANT OPTION), por nível
        self.global_opt: dict[Account, set[str]] = {a: set() for a in accounts}
        self.database_opt: dict[tuple[str, str], dict[Account, set[str]]] = {}
        self.table_opt: dict[tuple[str, str, str], dict[Account, set[str]]] = {}
        self.columns = {a: 0 for a in accounts}
        self.routines = {a: 0 for a in accounts}

    def slot(self, store: dict[Any, dict[Account, set[str]]], key: Any) -> dict[Account, set[str]]:
        return store.setdefault(key, {a: set() for a in self.accounts})


def _my_flags(row: dict[str, Any]) -> set[str]:
    return {
        my_priv_name(column)
        for column, value in row.items()
        if column.endswith("_priv") and column != "grant_priv" and _text(value) == "Y"
    }


def _my_load(session: Session, held: _MyHeld, *, has_roles: bool) -> None:
    flat = tuple(part for account in held.accounts for part in account)
    for row in session.query(_MY_USER, flat).dicts():
        account = (_text(row["user"]), _text(row["host"]))
        privs = _my_flags(row)
        held.global_[account] |= privs
        if _text(row.get("grant_priv")) == "Y":
            held.global_opt[account] |= privs  # o Grant do nível global vale para as estáticas
    if has_roles:
        for row in session.query(_MY_GLOBAL, flat).dicts():
            account = (_text(row["user"]), _text(row["host"]))
            held.global_[account].add(_text(row["priv"]))
            if _text(row["with_grant_option"]) == "Y":
                held.global_opt[account].add(_text(row["priv"]))
    for row in session.query(_MY_DB, flat).dicts():
        account = (_text(row["user"]), _text(row["host"]))
        key = (_text(row["db"]), "")
        privs = _my_flags(row)
        held.slot(held.database, key)[account] |= privs
        if _text(row.get("grant_priv")) == "Y":
            held.slot(held.database_opt, key)[account] |= privs
    for row in session.query(_MY_TABLES, flat).dicts():
        account = (_text(row["user"]), _text(row["host"]))
        key3 = (_text(row["db"]), _text(row["table_name"]), "")
        parts = [p for p in _text(row["table_priv"]).split(",") if p]
        found = {p.upper() for p in parts if p != "Grant"}
        held.slot(held.table, key3)[account] |= found
        if "Grant" in parts:
            held.slot(held.table_opt, key3)[account] |= found
    for sql, store in ((_MY_COLUMNS, held.columns), (_MY_ROUTINES, held.routines)):
        for user, host, count in session.fetch_all(sql, flat):
            store[(_text(user), _text(host))] = int(count)


def _my_make(
    level: str, db: str, table: str, user: str, host: str
) -> Callable[[str, list[str], bool], tuple[str, dict[str, Any]]]:
    def make(action: str, privs: list[str], option: bool) -> tuple[str, dict[str, Any]]:
        # revogar só o direito de repassar: no MySQL é a palavra GRANT OPTION no REVOKE
        revoke_option = option and action == "revoke"
        params: dict[str, Any] = {
            "privs": [MYSQL_REVOKE_OPTION] if revoke_option else privs,
            "user": user,
            "host": host,
        }
        if level != "global":
            params["database"] = db
        if level == "table":
            params["table"] = table
        if option and action == "grant":
            params["with_option"] = True
        return f"mysql.access.{action}_{level}", params

    return make


def _my_roles(
    builder: _Builder,
    session: Session,
    source: Account,
    target: Account,
    warnings: list[CloneWarningInfo],
) -> None:
    flat = (*source, *target)
    members: dict[Account, set[Account]] = {source: set(), target: set()}
    defaults: dict[Account, set[Account]] = {source: set(), target: set()}
    option = 0
    for fu, fh, tu, th, admin in session.fetch_all(_MY_EDGES, flat):
        members[(_text(tu), _text(th))].add((_text(fu), _text(fh)))
        option += 1 if _text(admin) == "Y" else 0
    for du, dh, u, h in session.fetch_all(_MY_DEFAULT_ROLES, flat):
        defaults[(_text(u), _text(h))].add((_text(du), _text(dh)))
    bad_host = 0
    skipped = 0
    for kind, roles in (
        ("join", sorted(members[source] - members[target])),
        ("leave", sorted(members[target] - members[source])),
    ):
        for role in roles:
            if role in (source, target):
                skipped += 1
                continue
            if role[1] != "%":
                bad_host += 1  # o comando do app escreve a role sem host (vale como '%')
                continue
            params = {"group": role[0], "user": target[0], "host": target[1]}
            if kind == "leave":
                name = "remove_member"
            else:
                name = "add_member_default" if role in defaults[source] else "add_member"
            builder.add(
                kind,  # type: ignore[arg-type]
                "group",
                role[0],
                f"mysql.access.group.{name}",
                params,
                [],
            )
    if bad_host:
        warnings.append(_warn(CloneWarning.ROLE_HOST, bad_host))
    if skipped:
        warnings.append(_warn(CloneWarning.SELF_MEMBERSHIP, skipped))
    if option:
        warnings.append(_warn(CloneWarning.GRANT_OPTION, option))


def _protect_mysql_target(
    session: Session, target: Account, target_privs: set[str], source_privs: set[str]
) -> None:
    """A conta da conexão e o root nunca são destino; admin (SUPER/SYSTEM_USER/ALL global)
    só clona para admin: os dois lados iguais."""
    user, host = target
    label = f"{user}@{host}"
    me = session.fetch_all(_MY_CURRENT_USER)
    if me and str(me[0][0]).rsplit("@", 1) == [user, host]:
        _refuse_target(label, "connection_user")
    target_admin = bool(target_privs & MYSQL_ADMIN_PRIVS)
    source_admin = bool(source_privs & MYSQL_ADMIN_PRIVS)
    if user == "root" or (target_admin and not source_admin):
        _refuse_target(label, "admin")
    if source_admin and not target_admin:
        _refuse_target(label, "source_admin")


def _plan_mysql(
    session: Session, source_name: str, source_host: str, target_name: str, target_host: str
) -> ClonePlan:
    try:
        source, _ = resolve_account(session, source_name, source_host)
        target, _ = resolve_account(session, target_name, target_host)
    except DbAccessError as exc:
        if exc.kind != ErrorKind.PERMISSION_DENIED:
            raise
        raise AccessGrantsError(
            "mysql_unreadable", "O usuário do app não lê o schema mysql.", {"detail": exc.detail}
        ) from None
    if source == target:
        raise AccessGrantsError(
            "invalid_params", "A origem e o destino são a mesma conta.", {"name": source[0]}
        )
    has_roles = (
        session.server_version.major >= MYSQL_ROLES_MAJOR
        and session.server_version.product == "mysql"
    )
    held = _MyHeld((source, target))
    try:
        _my_load(session, held, has_roles=has_roles)
    except DbAccessError as exc:
        if exc.kind != ErrorKind.PERMISSION_DENIED:
            raise
        raise AccessGrantsError(
            "mysql_unreadable", "O usuário do app não lê o schema mysql.", {"detail": exc.detail}
        ) from None
    _protect_mysql_target(session, target, held.global_[target], held.global_[source])
    user, host = target
    builder = _Builder("mysql")
    warnings: list[CloneWarningInfo] = [_warn(CloneWarning.ATTRIBUTES_NOT_CLONED)]
    unknown: set[str] = set()
    _diff(
        builder, "*.*", "global", held.global_[source], held.global_[target],
        MYSQL_GLOBAL_PRIVS, unknown, _my_make("global", "", "", user, host),
        source_option=held.global_opt[source], target_option=held.global_opt[target],
    )  # fmt: skip
    for (db, _), sides in sorted(held.database.items()):
        _diff(
            builder, f"{db}.*", "database", sides[source], sides[target],
            MYSQL_DATABASE_PRIVS, unknown, _my_make("database", db, "", user, host),
            source_option=held.database_opt.get((db, ""), {}).get(source),
            target_option=held.database_opt.get((db, ""), {}).get(target),
        )  # fmt: skip
    for (db, table, _), sides in sorted(held.table.items()):
        _diff(
            builder, f"{db}.{table}", "table", sides[source], sides[target],
            MYSQL_OBJECT_PRIVS, unknown, _my_make("table", db, table, user, host),
            source_option=held.table_opt.get((db, table, ""), {}).get(source),
            target_option=held.table_opt.get((db, table, ""), {}).get(target),
        )  # fmt: skip
    warnings.extend(_unknown_warning(unknown))
    for code, store in (
        (CloneWarning.COLUMN_PRIVILEGES, held.columns),
        (CloneWarning.ROUTINE_PRIVILEGES, held.routines),
    ):
        if store[source] or store[target]:
            warnings.append(
                _warn(
                    code, store[source] + store[target], source=store[source], target=store[target]
                )
            )
    if has_roles:
        _my_roles(builder, session, source, target, warnings)
    else:
        warnings.append(_warn(CloneWarning.NO_ROLES))
    return builder.build(
        f"{source[0]}@{source[1]}", f"{target[0]}@{target[1]}", _finish_option(warnings)
    )


# --- Leitura ---------------------------------------------------------------------------------


def read_clone_plan(
    session: Session,
    source: str,
    source_host: str,
    target: str,
    target_host: str,
) -> ClonePlan:
    """O que muda para o destino ficar com as permissões diretas da origem, e as ações em ordem."""
    if not session.read_only:
        raise NotReadOnlyError("A clonagem só lê em sessão somente leitura.")
    if not source or not target:
        raise AccessGrantsError("invalid_params", "Informe a origem e o destino.")
    if session.server_version.engine == "mysql":
        return _plan_mysql(session, source, source_host, target, target_host)
    if source == target:
        raise AccessGrantsError(
            "invalid_params", "A origem e o destino são o mesmo papel.", {"name": source}
        )
    return _plan_postgres(session, source, target)


__all__ = [
    "CloneAction",
    "CloneCounts",
    "CloneItem",
    "ClonePlan",
    "CloneWarning",
    "CloneWarningInfo",
    "read_clone_plan",
]
