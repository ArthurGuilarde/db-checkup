# Ambiente de teste (`testenv/`)

PostgreSQL 17 e MySQL 8.4 (LTS) em Docker (e, no perfil `extra`, PostgreSQL 15, 16, 18 e 19 e MySQL 8.0, 9.7 e 26.10), com um banco de exemplo (`shop`) e cenários que
provocam bloqueios e sessões longas. Serve para desenvolver e testar os diagnósticos.
**Nunca use em produção**: as senhas são fixas e públicas.

## Subir e derrubar

```bash
docker compose -f testenv/compose.yaml up -d --wait   # sobe e espera os dados entrarem
docker compose -f testenv/compose.yaml down -v        # derruba e apaga os dados
```

| Banco | Imagem | Endereço | Usuário / senha | Banco |
| --- | --- | --- | --- |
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

## Cenários de carga

Os bancos sobem vazios e quietos. Estes comandos criam dados e provocam casos reais para ver o app
funcionando sem usar produção. Só dados inventados, só no banco `shop`. Funcionam nos três
bancos: `--engine postgresql` (padrão), `mysql` (8.4) e `mysql80` (precisa do perfil `extra`:
`docker compose -f testenv/compose.yaml --profile extra up -d --wait`).

```bash
uv run python -m testenv.carga lista                          # mostra os cenários
uv run python -m testenv.carga fragmentacao --engine mysql    # prepara e termina
uv run python -m testenv.carga cadeia-de-bloqueio --seconds 300   # segura até o tempo ou Ctrl+C
uv run python -m testenv.carga limpar --engine mysql          # desfaz tudo (tabelas carga_*, contas, logs)
testenv\cenario.cmd volume --engine mysql80                   # atalho no Windows (testenv/cenario.sh no Linux/macOS)
```

**Preparam e terminam** (o efeito fica até o `limpar`):

| Cenário | O que cria | O que deve aparecer no app |
| --- | --- | --- |
| `volume` | 150 tabelas `carga_t001..` (metade sem chave primária, cada uma com índice sem uso) e `carga_eventos` com 400 mil linhas | Centenas de achados: barra de progresso e regra em execução, tempo limite por regra, achados agrupados, exportação com barra, sem rolagem longa. Em `carga_eventos`, rode VACUUM/ANALYZE/CREATE INDEX pelo Executar e veja a janela com tempo e andamento |
| `fragmentacao` | `carga_fragmentada` com 70% das linhas apagadas, sem VACUUM/OPTIMIZE | MySQL: coluna Espaço livre alta e achado de OPTIMIZE; PostgreSQL: muitas linhas mortas e achado de VACUUM. Rodar a ação mostra o antes e depois |
| `estatisticas` | `carga_estatistica_velha`: analisada com 2 linhas e depois com 200 mil linhas novas (no MySQL a estatística é datada de 90 dias atrás) | Achado de estatística velha e o botão Analisar (ANALYZE) com antes e depois |
| `contas` | `carga_ana` (ativa, 40 consultas), `carga_bia` (nunca entrou), `carga_caio` (limite de 2 conexões) e `carga_dani` (bloqueada); senha `carga` | Aba Usuários: ana com muitas interações e tabelas tocadas, bia e dani sem atividade; caio já com limite para editar |
| `trafego` | 180 varreduras completas em `audit_log` e `customers` e uso de `idx_orders_customer` | Uso recente: tabelas ativas, índice usado e os sem uso |
| `consultas-pesadas` | Garante `pg_stat_statements` (PostgreSQL) ou o consumidor `statements_digest` (MySQL) e roda 4 consultas lentas (0,5 s) em `carga_consulta_b`, 500 consultas baratas por id e 6 varreduras sem índice em `carga_consulta_a` | Aba Consultas: a lenta lidera por tempo total e médio, a frequente por execuções, a varredura por linhas lidas; filtrar por `carga_consulta_a` esconde a lenta. Guarde um snapshot, rode o cenário de novo e compare |
| `logs-formato --formato csvlog` (ou `jsonlog`, `stderr`, `csvlog,stderr`) | Troca o formato do log do PostgreSQL e liga o registro de conexões | Logs de acesso lê o formato e diz qual escolheu |
| `recusas` | Liga o registro de acessos e faz 5 tentativas recusadas (senha errada, conta inexistente, conta bloqueada) | Logs de acesso com as recusas ao lado dos acessos normais |
| `derrubadas` | 3 sessões encerradas pelo servidor por tempo ocioso e 3 que somem sem se despedir | MySQL: "Aborted connection" no log de erros (aba Usuários); PostgreSQL: encerramentos por tempo no log |
| `acessos` | Grupos aninhados `acc_leitura` <- `acc_equipe`, usuários `acc_ana`, `acc_bia`, `acc_dono` (senha `acc_senha`), schemas/bancos `acc_vendas` e `acc_estoque` com tabelas de donos diferentes e uma tabela sem permissão do grupo; `--limpar` remove | Aba Acessos: grupo dentro de grupo, matriz com origem herdada, reconciliação (PostgreSQL). Roteiro: [docs/testing/ROTEIRO-ACESSOS.md](../docs/testing/ROTEIRO-ACESSOS.md) |
| `indices` | `carga_indices` (20 mil linhas, 12 índices, `carga_ix_status` com 3 valores); no MySQL também `carga_ix_invisivel`; no PostgreSQL `carga_filho` com FK sem índice | Diagnóstico > Índices e tabelas: baixa cardinalidade, excesso de índices por tabela, índice invisível (MySQL) e FK sem índice (PostgreSQL); aparecem na coluna Problemas e na Inspeção. No MySQL o InnoDB cria o índice da FK sozinho, então não há achado de FK |

