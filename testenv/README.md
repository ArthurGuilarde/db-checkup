# Ambiente de teste (`testenv/`)

PostgreSQL 17 e MySQL 8 (8.4 LTS) em Docker, com um banco de exemplo (`shop`) e cenários que
provocam bloqueios e sessões longas. Serve para desenvolver e testar os diagnósticos.
**Nunca use em produção**: as senhas são fixas e públicas.

## Subir e derrubar

```bash
docker compose -f testenv/compose.yaml up -d --wait   # sobe e espera os dados entrarem
docker compose -f testenv/compose.yaml down -v        # derruba e apaga os dados
```

| Banco | Imagem | Endereço | Usuário / senha | Banco |
| --- | --- | --- | --- | --- |
| PostgreSQL | `postgres:17.12` | `127.0.0.1:55432` | `dbcheckup` / `dbcheckup` | `shop` |
| MySQL | `mysql:8.4.13` | `127.0.0.1:53306` | `dbcheckup` / `dbcheckup` (root: `dbcheckup`) | `shop` |

As portas fogem do padrão para não brigar com um banco já instalado. `DBCHECKUP_TESTENV_HOST` troca o
host usado pelos testes e cenários (Docker noutra máquina, por exemplo).

## O banco de exemplo

Tabelas `categories`, `customers`, `products`, `orders`, `order_items` e `audit_log`, com dezenas de
milhares de linhas e chaves estrangeiras entre elas. Situações de propósito, para os diagnósticos
acharem algo:

| Situação | PostgreSQL | MySQL |
| --- | --- | --- |
| Índice sem uso | `idx_customers_created_at` | `idx_customers_created_at` |
| Índice duplicado | `idx_orders_customer_dup` | `idx_orders_customer_dup` |
| Índice redundante (coberto por outro que começa pelas mesmas colunas) | `idx_orders_status` (coberto por `idx_orders_status_created`) | `idx_orders_status` (coberto por `idx_orders_status_created`) |
| FK sem índice | `order_items.product_id` | — (o InnoDB indexa toda FK) |
| Tabela sem chave primária | `audit_log` | `audit_log` |

Scripts em `postgres/` e `mysql/`, rodados pelo próprio container na primeira subida. Mudou um script:
`down -v` e `up` de novo. O PostgreSQL vem com `pg_stat_statements` e `logging_collector` ligado (o log
vai para arquivo, que o app lê na tela de logs de acesso; `log_connections` fica desligado, como no
padrão), e com o usuário `dbcheckup_monitor` (senha `dbcheckup`, só `pg_monitor`, sem acesso aos
arquivos). No MySQL o usuário `dbcheckup` lê `performance_schema`, `sys`, `mysql.innodb_index_stats`
(tamanho de cada índice) e `mysql.general_log` (logs de acesso, quando o general log grava em tabela).

**Logs de acesso:** para ver acessos na tela, ligue o registro com o administrador:

```bash
# PostgreSQL (desligar: ALTER SYSTEM RESET log_connections + pg_reload_conf)
docker exec dbcheckup-testenv-postgres-1 psql -U dbcheckup -d shop -c "ALTER SYSTEM SET log_connections = on" -c "SELECT pg_reload_conf()"
# MySQL (desligar: SET GLOBAL general_log = 'OFF')
docker exec dbcheckup-testenv-mysql-1 mysql -uroot -pdbcheckup -e "SET GLOBAL log_output = 'TABLE'; SET GLOBAL general_log = 'ON'"
```

## Cenários

```bash
uv run python -m testenv.scenarios lock --engine postgresql --seconds 120
uv run python -m testenv.scenarios long --engine mysql --seconds 60
uv run python -m testenv.scenarios idle --engine postgresql
```

- `lock`: uma sessão segura o pedido 1 numa transação aberta e outra fica esperando por ele.
- `long`: uma consulta lenta (`pg_sleep` / `SLEEP`) roda pelo tempo pedido.
- `idle`: uma transação aberta com uma linha alterada, parada (*idle in transaction*).

Ctrl+C encerra antes. Ao sair, tudo é desfeito (rollback). As sessões se identificam como
`dbcheckup-scenario-<nome>` (`application_name` no PostgreSQL, `program_name` no MySQL).

## Outras versões do banco

Serviços extras ficam no perfil `extra` do `compose.yaml` (ex.: `mysql80`, porta 53307). Para rodar a suíte contra eles, use `DBCHECKUP_TESTENV_MYSQL_PORT` / `DBCHECKUP_TESTENV_POSTGRES_PORT`.

## Testes de integração

Ficam em `tests/integration/` e ganham a marca `integration`. Com o ambiente fora do ar, são pulados.

```bash
uv run pytest tests/integration        # só integração
uv run pytest -m "not integration"     # sem integração
```
