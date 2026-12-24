"""Ações de Acessos em vários usuários de uma vez e remover usuário.

As ações em lote são as mesmas intervenções de um usuário só com a conta trocada
pelo parâmetro `accounts`: uma prévia, uma confirmação e um registro para todas. Se um comando de
uma conta falha, os seguintes **dela** não rodam e as outras contas seguem.

Remover usuário (`access.user.drop`) usa a mesma forma para uma conta ou várias. O app nunca remove
a conta da própria conexão nem contas do sistema (`refuse_own_account`), e não faz DROP OWNED nem
REASSIGN OWNED: se o papel possui objetos ou tem permissões, o PostgreSQL recusa.
"""

from __future__ import annotations

from dataclasses import replace
from typing import Any, Literal, TypedDict

from dbcheckup.access.roles import is_system_account, own_accounts
from dbcheckup.dbaccess import DbAccessError, Session
from dbcheckup.interventions import access_groups as _access_groups  # noqa: F401  (registra)
from dbcheckup.interventions.access_users import read_user_sessions
from dbcheckup.interventions.catalog import (
    Intervention,
    InterventionError,
    Param,
    get_intervention,
    register,
)

_ACCOUNTS = Param("accounts", "accounts")
_ACCOUNT = "{accounts:account}"
#: como cada intervenção de uma conta escreve a conta no comando
_SINGLE = ("{role:ident}", "{user:ident}", "{user:text}@{host:text}")
_SINGLE_PARAMS = frozenset({"role", "user", "host"})


def _t(pt: str, en: str) -> dict[str, str]:
    return {"pt": pt, "en": en}


def _many(
    base_id: str, title: dict[str, str], guard: Literal["disable"] | None = None, id: str = ""
) -> None:
    """A versão em lote de uma intervenção de usuário já registrada."""
    base = get_intervention(base_id)
    sql = base.sql
    for single in _SINGLE:
        sql = sql.replace(single, _ACCOUNT)
    register(
        replace(
            base,
            id=id or f"{base_id}_many",
            title=title,
            sql=sql,
            params=(*(p for p in base.params if p.name not in _SINGLE_PARAMS), _ACCOUNTS),
            repeat_param="accounts",
            keep_going=True,
            # a leitura de antes e depois e a lista de sessões são de uma conta só
            user_state=None,
            warns_sessions=False,
            account_guard=guard or base.account_guard,
        )
    )


for _engine in ("postgresql", "mysql"):
    _many(
        f"{_engine}.access.user.disable", _t("Inativar usuários", "Disable users"), guard="disable"
    )
    _many(f"{_engine}.access.user.enable", _t("Reativar usuários", "Enable users"))
    _many(
        f"{_engine}.access.user.password_expiry_set",
        _t("Definir a validade das senhas", "Set password expiry for users"),
    )
    _many(
        f"{_engine}.access.user.password_expiry_clear",
        _t("Tirar a validade das senhas", "Clear password expiry for users"),
    )
    _many(
        f"{_engine}.access.group.add_member",
        _t("Colocar usuários no grupo", "Add users to group"),
        id=f"{_engine}.access.user.add_to_group_many",
    )
    _many(
        f"{_engine}.access.group.remove_member",
        _t("Tirar usuários do grupo", "Remove users from group"),
        id=f"{_engine}.access.user.remove_from_group_many",
    )
_many(
    "mysql.access.group.add_member_default",
    _t(
        "Colocar usuários no grupo e ativar como role padrão",
        "Add users to group and make it a default role",
    ),
    id="mysql.access.user.add_to_group_default_many",
)

