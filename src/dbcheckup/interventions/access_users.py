"""Intervenções de usuário do módulo Acessos.

Uma intervenção por ação e por banco, todas com o comando exato e a documentação oficial:

- criar usuário (`create`; e `create_in_group`, que já coloca a conta num grupo, em comandos
  seguintes da mesma intervenção);
- inativar (`disable`) e reativar (`enable`);
- redefinir a senha (`reset_password`);
- definir (`password_expiry_set`) ou tirar (`password_expiry_clear`) a validade da senha; no MySQL
  também `password_expire_now` (PASSWORD EXPIRE: a conta tem de trocar a senha no próximo login).

Senhas usam o parâmetro `secret`: a prévia, o histórico e os erros mostram `'***'`.

PostgreSQL: inativar é `ALTER ROLE ... NOLOGIN` e, para o papel não parecer um grupo, o
`COMMENT ON ROLE` recebe a marca `INACTIVE_MARK`. Como o catálogo é estático e `COMMENT ON ROLE`
só aceita texto literal, o comentário é gravado por um bloco `DO` de uma linha que lê o
comentário atual (`shobj_description`) e o **preserva**: inativar acrescenta a marca na frente
(se já não estiver), reativar tira só a marca (e, se sobrar nada, remove o comentário). O nome do
papel entra no bloco já com as aspas de identificador, dentro de uma string com delimitador
próprio (`$nm$`); um nome de papel que contenha esse delimitador não é aceito pelo banco como
papel existente e o comando falha sem efeito.

MySQL: inativar é `ALTER USER ... ACCOUNT LOCK` (reativar, `UNLOCK`); validade é
`PASSWORD EXPIRE INTERVAL N DAY` / `PASSWORD EXPIRE NEVER`. A conta é `usuário` + `host`.

Inativar não derruba as sessões abertas: `warns_sessions` faz a prévia listar as sessões da conta
(`read_user_sessions`) e a tela oferece encerrá-las com as intervenções de sessão já existentes.
"""

from __future__ import annotations

from typing import Any, TypedDict

from dbcheckup.access.roles import INACTIVE_MARK
from dbcheckup.dbaccess import DbAccessError, Session
from dbcheckup.interventions.catalog import Intervention, Param, register

_PG_DOCS = (
    ("https://www.postgresql.org/docs/17/sql-createrole.html", "PostgreSQL 17: CREATE ROLE"),
    ("https://www.postgresql.org/docs/17/sql-alterrole.html", "PostgreSQL 17: ALTER ROLE"),
    ("https://www.postgresql.org/docs/17/sql-comment.html", "PostgreSQL 17: COMMENT"),
    ("https://www.postgresql.org/docs/17/sql-grant.html", "PostgreSQL 17: GRANT"),
)
_MYSQL_DOCS = (
    ("https://dev.mysql.com/doc/refman/8.4/en/create-user.html", "MySQL 8.4: CREATE USER"),
    ("https://dev.mysql.com/doc/refman/8.4/en/alter-user.html", "MySQL 8.4: ALTER USER"),
    (
        "https://dev.mysql.com/doc/refman/8.4/en/password-management.html",
        "MySQL 8.4: Password Management",
    ),
    ("https://dev.mysql.com/doc/refman/8.4/en/roles.html", "MySQL 8.4: Using Roles"),
)
_PG_APPLIES = {
    "pt": "Vale já para as próximas conexões e sobrevive ao reinício. Quem já está conectado "
    "continua conectado.",
    "en": "Applies right away to new connections and survives a restart. Sessions already "
    "connected stay connected.",
}
_MYSQL_APPLIES = {
    "pt": "Vale já para as próximas conexões da conta e sobrevive ao reinício. Quem já está "
    "conectado continua conectado.",
    "en": "Applies right away to the account's new connections and survives a restart. Sessions "
    "already connected stay connected.",
}
_PG_ROLE = (Param("role", "ident"),)
_MY_ACCOUNT = (Param("user", "text"), Param("host", "text"))
_PASSWORD = Param("password", "secret")

