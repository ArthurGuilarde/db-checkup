"""Intervenções de grupo do módulo Acessos: criar, excluir e membros.

Grupo = papel sem login (PostgreSQL) ou *role* (MySQL 8.0+; no 5.7 e no MariaDB a intervenção fica
indisponível, com mensagem clara). Comandos exatos:
- PostgreSQL: `CREATE ROLE g NOLOGIN`, `DROP ROLE g`, `GRANT g TO u`, `REVOKE g FROM u`.
- MySQL: `CREATE ROLE 'g'`, `DROP ROLE 'g'`, `GRANT 'g' TO 'u'@'h'`, `REVOKE 'g' FROM 'u'@'h'` e,
  ao adicionar, a variante que também roda `SET DEFAULT ROLE ALL TO 'u'@'h'`.
Excluir mostra antes os membros e o que depende do grupo; no PostgreSQL, se o papel possui objetos
(ou tem permissões), a intervenção não roda: `DROP OWNED` e `REASSIGN OWNED` nunca são feitos
sozinhos.
"""

from __future__ import annotations

from dbcheckup.interventions.catalog import Intervention, Param, register

_PG_DOCS = (
    ("https://www.postgresql.org/docs/17/sql-createrole.html", "PostgreSQL 17: CREATE ROLE"),
    ("https://www.postgresql.org/docs/17/sql-droprole.html", "PostgreSQL 17: DROP ROLE"),
    ("https://www.postgresql.org/docs/17/sql-grant.html", "PostgreSQL 17: GRANT"),
    ("https://www.postgresql.org/docs/17/sql-revoke.html", "PostgreSQL 17: REVOKE"),
)
_MYSQL_DOCS = (
    ("https://dev.mysql.com/doc/refman/8.4/en/roles.html", "MySQL 8.4: Using Roles"),
    ("https://dev.mysql.com/doc/refman/8.4/en/create-role.html", "MySQL 8.4: CREATE ROLE"),
    ("https://dev.mysql.com/doc/refman/8.4/en/drop-role.html", "MySQL 8.4: DROP ROLE"),
    ("https://dev.mysql.com/doc/refman/8.4/en/grant.html", "MySQL 8.4: GRANT Statement"),
    ("https://dev.mysql.com/doc/refman/8.4/en/revoke.html", "MySQL 8.4: REVOKE Statement"),
    (
        "https://dev.mysql.com/doc/refman/8.4/en/set-default-role.html",
        "MySQL 8.4: SET DEFAULT ROLE",
    ),
)
_PG_APPLIES = {
    "pt": "Vale já para as próximas sessões e sobrevive ao reinício. Quem já está conectado "
    "herda a mudança de membros na hora, exceto o que depende de SET ROLE.",
    "en": "Applies right away to new sessions and survives a restart. Sessions already connected "
    "pick up membership changes immediately, except what depends on SET ROLE.",
}
_MYSQL_APPLIES = {
    "pt": "Vale para as próximas conexões da conta (quem já está conectado só vê a mudança ao "
    "reconectar ou ao rodar SET ROLE). Fica gravado em mysql.* e sobrevive ao reinício.",
    "en": "Applies to the account's next connections (sessions already connected only see the "
    "change after reconnecting or running SET ROLE). It is saved in mysql.* and survives a "
    "restart.",
}
_PG_GROUP = (Param("group", "ident"),)
_PG_MEMBER = (Param("group", "ident"), Param("user", "ident"))
_MY_GROUP = (Param("group", "text"),)
_MY_MEMBER = (Param("group", "text"), Param("user", "text"), Param("host", "text"))


def _t(pt: str, en: str) -> dict[str, str]:
    return {"pt": pt, "en": en}