register(
    Intervention(
        id="postgresql.access.user.drop",
        engine="postgresql",
        title=_t("Remover usuário", "Remove user"),
        description=_t(
            "Exclui o papel do servidor (DROP ROLE). Não dá para desfazer: para só impedir a "
            "entrada, use Inativar.",
            "Drops the role from the server (DROP ROLE). It cannot be undone: to only block "
            "logins, use Disable.",
        ),
        effect=_t(
            "O usuário deixa de existir e sai dos grupos. Se ele possui objetos ou tem permissões "
            "concedidas em qualquer banco, o PostgreSQL recusa e nada muda: o app não faz DROP "
            "OWNED nem REASSIGN OWNED sozinho.",
            "The user no longer exists and leaves its groups. If it owns objects or has granted "
            "privileges in any database, PostgreSQL refuses and nothing changes: the app never "
            "runs DROP OWNED or REASSIGN OWNED by itself.",
        ),
        sql=f"DROP ROLE {_ACCOUNT}",
        params=(_ACCOUNTS,),
        docs=(
            ("https://www.postgresql.org/docs/17/sql-droprole.html", "PostgreSQL 17: DROP ROLE"),
        ),
        applies=_t(
            "Vale na hora e não dá para desfazer.", "Applies right away and cannot be undone."
        ),
        repeat_param="accounts",
        keep_going=True,
        account_guard="drop",
    )
)
register(
    Intervention(
        id="mysql.access.user.drop",
        engine="mysql",
        title=_t("Remover usuário", "Remove user"),
        description=_t(
            "Exclui a conta do servidor (DROP USER), com todas as permissões dela. Não dá para "
            "desfazer: para só impedir a entrada, use Inativar.",
            "Drops the account from the server (DROP USER), with all its privileges. It cannot be "
            "undone: to only block logins, use Disable.",
        ),
        effect=_t(
            "A conta deixa de existir e sai dos grupos. Tabelas e dados ficam. Sessões já abertas "
            "seguem até desconectar.",
            "The account no longer exists and leaves its groups. Tables and data stay. Sessions "
            "already open continue until they disconnect.",
        ),
        sql=f"DROP USER {_ACCOUNT}",
        params=(_ACCOUNTS,),
        docs=(("https://dev.mysql.com/doc/refman/8.4/en/drop-user.html", "MySQL 8.4: DROP USER"),),
        applies=_t(
            "Vale na hora e não dá para desfazer.", "Applies right away and cannot be undone."
        ),
        repeat_param="accounts",
        keep_going=True,
        account_guard="drop",
    )
)


def refuse_own_account(session: Session, engine: str, accounts: list[tuple[str, str]]) -> None:
    """Remover e inativar em lote nunca pegam a conta da própria conexão nem as do sistema."""
    own = own_accounts(session, engine)
    for name, host in accounts:
        label = f"{name}@{host}" if host else name
        if (name, host) in own:
            raise InterventionError(
                "own_account",
                f"{label} é a conta desta conexão: o app não remove nem inativa em lote a própria "
                "conta.",
                {"account": label},
            )
        if is_system_account(engine, name):
            raise InterventionError(
                "system_account",
                f"{label} é uma conta do sistema do servidor e não pode ser alterada por aqui.",
                {"account": label},
            )


class AccountImpact(TypedDict):
    name: str
    host: str
    #: sessões abertas agora (no MySQL, contadas pelo nome do usuário); None = não deu para ler
    sessions: int | None
    #: PostgreSQL: objetos que o papel possui e permissões que tem, em todos os bancos
    owned_objects: int | None
    privileges: int | None
    #: MySQL: views, rotinas, triggers e eventos criados em nome da conta (DEFINER)
    definers: int | None


_PG_DEPENDS = """
SELECT count(*) FILTER (WHERE d.deptype = 'o'), count(*) FILTER (WHERE d.deptype = 'a')
FROM pg_catalog.pg_shdepend d JOIN pg_catalog.pg_roles r ON r.oid = d.refobjid
WHERE d.refclassid = 'pg_catalog.pg_authid'::regclass AND r.rolname = %s
"""
_MY_DEFINERS = """
SELECT count(*) FROM (
  SELECT DEFINER FROM information_schema.VIEWS
  UNION ALL SELECT DEFINER FROM information_schema.ROUTINES
  UNION ALL SELECT DEFINER FROM information_schema.TRIGGERS
  UNION ALL SELECT DEFINER FROM information_schema.EVENTS
) d WHERE d.DEFINER = %s
"""


def _row(session: Session, sql: str, value: str) -> tuple[Any, ...] | None:
    try:
        rows = session.fetch_all(sql, (value,))
    except DbAccessError:
        return None
    return rows[0] if rows else None


def read_account_impact(
    session: Session, item: Intervention, accounts: list[tuple[str, str]], own_pids: set[int]
) -> list[AccountImpact]:
    """O que existe em volta de cada conta, para a confirmação avisar antes."""
    found: list[AccountImpact] = []
    for name, host in accounts:
        impact: AccountImpact = {
            "name": name,
            "host": host,
            "sessions": None,
            "owned_objects": None,
            "privileges": None,
            "definers": None,
        }
        sessions = read_user_sessions(session, item.engine, name, own_pids)
        impact["sessions"] = None if sessions is None else len(sessions)
        if item.account_guard == "drop":
            if item.engine == "postgresql":
                row = _row(session, _PG_DEPENDS, name)
                if row:
                    impact["owned_objects"], impact["privileges"] = int(row[0]), int(row[1])
            else:
                row = _row(session, _MY_DEFINERS, f"{name}@{host}")
                impact["definers"] = int(row[0]) if row else None
        found.append(impact)
    return found