# Marca no comentário do papel (PostgreSQL), preservando o texto que já houver. Uma linha só e sem
# ";" + quebra de linha, para não ser separado em dois comandos.
_ROLE = "$nm${role:ident}$nm$::regrole"
_COMMENT = f"COALESCE(pg_catalog.shobj_description({_ROLE}, 'pg_authid'), '')"
_MARK = "'" + INACTIVE_MARK + "'"
_PG_MARK_SQL = (
    "DO $dbcheckup$ DECLARE c text := " + _COMMENT + "; BEGIN "
    f"IF position({_MARK} in c) = 0 THEN "
    f"EXECUTE format('COMMENT ON ROLE %s IS %L', {_ROLE}, btrim({_MARK} || ' ' || c)); "
    "END IF; END $dbcheckup$"
)
_PG_UNMARK_SQL = (
    "DO $dbcheckup$ DECLARE c text := " + _COMMENT + "; BEGIN "
    f"IF position({_MARK} in c) > 0 THEN "
    "EXECUTE format('COMMENT ON ROLE %s IS %s', "
    f"{_ROLE}, COALESCE(quote_literal(NULLIF(btrim(replace(c, {_MARK}, '')), '')), 'NULL')); "
    "END IF; END $dbcheckup$"
)


def _t(pt: str, en: str) -> dict[str, str]:
    return {"pt": pt, "en": en}