def _pg() -> None:
    register(
        Intervention(
            id="postgresql.access.group.create",
            engine="postgresql",
            title=_t("Criar grupo", "Create group"),
            description=_t(
                "Cria um grupo: um papel sem login, para reunir usuários e dar permissões a todos "
                "de uma vez.",
                "Creates a group: a role without login, to gather users and grant permissions to "
                "all of them at once.",
            ),
            effect=_t(
                "O grupo passa a existir, vazio e sem permissões. Ninguém consegue entrar com ele.",
                "The group starts to exist, empty and without permissions. Nobody can log in "
                "with it.",
            ),
            sql="CREATE ROLE {group:ident} NOLOGIN",
            params=_PG_GROUP,
            docs=_PG_DOCS[:1],
            applies=_PG_APPLIES,
        )
    )
    register(
        Intervention(
            id="postgresql.access.group.drop",
            engine="postgresql",
            title=_t("Excluir grupo", "Drop group"),
            description=_t(
                "Exclui o grupo. Antes, o app mostra quantos membros ele tem e quantos objetos "
                "dependem dele.",
                "Drops the group. First, the app shows how many members it has and how many "
                "objects depend on it.",
            ),
            effect=_t(
                "Os membros saem do grupo e perdem o que só recebiam por ele. Se o papel possui "
                "objetos ou tem permissões concedidas, a exclusão não roda: o app não faz DROP "
                "OWNED nem REASSIGN OWNED sozinho.",
                "Members leave the group and lose what they only got through it. If the role owns "
                "objects or has granted privileges, the drop does not run: the app never runs "
                "DROP OWNED or REASSIGN OWNED by itself.",
            ),
            sql="DROP ROLE {group:ident}",
            params=_PG_GROUP,
            docs=_PG_DOCS[1:2],
            applies=_PG_APPLIES,
            group_impact_param="group",
        )
    )
    register(
        Intervention(
            id="postgresql.access.group.add_member",
            engine="postgresql",
            title=_t("Colocar usuário no grupo", "Add user to group"),
            description=_t(
                "Coloca o usuário no grupo: ele passa a ter as permissões do grupo.",
                "Adds the user to the group: the user gets the group's permissions.",
            ),
            effect=_t(
                "O usuário herda as permissões do grupo (quando o papel dele herda, o padrão).",
                "The user inherits the group's permissions (when their role inherits, the "
                "default).",
            ),
            sql="GRANT {group:ident} TO {user:ident}",
            params=_PG_MEMBER,
            docs=_PG_DOCS[2:3],
            applies=_PG_APPLIES,
        )
    )
    register(
        Intervention(
            id="postgresql.access.group.remove_member",
            engine="postgresql",
            title=_t("Tirar usuário do grupo", "Remove user from group"),
            description=_t(
                "Tira o usuário do grupo: ele perde as permissões que vinham do grupo.",
                "Removes the user from the group: the user loses the permissions that came from "
                "it.",
            ),
            effect=_t(
                "O usuário deixa de herdar as permissões do grupo; as que ele tem direto ficam.",
                "The user stops inheriting the group's permissions; the ones granted directly "
                "stay.",
            ),
            sql="REVOKE {group:ident} FROM {user:ident}",
            params=_PG_MEMBER,
            docs=_PG_DOCS[3:4],
            applies=_PG_APPLIES,
        )
    )


