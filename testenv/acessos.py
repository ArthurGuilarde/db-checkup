"""Cenário `acessos`: grupos aninhados, usuários, schemas e tabelas de donos diferentes
e um estado inconsistente de propósito, para validar o módulo Acessos sem produção.

Tudo o que o cenário cria começa com `acc_`, e `limpar` remove só isso.

    acc_leitura  grupo (papel sem login / role no MySQL) com leitura em acc_vendas.pedidos
    acc_equipe   grupo aninhado: é membro de acc_leitura
    acc_ana      usuária, membro de acc_equipe (herda a leitura de acc_leitura)
    acc_bia      usuária sem grupo
    acc_dono     usuário dono de tabelas (PostgreSQL) e conta comum (MySQL)
    acc_vendas   schema (PostgreSQL) ou banco (MySQL) com `pedidos` (dono acc_dono no
                 PostgreSQL) e `itens` (dono do administrador)
    acc_estoque  segundo schema/banco com `produtos`, sem nenhuma permissão para o grupo

Estado inconsistente: o grupo acc_leitura lê `pedidos`, mas NÃO lê `itens` (nem `produtos`), e
não há permissões padrão para tabelas novas. A reconciliação (PostgreSQL) deve achar e corrigir.
A senha de todas as contas é `acc_senha`.
"""

from __future__ import annotations

from typing import Any, Protocol

PREFIX = "acc_"
PASSWORD = "acc_senha"
GROUPS = ("acc_leitura", "acc_equipe")
USERS = ("acc_ana", "acc_bia", "acc_dono")
SCHEMAS = ("acc_vendas", "acc_estoque")


class Executor(Protocol):
    """O que o cenário precisa de uma conexão administrativa (a `Conn` do `carga`)."""

    def execute(self, sql: str, *args: Any) -> None: ...

    def rows(self, sql: str) -> list[tuple[Any, ...]]: ...


def limpar_postgresql(admin: Executor) -> None:
    """Remove schemas e papéis `acc_*` (inclusive os que os testes criaram com o prefixo)."""
    for (schema,) in admin.rows("SELECT nspname FROM pg_namespace WHERE nspname LIKE 'acc\\_%'"):
        admin.execute(f'DROP SCHEMA IF EXISTS "{schema}" CASCADE')
    for (role,) in admin.rows("SELECT rolname FROM pg_roles WHERE rolname LIKE 'acc\\_%'"):
        admin.execute(f'DROP OWNED BY "{role}"')
        admin.execute(f'DROP ROLE IF EXISTS "{role}"')


def preparar_postgresql(admin: Executor, database: str) -> None:
    limpar_postgresql(admin)
    admin.execute('CREATE ROLE "acc_leitura" NOLOGIN')
    admin.execute('CREATE ROLE "acc_equipe" NOLOGIN IN ROLE "acc_leitura"')
    admin.execute(f'CREATE ROLE "acc_ana" LOGIN PASSWORD \'{PASSWORD}\' IN ROLE "acc_equipe"')
    admin.execute(f"CREATE ROLE \"acc_bia\" LOGIN PASSWORD '{PASSWORD}'")
    admin.execute(f"CREATE ROLE \"acc_dono\" LOGIN PASSWORD '{PASSWORD}'")
    admin.execute('CREATE SCHEMA "acc_vendas"')
    admin.execute('CREATE TABLE "acc_vendas".pedidos (id serial PRIMARY KEY, total numeric)')
    admin.execute('ALTER TABLE "acc_vendas".pedidos OWNER TO "acc_dono"')
    admin.execute('CREATE TABLE "acc_vendas".itens (id serial PRIMARY KEY, pedido int)')
    admin.execute('CREATE SCHEMA "acc_estoque"')
    admin.execute('CREATE TABLE "acc_estoque".produtos (id serial PRIMARY KEY, nome text)')
    # o que o grupo já tem: conectar, usar o schema de vendas e ler SÓ `pedidos`
    admin.execute(f'GRANT CONNECT ON DATABASE "{database}" TO "acc_leitura"')
    admin.execute('GRANT USAGE ON SCHEMA "acc_vendas" TO "acc_leitura"')
    admin.execute('GRANT SELECT ON "acc_vendas".pedidos TO "acc_leitura"')


def limpar_mysql(admin: Executor) -> None:
    for (schema,) in admin.rows("SHOW DATABASES LIKE 'acc\\\\_%'"):
        admin.execute(f"DROP DATABASE IF EXISTS `{schema}`")
    accounts = admin.rows("SELECT User, Host FROM mysql.user WHERE User LIKE 'acc\\\\_%'")
    for user, host in accounts:
        admin.execute(f"DROP USER IF EXISTS '{user}'@'{host}'")


def preparar_mysql(admin: Executor) -> None:
    limpar_mysql(admin)
    admin.execute("CREATE ROLE 'acc_leitura'@'%'")
    admin.execute("CREATE ROLE 'acc_equipe'@'%'")
    admin.execute("GRANT 'acc_leitura'@'%' TO 'acc_equipe'@'%'")
    for user in USERS:
        admin.execute(f"CREATE USER '{user}'@'%' IDENTIFIED BY '{PASSWORD}'")
    admin.execute("GRANT 'acc_equipe'@'%' TO 'acc_ana'@'%'")
    admin.execute("SET DEFAULT ROLE ALL TO 'acc_ana'@'%'")
    admin.execute("CREATE DATABASE `acc_vendas`")
    admin.execute(
        "CREATE TABLE `acc_vendas`.pedidos (id INT AUTO_INCREMENT PRIMARY KEY, total DECIMAL(10,2))"
    )
    admin.execute("CREATE TABLE `acc_vendas`.itens (id INT AUTO_INCREMENT PRIMARY KEY, pedido INT)")
    admin.execute("CREATE DATABASE `acc_estoque`")
    admin.execute(
        "CREATE TABLE `acc_estoque`.produtos (id INT AUTO_INCREMENT PRIMARY KEY, nome TEXT)"
    )
    # o que o grupo já tem: ler SÓ `pedidos` (MySQL não tem dono por tabela nem permissão padrão)
    admin.execute("GRANT SELECT ON `acc_vendas`.pedidos TO 'acc_leitura'@'%'")