def _pg() -> None:
    docs = _PG_DOCS
    register(
        Intervention(
            id="postgresql.access.user.create",
            engine="postgresql",
            title=_t("Criar usuário", "Create user"),
            description=_t(
                "Cria um usuário (papel com login) com a senha informada.",
                "Creates a user (a role with login) with the given password.",
            ),
            effect=_t(
                "O usuário passa a existir e pode entrar, sem permissões além das do PUBLIC. A "
                "senha vai ao servidor já como hash SCRAM-SHA-256 quando o driver permite.",
                "The user starts to exist and can log in, with no permissions beyond PUBLIC's. "
                "The password goes to the server already as a SCRAM-SHA-256 hash when the "
                "driver allows.",
            ),
            sql="CREATE ROLE {role:ident} LOGIN PASSWORD {password:secret}",
            params=(*_PG_ROLE, _PASSWORD),
            docs=docs[:1],
            applies=_PG_APPLIES,
        )
    )
    register(
        Intervention(
            id="postgresql.access.user.create_in_group",
            engine="postgresql",
            title=_t("Criar usuário já num grupo", "Create user already in a group"),
            description=_t(
                "Cria o usuário com a senha informada e, em seguida, o coloca no grupo escolhido.",
                "Creates the user with the given password and then adds it to the chosen group.",
            ),
            effect=_t(
                "O usuário passa a existir, pode entrar e herda as permissões do grupo. Para mais "
                "de um grupo, rode depois 'Colocar usuário no grupo'.",
                "The user starts to exist, can log in and inherits the group's permissions. For "
                "more than one group, run 'Add user to group' afterwards.",
            ),
            sql=(
                "CREATE ROLE {role:ident} LOGIN PASSWORD {password:secret};\n"
                "GRANT {group:ident} TO {role:ident}"
            ),
            params=(*_PG_ROLE, _PASSWORD, Param("group", "ident")),
            docs=(docs[0], docs[3]),
            applies=_PG_APPLIES,
        )
    )
    register(
        Intervention(
            id="postgresql.access.user.disable",
            engine="postgresql",
            title=_t("Inativar usuário", "Disable user"),
            description=_t(
                "Tira o login do usuário (NOLOGIN) e marca o papel como inativo no comentário, "
                "para o app não confundi-lo com um grupo. O comentário que já existia é mantido.",
                "Removes the user's login (NOLOGIN) and marks the role as inactive in its comment, "
                "so the app does not mistake it for a group. An existing comment is kept.",
            ),
            effect=_t(
                "O usuário não consegue mais abrir conexões novas. As sessões abertas NÃO são "
                "derrubadas: o app lista e oferece encerrá-las. Permissões e grupos ficam.",
                "The user can no longer open new connections. Open sessions are NOT dropped: the "
                "app lists them and offers to end them. Permissions and groups stay.",
            ),
            sql="ALTER ROLE {role:ident} NOLOGIN;\n" + _PG_MARK_SQL,
            params=_PG_ROLE,
            docs=docs[1:3],
            applies=_PG_APPLIES,
            user_state="login",
            warns_sessions=True,
        )
    )
    register(
        Intervention(
            id="postgresql.access.user.enable",
            engine="postgresql",
            title=_t("Reativar usuário", "Enable user"),
            description=_t(
                "Devolve o login ao usuário (LOGIN) e tira do comentário do papel só a marca de "
                "inativo; o resto do comentário é mantido.",
                "Gives the login back to the user (LOGIN) and removes only the inactive mark from "
                "the role's comment; the rest of the comment is kept.",
            ),
            effect=_t(
                "O usuário volta a poder abrir conexões, com as permissões que já tinha.",
                "The user can open connections again, with the permissions it already had.",
            ),
            sql="ALTER ROLE {role:ident} LOGIN;\n" + _PG_UNMARK_SQL,
            params=_PG_ROLE,
            docs=docs[1:3],
            applies=_PG_APPLIES,
            user_state="login",
        )
    )
    register(
        Intervention(
            id="postgresql.access.user.reset_password",
            engine="postgresql",
            title=_t("Redefinir a senha", "Reset password"),
            description=_t(
                "Troca a senha do usuário pela informada.",
                "Replaces the user's password with the given one.",
            ),
            effect=_t(
                "A senha antiga deixa de valer nas próximas conexões. As sessões abertas "
                "continuam. A validade da senha não muda.",
                "The old password stops working for new connections. Open sessions continue. "
                "The password expiry does not change.",
            ),
            sql="ALTER ROLE {role:ident} PASSWORD {password:secret}",
            params=(*_PG_ROLE, _PASSWORD),
            docs=docs[1:2],
            applies=_PG_APPLIES,
        )
    )
    register(
        Intervention(
            id="postgresql.access.user.password_expiry_set",
            engine="postgresql",
            title=_t("Definir a validade da senha", "Set password expiry"),
            description=_t(
                "Define até quando a senha vale (VALID UNTIL), em data ISO, por exemplo "
                "2026-12-31 ou 2026-12-31 23:59:59+00.",
                "Sets until when the password is valid (VALID UNTIL), as an ISO date, for "
                "example 2026-12-31 or 2026-12-31 23:59:59+00.",
            ),
            effect=_t(
                "Depois dessa data o servidor recusa a senha (o usuário não entra até trocá-la). "
                "Uma data no passado vence a senha agora. Não afeta quem já está conectado.",
                "After that date the server refuses the password (the user cannot log in until "
                "it changes). A past date expires the password now. It does not affect sessions "
                "already connected.",
            ),
            sql="ALTER ROLE {role:ident} VALID UNTIL {valid_until:text}",
            params=(*_PG_ROLE, Param("valid_until", "text")),
            docs=docs[1:2],
            applies=_PG_APPLIES,
            user_state="password_expiry",
        )
    )
    register(
        Intervention(
            id="postgresql.access.user.password_expiry_clear",
            engine="postgresql",
            title=_t("Tirar a validade da senha", "Clear password expiry"),
            description=_t(
                "Tira a validade da senha (VALID UNTIL 'infinity'): ela passa a não vencer.",
                "Clears the password expiry (VALID UNTIL 'infinity'): it no longer expires.",
            ),
            effect=_t(
                "A senha deixa de vencer; se já tinha vencido, volta a valer.",
                "The password no longer expires; if it had already expired, it is valid again.",
            ),
            sql="ALTER ROLE {role:ident} VALID UNTIL 'infinity'",
            params=_PG_ROLE,
            docs=docs[1:2],
            applies=_PG_APPLIES,
            user_state="password_expiry",
        )
    )