def _mysql() -> None:
    register(
        Intervention(
            id="mysql.access.group.create",
            engine="mysql",
            title=_t("Criar grupo (role)", "Create group (role)"),
            description=_t(
                "Cria um grupo (role do MySQL 8.0+) para reunir contas e dar permissões a todas.",
                "Creates a group (MySQL 8.0+ role) to gather accounts and grant permissions to "
                "all of them.",
            ),
            effect=_t(
                "A role passa a existir, vazia e sem permissões. Ela não faz login. Indisponível "
                "no MySQL 5.7, que não tem roles.",
                "The role starts to exist, empty and without permissions. It cannot log in. "
                "Unavailable on MySQL 5.7, which has no roles.",
            ),
            sql="CREATE ROLE {group:text}",
            params=_MY_GROUP,
            docs=_MYSQL_DOCS[:2],
            applies=_MYSQL_APPLIES,
            needs_groups=True,
        )
    )
    register(
        Intervention(
            id="mysql.access.group.drop",
            engine="mysql",
            title=_t("Excluir grupo (role)", "Drop group (role)"),
            description=_t(
                "Exclui a role. Antes, o app mostra quantos membros ela tem e quantas permissões "
                "foram dadas a ela.",
                "Drops the role. First, the app shows how many members it has and how many "
                "privileges were granted to it.",
            ),
            effect=_t(
                "A role some e as contas perdem o que só recebiam por ela (valem as próximas "
                "conexões). Indisponível no MySQL 5.7.",
                "The role disappears and accounts lose what they only got through it (applies to "
                "next connections). Unavailable on MySQL 5.7.",
            ),
            sql="DROP ROLE {group:text}",
            params=_MY_GROUP,
            docs=_MYSQL_DOCS[2:3],
            applies=_MYSQL_APPLIES,
            needs_groups=True,
            group_impact_param="group",
        )
    )
    member_params = _MY_MEMBER
    register(
        Intervention(
            id="mysql.access.group.add_member",
            engine="mysql",
            title=_t("Colocar conta no grupo", "Add account to group"),
            description=_t(
                "Dá a role à conta (GRANT). A role só vale na sessão depois de ativada; para ela "
                "valer sempre, use a opção de role padrão.",
                "Grants the role to the account (GRANT). The role only applies in a session once "
                "activated; to make it always apply, use the default role option.",
            ),
            effect=_t(
                "A conta passa a ser membro, mas a role NÃO fica ativa nas conexões novas até ser "
                "definida como padrão (SET DEFAULT ROLE) ou ativada com SET ROLE.",
                "The account becomes a member, but the role is NOT active on new connections until "
                "it is set as default (SET DEFAULT ROLE) or activated with SET ROLE.",
            ),
            sql="GRANT {group:text} TO {user:text}@{host:text}",
            params=member_params,
            docs=_MYSQL_DOCS[3:4],
            applies=_MYSQL_APPLIES,
            needs_groups=True,
        )
    )
    register(
        Intervention(
            id="mysql.access.group.add_member_default",
            engine="mysql",
            title=_t(
                "Colocar conta no grupo e ativar como role padrão",
                "Add account to group and make it a default role",
            ),
            description=_t(
                "Dá a role à conta e define as roles dela como padrão (SET DEFAULT ROLE ALL): "
                "todas as roles dadas à conta, inclusive esta, ficam ativas em cada conexão nova.",
                "Grants the role to the account and sets its roles as default (SET DEFAULT ROLE "
                "ALL): every role granted to the account, this one included, is active on each "
                "new connection.",
            ),
            effect=_t(
                "A conta passa a ser membro e a role vale já nas próximas conexões. Atenção: "
                "ALL também ativa por padrão outras roles que a conta já tinha e que não eram "
                "padrão.",
                "The account becomes a member and the role applies from its next connections. "
                "Note: ALL also makes default any other roles the account already had that were "
                "not default.",
            ),
            sql=(
                "GRANT {group:text} TO {user:text}@{host:text};\n"
                "SET DEFAULT ROLE ALL TO {user:text}@{host:text}"
            ),
            params=member_params,
            docs=(_MYSQL_DOCS[3], _MYSQL_DOCS[5]),
            applies=_MYSQL_APPLIES,
            needs_groups=True,
        )
    )
    register(
        Intervention(
            id="mysql.access.group.remove_member",
            engine="mysql",
            title=_t("Tirar conta do grupo", "Remove account from group"),
            description=_t(
                "Tira a role da conta (REVOKE): ela perde as permissões que vinham do grupo.",
                "Revokes the role from the account (REVOKE): it loses the permissions that came "
                "from the group.",
            ),
            effect=_t(
                "A conta deixa de ser membro; as permissões diretas ficam. Quem está conectado "
                "só perde a role ao reconectar.",
                "The account stops being a member; direct permissions stay. Connected sessions "
                "only lose the role after reconnecting.",
            ),
            sql="REVOKE {group:text} FROM {user:text}@{host:text}",
            params=member_params,
            docs=_MYSQL_DOCS[4:5],
            applies=_MYSQL_APPLIES,
            needs_groups=True,
        )
    )


_pg()
_mysql()
