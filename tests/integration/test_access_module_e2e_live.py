"""Módulo Acessos de ponta a ponta nos dois bancos, só pela ponte e com o cenário `acessos`.

Roteiro: criar grupo, criar usuário com senha, colocar no grupo, conceder (com permissões padrão
no PostgreSQL), criar tabela nova e provar o acesso, reconciliar, inativar e reativar, validade da
senha, redefinir a senha, tirar do grupo e excluir o grupo. No fim, nenhuma das senhas usadas pode
estar no histórico (`intervention_log`), nos arquivos do SQLite, no retorno da ponte nem nos logs.
Objetos `acc_` (os do cenário, em `testenv/acessos.py`).
"""

from __future__ import annotations

import argparse
import logging
from collections.abc import Callable, Iterator
from dataclasses import replace
from pathlib import Path
from typing import Any

import pytest

from dbcheckup.bridge.api import BridgeApi
from dbcheckup.dbaccess import ConnectionParams, DbAccessError, Session, open_session
from testenv import acessos
from testenv.carga import Conn, cenario_acessos
from testenv.settings import SampleDatabase

GROUP = "acc_time"
USER = "acc_joana"
HOST = "%"
# senhas com aspas, barra invertida e % para provar que chegam intactas e nunca vazam
PW_CREATE = "Cri'ar\\Zq1%"
PW_RESET = "Red'efi\\Zq2%"
SECRETS = (PW_CREATE, PW_RESET)
MYSQL_ROOT = "root"
MYSQL_ROOT_PASSWORD = "dbcheckup"


def _admin_db(db: SampleDatabase) -> SampleDatabase:
    if db.engine == "mysql":
        return replace(db, user=MYSQL_ROOT, password=MYSQL_ROOT_PASSWORD)
    return db


def _params(db: SampleDatabase, user: str, password: str) -> ConnectionParams:
    return ConnectionParams(
        engine=db.engine,  # type: ignore[arg-type]
        host=db.host,
        port=db.port,
        username=user,
        password=password,
        database="" if db.engine == "mysql" else db.database,
        read_only=False,
        inherit_timeouts=True,
    )


def _login(db: SampleDatabase, user: str, password: str) -> Session | None:
    try:
        return open_session(_params(db, user, password))
    except DbAccessError:
        return None


def _can_login(db: SampleDatabase, user: str, password: str) -> bool:
    session = _login(db, user, password)
    if session is None:
        return False
    session.close()
    return True


def _can_read(db: SampleDatabase, user: str, password: str, table: str) -> bool:
    """`table` é `schema.tabela` (PostgreSQL) ou `banco.tabela` (MySQL)."""
    session = _login(db, user, password)
    if session is None:
        return False
    schema, name = table.split(".")
    quote = '"' if db.engine == "postgresql" else "`"
    try:
        session.fetch_all(f"SELECT * FROM {quote}{schema}{quote}.{quote}{name}{quote}")
        return True
    except DbAccessError:
        return False
    finally:
        session.close()


def _admin_exec(db: SampleDatabase, sql: str, user: str | None = None) -> None:
    admin = _admin_db(db)
    session = open_session(
        _params(admin, user or admin.user, acessos.PASSWORD if user else admin.password)
    )
    try:
        session.fetch_all(sql)
    finally:
        session.close()


@pytest.fixture
def env(any_db: SampleDatabase) -> Iterator[SampleDatabase]:
    conn = Conn(any_db, admin=True)
    try:
        acessos.limpar_postgresql(conn) if any_db.engine == "postgresql" else acessos.limpar_mysql(
            conn
        )
        cenario_acessos(any_db, argparse.Namespace(limpar=False))
        yield any_db
    finally:
        try:
            if any_db.engine == "postgresql":
                acessos.limpar_postgresql(conn)
            else:
                acessos.limpar_mysql(conn)
        finally:
            conn.close()