def _mysql() -> None:
    docs = _MYSQL_DOCS
    register(
        Intervention(
            id="mysql.access.user.create",
            engine="mysql",
            title=_t("Criar usuário", "Create user"),
            description=_t(
                "Cria a conta 'usuário'@'host' com a senha informada. Use % no host para aceitar "
                "qualquer origem.",
                "Creates the 'user'@'host' account with the given password. Use % as the host to "
                "accept any origin.",
            ),
            effect=_t(
                "A conta passa a existir e pode entrar, sem permissões (só USAGE).",
                "The account starts to exist and can log in, with no privileges (USAGE only).",
            ),
            sql="CREATE USER {user:text}@{host:text} IDENTIFIED BY {password:secret}",
            params=(*_MY_ACCOUNT, _PASSWORD),
            docs=docs[:1],
            applies=_MYSQL_APPLIES,
        )
    )
    register(
        Intervention(
            id="mysql.access.user.create_in_group",
            engine="mysql",
            title=_t("Criar usuário já num grupo", "Create user already in a group"),
            description=_t(
                "Cria a conta com a senha informada, dá a ela a role do grupo e a define como "
                "role padrão (SET DEFAULT ROLE ALL), para valer em toda conexão.",
                "Creates the account with the given password, grants it the group's role and sets "
                "it as the default role (SET DEFAULT ROLE ALL), so it applies on every connection.",
            ),
            effect=_t(
                "A conta passa a existir e recebe as permissões do grupo nas próximas conexões. "
                "Indisponível no MySQL 5.7, que não tem roles.",
                "The account starts to exist and gets the group's privileges on its next "
                "connections. Unavailable on MySQL 5.7, which has no roles.",
            ),
            sql=(
                "CREATE USER {user:text}@{host:text} IDENTIFIED BY {password:secret};\n"
                "GRANT {group:text} TO {user:text}@{host:text};\n"
                "SET DEFAULT ROLE ALL TO {user:text}@{host:text}"
            ),
            params=(*_MY_ACCOUNT, _PASSWORD, Param("group", "text")),
            docs=(docs[0], docs[3]),
            applies=_MYSQL_APPLIES,
            needs_groups=True,
        )
    )
    register(
        Intervention(
            id="mysql.access.user.disable",
            engine="mysql",
            title=_t("Inativar usuário", "Disable user"),
            description=_t(
                "Bloqueia a conta (ACCOUNT LOCK): ela não consegue mais abrir conexões.",
                "Locks the account (ACCOUNT LOCK): it can no longer open connections.",
            ),
            effect=_t(
                "A conta não entra mais. As sessões abertas NÃO são derrubadas: o app lista e "
                "oferece encerrá-las. Permissões e senha ficam como estão.",
                "The account can no longer log in. Open sessions are NOT dropped: the app lists "
                "them and offers to end them. Privileges and password stay as they are.",
            ),
            sql="ALTER USER {user:text}@{host:text} ACCOUNT LOCK",
            params=_MY_ACCOUNT,
            docs=docs[1:2],
            applies=_MYSQL_APPLIES,
            user_state="login",
            warns_sessions=True,
        )
    )
    register(
        Intervention(
            id="mysql.access.user.enable",
            engine="mysql",
            title=_t("Reativar usuário", "Enable user"),
            description=_t(
                "Desbloqueia a conta (ACCOUNT UNLOCK).",
                "Unlocks the account (ACCOUNT UNLOCK).",
            ),
            effect=_t(
                "A conta volta a poder abrir conexões, com as permissões que já tinha.",
                "The account can open connections again, with the privileges it already had.",
            ),
            sql="ALTER USER {user:text}@{host:text} ACCOUNT UNLOCK",
            params=_MY_ACCOUNT,
            docs=docs[1:2],
            applies=_MYSQL_APPLIES,
            user_state="login",
        )
    )
    register(
        Intervention(
            id="mysql.access.user.reset_password",
            engine="mysql",
            title=_t("Redefinir a senha", "Reset password"),
            description=_t(
                "Troca a senha da conta pela informada (ALTER USER ... IDENTIFIED BY).",
                "Replaces the account's password with the given one (ALTER USER ... IDENTIFIED "
                "BY).",
            ),
            effect=_t(
                "A senha antiga deixa de valer nas próximas conexões. As sessões abertas "
                "continuam.",
                "The old password stops working for new connections. Open sessions continue.",
            ),
            sql="ALTER USER {user:text}@{host:text} IDENTIFIED BY {password:secret}",
            params=(*_MY_ACCOUNT, _PASSWORD),
            docs=docs[1:3],
            applies=_MYSQL_APPLIES,
        )
    )
    register(
        Intervention(
            id="mysql.access.user.password_expiry_set",
            engine="mysql",
            title=_t("Definir a validade da senha", "Set password expiry"),
            description=_t(
                "A senha da conta passa a vencer a cada N dias (PASSWORD EXPIRE INTERVAL N DAY).",
                "The account's password starts to expire every N days (PASSWORD EXPIRE INTERVAL "
                "N DAY).",
            ),
            effect=_t(
                "Passados N dias da última troca, o MySQL exige nova senha no próximo login.",
                "After N days since the last change, MySQL requires a new password at the next "
                "login.",
            ),
            sql="ALTER USER {user:text}@{host:text} PASSWORD EXPIRE INTERVAL {days:int} DAY",
            params=(*_MY_ACCOUNT, Param("days", "int", 1, 65535)),
            docs=docs[1:3],
            applies=_MYSQL_APPLIES,
            user_state="password_expiry",
        )
    )
    register(
        Intervention(
            id="mysql.access.user.password_expiry_clear",
            engine="mysql",
            title=_t("Tirar a validade da senha", "Clear password expiry"),
            description=_t(
                "A senha da conta deixa de vencer (PASSWORD EXPIRE NEVER).",
                "The account's password no longer expires (PASSWORD EXPIRE NEVER).",
            ),
            effect=_t(
                "A senha não vence mais, mesmo que o servidor tenha um prazo padrão.",
                "The password no longer expires, even if the server has a default lifetime.",
            ),
            sql="ALTER USER {user:text}@{host:text} PASSWORD EXPIRE NEVER",
            params=_MY_ACCOUNT,
            docs=docs[1:3],
            applies=_MYSQL_APPLIES,
            user_state="password_expiry",
        )
    )
    register(
        Intervention(
            id="mysql.access.user.password_expire_now",
            engine="mysql",
            title=_t("Vencer a senha agora", "Expire the password now"),
            description=_t(
                "Marca a senha como vencida agora (PASSWORD EXPIRE): a conta precisa trocá-la.",
                "Marks the password as expired now (PASSWORD EXPIRE): the account has to change "
                "it.",
            ),
            effect=_t(
                "No próximo login o MySQL só deixa a conta definir uma senha nova. As sessões "
                "abertas continuam.",
                "At the next login MySQL only lets the account set a new password. Open "
                "sessions continue.",
            ),
            sql="ALTER USER {user:text}@{host:text} PASSWORD EXPIRE",
            params=_MY_ACCOUNT,
            docs=docs[1:3],
            applies=_MYSQL_APPLIES,
            user_state="password_expiry",
        )
    )