**Seguram até o tempo acabar** (`--seconds`, padrão 180; Ctrl+C sai; ao sair tudo é desfeito):

| Cenário | O que mantém | O que deve aparecer no app |
| --- | --- | --- |
| `cadeia-de-bloqueio` | A segura o pedido 1, B segura o pedido 2 e espera A, C espera B | Aba Bloqueios com a cadeia A, B e C; clique numa linha abre a Inspeção |
| `transacao-longa` | Transação aberta que travou 15 mil pedidos, sem ninguém esperando | Seção Transações segurando locks, antes de alguém ficar esperando |
| `sessoes-paradas` | 20 sessões: 10 em transação parada (*idle in transaction*) e 10 só conectadas (*idle*/*Sleep*) | Clientes com as sessões paradas e compactas, histórico crescendo |
| `muitas-conexoes` | 60 conexões ao mesmo tempo | Pico de conexões na aba Servidor |
| `transacao-grande` | Transação ativa que alterou 100 mil linhas de `carga_grande` e segue trabalhando | Clientes: transação longa ativa e transação grande (MySQL); em Configurações baixe o limite de transação longa (ex.: 5 s) para ver logo |
| `perto-do-timeout` | 3 sessões paradas com limite de ociosidade de 90 s (`idle_session_timeout` / `wait_timeout`) | Clientes: depois de ~72 s as sessões aparecem como perto do limite |
| `metadata-lock` | A lê `carga_mdl` numa transação aberta e B espera o lock para `ALTER TABLE` | Clientes: espera de metadata lock e sessão bloqueando/bloqueada (A bloqueia B) |

Para validar no MySQL 8.0, use o mesmo cenário com `--engine mysql80`. Rodar `limpar` entre
rodadas evita que um cenário misture com o anterior.

## Outras versões do banco

Serviços extras ficam no perfil `extra` do `compose.yaml`. Sobem todos com `docker compose -f testenv/compose.yaml --profile extra up -d --wait`.

| Serviço | Imagem | Porta |
| --- | --- | --- |
| `postgres` (padrão) | `postgres:17.12` | `55432` |
| `postgres15` | `postgres:15` | `55433` |
| `postgres16` | `postgres:16` | `55434` |
| `postgres18` | `postgres:18` | `55435` |
| `postgres19` | `postgres:19` | `55436` |
| `mysql` (padrão) | `mysql:8.4.13` | `53306` |
| `mysql80` | `mysql:8.0` | `53307` |
| `mysql97` | `mysql:9.7` | `53308` |
| `mysql2610` | `mysql:26.10` | `53309` |

Com o pacote de regras 1.6.0 a suíte de integração roda contra cada par abaixo; cada linha é uma execução:

```bash
DBCHECKUP_TESTENV_POSTGRES_PORT=55432 DBCHECKUP_TESTENV_MYSQL_PORT=53306 uv run pytest -q tests/integration  # PG 17 + MySQL 8.4
DBCHECKUP_TESTENV_POSTGRES_PORT=55433 DBCHECKUP_TESTENV_MYSQL_PORT=53307 uv run pytest -q tests/integration  # PG 15 + MySQL 8.0
DBCHECKUP_TESTENV_POSTGRES_PORT=55434 DBCHECKUP_TESTENV_MYSQL_PORT=53308 uv run pytest -q tests/integration  # PG 16 + MySQL 9.7
DBCHECKUP_TESTENV_POSTGRES_PORT=55435 DBCHECKUP_TESTENV_MYSQL_PORT=53309 uv run pytest -q tests/integration  # PG 18 + MySQL 26.10
DBCHECKUP_TESTENV_POSTGRES_PORT=55436 DBCHECKUP_TESTENV_MYSQL_PORT=53306 uv run pytest -q tests/integration  # PG 19 + MySQL 8.4
```

Execuções em paralelo precisam de portas diferentes (os testes mexem no banco); o par PG 19 reaproveita o MySQL 8.4, então não rode junto com o primeiro.

Diferenças entre versões que o `testenv` e os testes já tratam:

- **PostgreSQL 18+:** `log_connections` deixou de ser booleano e virou uma lista (`receipt`, `authentication`, `authorization`, `setup_durations`, `all`; vazio = desligado; `on` é apelido de `receipt,authentication,authorization`). A regra e a tela de logs de acesso tratam os dois formatos.
- **PostgreSQL 15:** não tem `last_seq_scan`/`last_idx_scan` (só a partir da 16): o inventário declara o último uso como não suportado.
- **MySQL 9.7 e 26.10:** a função `MD5()` não existe mais (erro 1305); use `LEFT(SHA2(RAND(), 256), 32)` em dados de teste. Depois do 9.7 a Oracle numera por calendário (`AA.M`): não existe 9.8, o próximo é o 26.10.

Para rodar a suíte contra eles, use `DBCHECKUP_TESTENV_MYSQL_PORT` / `DBCHECKUP_TESTENV_POSTGRES_PORT`.

## Testes de integração

Ficam em `tests/integration/` e ganham a marca `integration`. Com o ambiente fora do ar, são pulados.

```bash
uv run pytest tests/integration        # só integração
uv run pytest -m "not integration"     # sem integração
```