class Bridge:
    """A ponte do app, ligada ao banco do teste com o modo seguro desligado."""

    def __init__(self, db: SampleDatabase) -> None:
        self.db = db
        self.pg = db.engine == "postgresql"
        self.api = BridgeApi()
        admin = _admin_db(db)
        form = {
            "name": "modulo-acessos",
            "engine": db.engine,
            "host": db.host,
            "port": db.port,
            "username": admin.user,
            "database": db.database,
        }
        self.cid = int(
            self.api.call("connections.create", {"connection": form, "password": admin.password})[
                "result"
            ]["id"]
        )
        self.api.call(
            "connections.set_safe_mode", {"id": self.cid, "enabled": False, "confirmed": True}
        )
        assert self.api.call("connections.open", {"id": self.cid})["ok"] is True
        self.transcript: list[str] = []
        self.runs = 0

    def call(self, command: str, params: dict[str, Any]) -> dict[str, Any]:
        res = self.api.call(command, {"id": self.cid, **params})
        self.transcript.append(str(res))
        return res

    def result(self, command: str, params: dict[str, Any]) -> Any:
        res = self.call(command, params)
        assert res["ok"] is True, res
        return res["result"]

    def run(self, intervention: str, params: dict[str, Any]) -> dict[str, Any]:
        """Prévia (o comando exato, com a senha mascarada) e depois a execução confirmada."""
        engine = "postgresql" if self.pg else "mysql"
        name = f"{engine}.access.{intervention}"
        preview = self.result("interventions.preview", {"intervention": name, "params": params})
        assert preview["blocked"] is False, preview
        res = self.call(
            "interventions.run", {"intervention": name, "params": params, "confirmed": True}
        )
        assert res["ok"] is True, res
        self.runs += 1
        return res["result"]  # type: ignore[no-any-return]

    def who(self, name: str) -> dict[str, Any]:
        return {"role": name} if self.pg else {"user": name, "host": HOST}

    def roles(self) -> dict[str, dict[str, Any]]:
        data = self.result("access.roles", {})
        return {f"{r['kind']}:{r['name']}": r for r in (*data["users"], *data["groups"])}

    def user(self, name: str) -> dict[str, Any]:
        return self.roles()[f"user:{name}"]

    def readable(self, name: str, schema: str) -> set[str]:
        """Tabelas do schema/banco em que a conta tem SELECT efetivo, segundo `access.grants`."""
        params: dict[str, Any] = {"name": name, "host": "" if self.pg else HOST}
        params["schema" if self.pg else "database"] = schema
        data = self.result("access.grants", params)
        found: set[str] = set()
        for o in data["objects"]:
            if any(p["privilege"] == "SELECT" and p["effective"] for p in o["privileges"]):
                # permissão no banco inteiro (MySQL) vale para qualquer tabela, inclusive as novas
                found.add(o["name"] if o["kind"] == "table" else "*")
        return found


def _assert_readable(found: set[str], wanted: set[str]) -> None:
    assert "*" in found or wanted <= found, (found, wanted)


def _members(role: dict[str, Any]) -> set[str]:
    return {m.removesuffix(f"@{HOST}") for m in role["members"]}


