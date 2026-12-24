"""Ações em vários usuários e remover usuário: comandos, ordem, validação e trava."""

from __future__ import annotations

from typing import Any

import pytest

from dbcheckup.interventions import (
    InterventionError,
    get_intervention,
    render_statements,
    rest_of_value,
)
from dbcheckup.interventions.access_many import refuse_own_account
from dbcheckup.interventions.catalog import Intervention, Param

MY = [["ana", "%"], ["bia", "10.0.0.1"]]
PG = [["ana", ""], ["bia", ""]]
TEXTS = {"pt": "x", "en": "x"}


class OwnSession:
    """Só responde quem é a conta da conexão."""

    def __init__(self, row: tuple[Any, ...]) -> None:
        self.row = row

    def fetch_all(self, sql: str, params: tuple[Any, ...] = ()) -> list[tuple[Any, ...]]:
        return [self.row]


def test_one_command_per_account() -> None:
    """um comando por conta, com as aspas do banco."""
    drop = get_intervention("mysql.access.user.drop")
    assert render_statements(drop, {"accounts": MY}) == [
        "DROP USER 'ana'@'%'",
        "DROP USER 'bia'@'10.0.0.1'",
    ]
    assert render_statements(drop, {"accounts": [["o'x", "%"]]}) == ["DROP USER 'o''x'@'%'"]
    drop = get_intervention("postgresql.access.user.drop")
    assert render_statements(drop, {"accounts": PG}) == ['DROP ROLE "ana"', 'DROP ROLE "bia"']
    expiry = get_intervention("mysql.access.user.password_expiry_set_many")
    assert render_statements(expiry, {"accounts": MY[:1], "days": 90}) == [
        "ALTER USER 'ana'@'%' PASSWORD EXPIRE INTERVAL 90 DAY"
    ]


@pytest.mark.parametrize("engine", ["postgresql", "mysql"])
@pytest.mark.parametrize(
    ("many", "single"),
    [
        ("user.disable_many", "user.disable"),
        ("user.enable_many", "user.enable"),
        ("user.password_expiry_clear_many", "user.password_expiry_clear"),
        ("user.add_to_group_many", "group.add_member"),
        ("user.remove_from_group_many", "group.remove_member"),
    ],
)
def test_batch_runs_the_same_commands_as_one_by_one(engine: str, many: str, single: str) -> None:
    """o lote roda exatamente os comandos da ação de um usuário só."""
    accounts = MY if engine == "mysql" else PG
    base = get_intervention(f"{engine}.access.{single}")
    batch = get_intervention(f"{engine}.access.{many}")
    group = {"group": "leitura"} if "group" in {p.name for p in base.params} else {}
    expected: list[str] = []
    for name, host in accounts:
        given = {"role": name, "user": name, "host": host, **group}
        params = {p.name: given[p.name] for p in base.params}
        expected += render_statements(base, params)
    assert render_statements(batch, {"accounts": accounts, **group}) == expected


def test_a_failure_skips_only_the_rest_of_that_account() -> None:
    """dois comandos por conta: se o 1º falha, o 2º dela não roda."""
    item = get_intervention("mysql.access.user.add_to_group_default_many")
    assert render_statements(item, {"accounts": MY, "group": "g"}) == [
        "GRANT 'g' TO 'ana'@'%'",
        "SET DEFAULT ROLE ALL TO 'ana'@'%'",
        "GRANT 'g' TO 'bia'@'10.0.0.1'",
        "SET DEFAULT ROLE ALL TO 'bia'@'10.0.0.1'",
    ]
    assert [rest_of_value(item, n) for n in (1, 2, 3, 4)] == [1, 0, 1, 0]
    assert rest_of_value(get_intervention("mysql.access.user.drop"), 1) == 0
    assert rest_of_value(get_intervention("postgresql.access.grant_tables"), 1) == 0


@pytest.mark.parametrize(
    "accounts", [None, [], "ana", ["ana"], [["ana"]], [["", "%"]], [["ana", ""]], [["a\x00", "%"]]]
)
def test_invalid_accounts_are_refused(accounts: Any) -> None:
    """sem conta válida nada é montado; no MySQL o host é obrigatório."""
    with pytest.raises(InterventionError) as err:
        render_statements(get_intervention("mysql.access.user.drop"), {"accounts": accounts})
    assert err.value.code == "invalid_params"


def test_guard_refuses_own_and_system_accounts() -> None:
    """a conta da conexão não se remove, nem no meio de outras."""
    me: Any = OwnSession(("dba@%",))
    refuse_own_account(me, "mysql", [("ana", "%"), ("dba", "10.0.0.1")])
    with pytest.raises(InterventionError) as err:
        refuse_own_account(me, "mysql", [("ana", "%"), ("dba", "%")])
    assert err.value.code == "own_account"
    with pytest.raises(InterventionError) as err:
        refuse_own_account(me, "mysql", [("mysql.sys", "localhost")])
    assert err.value.code == "system_account"
    pg: Any = OwnSession(("dba", "admin"))
    for name in ("dba", "admin"):
        with pytest.raises(InterventionError):
            refuse_own_account(pg, "postgresql", [(name, "")])


def test_removing_or_disabling_in_batch_declares_the_guard() -> None:
    """toda intervenção em lote que tira o acesso de contas tem a trava."""
    for engine in ("postgresql", "mysql"):
        assert get_intervention(f"{engine}.access.user.drop").account_guard == "drop"
        assert get_intervention(f"{engine}.access.user.disable_many").account_guard == "disable"
    with pytest.raises(ValueError, match="account_guard"):
        Intervention(
            id="x", engine="mysql", title=TEXTS, description=TEXTS, effect=TEXTS,
            sql="DROP USER {user:text}", params=(Param("user", "text"),), account_guard="drop",
        )  # fmt: skip