_pg()
_mysql()


class OpenSession(TypedDict):
    #: pid (PostgreSQL) ou id da conexão (MySQL): o que as intervenções de sessão recebem
    pid: int
    detail: str


_PG_SESSIONS = (
    "SELECT pid, COALESCE(application_name, '') || ' ' || COALESCE(state, '') "
    "FROM pg_catalog.pg_stat_activity WHERE usename = %s AND pid <> pg_backend_pid()"
)
_MYSQL_SESSIONS = (
    "SELECT ID, CONCAT(COALESCE(HOST, ''), ' ', COALESCE(DB, ''), ' ', COALESCE(COMMAND, '')) "
    "FROM information_schema.PROCESSLIST WHERE USER = %s AND ID <> CONNECTION_ID()"
)


def read_user_sessions(
    session: Session, engine: str, user: str, own_pids: set[int] | None = None
) -> list[OpenSession] | None:
    """Sessões abertas da conta, sem as do próprio app; None se não deu para ler.

    No MySQL o `HOST` da lista de processos é a origem da conexão, não o host da conta: a
    comparação é só pelo nome do usuário (a lista pode incluir contas homônimas de outro host).
    """
    query = _PG_SESSIONS if engine == "postgresql" else _MYSQL_SESSIONS
    try:
        rows: list[tuple[Any, ...]] = session.fetch_all(query, (user,))
    except DbAccessError:
        return None
    skip = own_pids or set()
    return [
        {"pid": int(r[0]), "detail": " ".join(str(r[1] or "").split())}
        for r in rows
        if int(r[0]) not in skip
    ]