def test_access_module_end_to_end(  # noqa: PLR0915
    env: SampleDatabase,
    isolated_config: Path,
    caplog: pytest.LogCaptureFixture,
) -> None:
    """O roteiro completo, com a senha fora do histórico."""
    caplog.set_level(logging.DEBUG)
    db = env
    pg = db.engine == "postgresql"
    bridge = Bridge(db)
    schema_sales, schema_stock = "acc_vendas", "acc_estoque"

    # --- o cenário aparece em access.roles (grupos aninhados e usuários) ---------------------
    roles = bridge.roles()
    assert {"group:acc_leitura", "group:acc_equipe", "user:acc_ana", "user:acc_bia"} <= set(roles)
    assert _members(roles["group:acc_leitura"]) == {"acc_equipe"}
    assert _members(roles["group:acc_equipe"]) == {"acc_ana"}
    # estado inconsistente de propósito: a usuária lê `pedidos`, mas não `itens`
    assert bridge.readable("acc_ana", schema_sales) == {"pedidos"}
    assert _can_read(db, "acc_ana", acessos.PASSWORD, f"{schema_sales}.pedidos")
    assert not _can_read(db, "acc_ana", acessos.PASSWORD, f"{schema_sales}.itens")

    # --- criar grupo, criar usuário com senha, colocar no grupo --------------------------------
    group_params = {"group": GROUP}
    bridge.run("group.create", group_params)
    assert bridge.roles()[f"group:{GROUP}"]["members"] == []

    res = bridge.run("user.create", {**bridge.who(USER), "password": PW_CREATE})
    assert res["steps"][0]["sql"].endswith("'***'")
    assert _can_login(db, USER, PW_CREATE)
    assert not _can_login(db, USER, "senha-errada")

    member = {"group": GROUP, **({"user": USER} if pg else bridge.who(USER))}
    bridge.run("group.add_member" if pg else "group.add_member_default", member)
    assert _members(bridge.roles()[f"group:{GROUP}"]) == {USER}
    assert bridge.user(USER)["groups"] == [GROUP] or bridge.user(USER)["groups"] == [
        f"{GROUP}@{HOST}"
    ]
    # ainda sem permissão nenhuma
    assert not _can_read(db, USER, PW_CREATE, f"{schema_stock}.produtos")

    # --- conceder ao grupo; no PostgreSQL com permissões padrão para objetos novos ------------
    if pg:
        bridge.run("grant_schema", {"schema": schema_stock, "privs": ["USAGE"], "grantee": GROUP})
        bridge.run(
            "grant_all_tables",
            {
                "schema": schema_stock,
                "privs": ["SELECT"],
                "seq_privs": ["SELECT"],
                "grantee": GROUP,
            },
        )
        # tabela nova SEM permissão padrão não é acessível; com ela, sim (para cada dono)
        _admin_exec(db, f'CREATE TABLE "{schema_stock}".sem_padrao (id int)')
        assert not _can_read(db, USER, PW_CREATE, f"{schema_stock}.sem_padrao")
        _admin_exec(db, f'GRANT CREATE ON SCHEMA "{schema_stock}" TO "acc_dono"')
        for owner in (db.user, "acc_dono"):
            res = bridge.run(
                "grant_default",
                {
                    "owner": owner,
                    "schema": schema_stock,
                    "privs": ["SELECT"],
                    "seq_privs": ["SELECT"],
                    "grantee": GROUP,
                },
            )
            assert res["change"]["after"] == "sequences:SELECT, tables:SELECT"
        _admin_exec(db, f'CREATE TABLE "{schema_stock}".novo_admin (id int)')
        _admin_exec(db, f'CREATE TABLE "{schema_stock}".novo_dono (id int)', user="acc_dono")
        assert _can_read(db, USER, PW_CREATE, f"{schema_stock}.novo_admin")
        assert _can_read(db, USER, PW_CREATE, f"{schema_stock}.novo_dono")
    else:
        bridge.run(
            "grant_database",
            {"database": schema_stock, "privs": ["SELECT"], "user": GROUP, "host": HOST},
        )
        _admin_exec(db, f"CREATE TABLE `{schema_stock}`.novo (id INT)")
    assert _can_read(db, USER, PW_CREATE, f"{schema_stock}.produtos")
    new_table = "novo_admin" if pg else "novo"
    assert _can_read(db, USER, PW_CREATE, f"{schema_stock}.{new_table}")
    _assert_readable(bridge.readable(USER, schema_stock), {"produtos", new_table})

    # --- reconciliar o grupo do cenário (tabela sem permissão do grupo) ------------------------
    plan = bridge.result(
        "access.reconcile_plan",
        {"group": "acc_leitura", "schema": schema_sales if pg else None, "model": "read"},
    )
    if pg:
        assert plan["applicable"] is True
        objects = {i["object"]: i for i in plan["items"] if i["kind"] == "missing_grant"}
        assert objects[f"{schema_sales}.itens"]["owner"] == db.user
        assert f"{schema_sales}.pedidos" not in objects  # esta o grupo já lê
        for action in plan["actions"]:
            bridge.call(
                "interventions.run",
                {
                    "intervention": action["intervention"],
                    "params": action["params"],
                    "confirmed": True,
                },
            )
            assert bridge.transcript[-1].startswith("{'ok': True"), bridge.transcript[-1]
            bridge.runs += 1
        again = bridge.result(
            "access.reconcile_plan",
            {"group": "acc_leitura", "schema": schema_sales, "model": "read"},
        )
        assert [i for i in again["items"] if i["kind"] == "missing_grant"] == []
    else:
        # MySQL não reconcilia: o GRANT no banco já cobre as tabelas, inclusive as novas
        assert plan["applicable"] is False
        bridge.run(
            "grant_database",
            {"database": schema_sales, "privs": ["SELECT"], "user": "acc_leitura", "host": HOST},
        )
    assert _can_read(db, "acc_ana", acessos.PASSWORD, f"{schema_sales}.itens")
    _assert_readable(bridge.readable("acc_ana", schema_sales), {"pedidos", "itens"})

    # --- inativar e reativar ---------------------------------------------------------------
    res = bridge.run("user.disable", bridge.who(USER))
    assert (res["change"]["before"], res["change"]["after"]) == ("active", "inactive")
    assert bridge.user(USER)["inactive"] is True
    assert not _can_login(db, USER, PW_CREATE)
    bridge.run("user.enable", bridge.who(USER))
    assert bridge.user(USER)["inactive"] is False
    assert _can_login(db, USER, PW_CREATE)

    # --- validade da senha -------------------------------------------------------------------
    if pg:
        bridge.run("user.password_expiry_set", {**bridge.who(USER), "valid_until": "2031-05-04"})
        assert bridge.user(USER)["password"]["state"] == "valid"
        assert _can_login(db, USER, PW_CREATE)
        bridge.run("user.password_expiry_set", {**bridge.who(USER), "valid_until": "2020-01-01"})
        assert bridge.user(USER)["password"]["state"] == "expired"
        assert not _can_login(db, USER, PW_CREATE)
        bridge.run("user.password_expiry_clear", bridge.who(USER))
        assert bridge.user(USER)["password"]["state"] == "no_expiry"
        assert _can_login(db, USER, PW_CREATE)
    else:
        bridge.run("user.password_expiry_set", {**bridge.who(USER), "days": 30})
        assert bridge.user(USER)["password"]["state"] == "valid"
        bridge.run("user.password_expiry_clear", bridge.who(USER))
        assert bridge.user(USER)["password"]["state"] == "no_expiry"
        bridge.run("user.password_expire_now", bridge.who(USER))
        assert bridge.user(USER)["password"]["state"] == "expired"

    # --- redefinir a senha (no MySQL isso também tira a senha vencida) --------------------------
    bridge.run("user.reset_password", {**bridge.who(USER), "password": PW_RESET})
    assert not _can_login(db, USER, PW_CREATE)
    assert _can_login(db, USER, PW_RESET)
    assert bridge.user(USER)["password"]["state"] != "expired"
    assert _can_read(db, USER, PW_RESET, f"{schema_stock}.produtos")

    # --- tirar do grupo (perde o acesso) e excluir o grupo ---------------------------------------
    bridge.run("group.remove_member", member)
    assert _members(bridge.roles()[f"group:{GROUP}"]) == set()
    assert bridge.user(USER)["groups"] == []
    assert not _can_read(db, USER, PW_RESET, f"{schema_stock}.produtos")
    assert _can_login(db, USER, PW_RESET)
    if pg:
        # o PostgreSQL só exclui o papel depois que nada depende dele: o app bloqueia antes
        preview = bridge.result(
            "interventions.preview",
            {"intervention": "postgresql.access.group.drop", "params": group_params},
        )
        assert preview["blocked"] is True
        assert preview["group_check"]["reason"] == "has_objects"
        for owner in (db.user, "acc_dono"):
            bridge.run(
                "revoke_default",
                {
                    "owner": owner,
                    "schema": schema_stock,
                    "privs": ["SELECT"],
                    "seq_privs": ["SELECT"],
                    "grantee": GROUP,
                },
            )
        bridge.run(
            "revoke_all_tables",
            {"schema": schema_stock, "privs": ["ALL"], "seq_privs": ["ALL"], "grantee": GROUP},
        )
        bridge.run("revoke_schema", {"schema": schema_stock, "privs": ["USAGE"], "grantee": GROUP})
    bridge.run("group.drop", group_params)
    assert f"group:{GROUP}" not in bridge.roles()
    assert f"user:{USER}" in bridge.roles()

    # --- a senha nunca aparece: histórico, SQLite, retornos da ponte e logs
    history = bridge.result("interventions.log", {"limit": 500})
    assert len(history) >= bridge.runs >= 12
    mine = [e for e in history if "user.create" in e["intervention_id"]]
    assert mine
    assert all("'***'" in e["sql"] for e in mine)
    everything = " ".join(f"{e['sql']} {e['result']}" for e in history)
    everything += " ".join(bridge.transcript) + caplog.text
    blob = b"".join(p.read_bytes() for p in isolated_config.rglob("*") if p.is_file())
    for secret in SECRETS:
        assert secret not in everything
        assert secret.encode() not in blob
        assert secret.replace("'", "''").encode() not in blob
    assert b"Zq1" not in blob
    assert b"Zq2" not in blob


def test_cenario_pode_ser_recriado_e_limpo(any_db: SampleDatabase) -> None:
    """Recriar o cenário quantas vezes quiser e `--limpar` remove tudo."""
    conn = Conn(any_db, admin=True)
    clean: Callable[[], None] = (
        (lambda: acessos.limpar_postgresql(conn))
        if any_db.engine == "postgresql"
        else (lambda: acessos.limpar_mysql(conn))
    )
    count_sql = (
        "SELECT count(*) FROM pg_roles WHERE rolname LIKE 'acc\\_%'"
        if any_db.engine == "postgresql"
        else "SELECT count(*) FROM mysql.user WHERE User LIKE 'acc\\\\_%'"
    )
    try:
        for _ in range(2):
            cenario_acessos(any_db, argparse.Namespace(limpar=False))
            assert int(conn.rows(count_sql)[0][0]) >= 5
        cenario_acessos(any_db, argparse.Namespace(limpar=True))
        assert int(conn.rows(count_sql)[0][0]) == 0
    finally:
        clean()
        conn.close()
