# Roteiro de teste manual: aba Usuários e Acessos

Cobre o módulo Acessos em PostgreSQL e MySQL 8, com um cenário pronto.
Rode uma vez em cada banco. Tempo estimado: 30 minutos. O teste automático equivalente é
`tests/integration/test_access_module_e2e_live.py`; este roteiro cobre o que só se vê na tela.

## Subir o cenário

Com os bancos de teste no ar (`docker compose -f testenv/compose.yaml up -d --wait`), na raiz do
repositório:

```bash
uv run python -m testenv.carga acessos --engine postgresql
uv run python -m testenv.carga acessos --engine mysql
```

Recriar do zero: rode o mesmo comando de novo. Remover tudo: acrescente `--limpar`. No Windows use
`testenv\cenario.cmd acessos --engine mysql`. O cenário só mexe em objetos que começam com `acc_`.

O que ele cria (senha de todas as contas: `acc_senha`):

| Objeto | PostgreSQL | MySQL |
| --- | --- | --- |
| Grupos aninhados | `acc_leitura` <- `acc_equipe` (papéis sem login) | roles `acc_leitura` <- `acc_equipe` |
| Usuários | `acc_ana` (no grupo `acc_equipe`), `acc_bia` (sem grupo), `acc_dono` | as mesmas contas em `%` |
| Onde ficam as tabelas | schemas `acc_vendas` e `acc_estoque` | bancos `acc_vendas` e `acc_estoque` |
| Donos diferentes | `acc_vendas.pedidos` é de `acc_dono`; `itens` e `acc_estoque.produtos` são do administrador | não há dono por tabela |
| Estado inconsistente | o grupo lê `pedidos`, mas **não** lê `itens`, nem `produtos`, e não há permissões padrão | o grupo lê só `acc_vendas.pedidos` |

Crie uma conexão com administrador no app (PostgreSQL: `dbcheckup`/`dbcheckup`, banco `shop`; MySQL:
`root`/`dbcheckup`), **desligue o modo seguro** dela e abra o Diagnóstico > **Usuários e Acessos**.

## Roteiro

Marque **OK** ou **Falhou** e anote o que viu. Falha que não seja só de texto vira correção ou uma issue nova.

| # | O que fazer | Esperado | Resultado |
| --- | --- | --- | --- |
| 1 | Abra a aba Usuários e Acessos. | Lista usuários e grupos: `acc_ana`, `acc_bia`, `acc_dono`, `acc_leitura`, `acc_equipe`. `acc_equipe` mostra `acc_ana` como membro e `acc_leitura` mostra `acc_equipe` (grupo dentro de grupo). | |
| 2 | Abra `acc_ana` e veja a matriz de permissões do schema/banco `acc_vendas`. | `pedidos` com SELECT herdado (via `acc_equipe` > `acc_leitura`). `itens` sem permissão. A origem de cada permissão é legível. | |
| 3 | **Criar grupo**: nome `acc_time`. | A prévia mostra o comando; confirmar cria; o grupo aparece vazio na lista. | |
| 4 | **Criar usuário** `acc_joana` com uma senha (ex.: `Troca-Me-9`). | O campo de senha é escondido; a prévia mostra `'***'` no lugar da senha; o usuário aparece ativo. Entrar no banco com ele funciona. | |
| 5 | **Colocar no grupo**: `acc_joana` em `acc_time`. | `acc_time` lista `acc_joana` como membro. No MySQL a role fica como padrão da conta. | |
| 6 | **Conceder** ao grupo `acc_time`: PostgreSQL, uso do schema `acc_estoque` e leitura de todas as tabelas, mais as permissões padrão para os donos (administrador e `acc_dono`). MySQL, leitura do banco `acc_estoque`. | A prévia traz o antes e o depois. `acc_joana` já lê `acc_estoque.produtos`. | |
| 7 | Crie uma tabela nova em `acc_estoque` (por um cliente SQL, como o administrador; no PostgreSQL também como `acc_dono`). | `acc_joana` lê a tabela nova sem conceder de novo (permissão padrão no PostgreSQL; permissão no banco inteiro no MySQL). | |
| 8 | **Reconciliar** o grupo `acc_leitura`, modelo leitura (PostgreSQL, schema `acc_vendas`). No MySQL a tela deve avisar que não se aplica. | PostgreSQL: lista `itens` (dono administrador) como faltando, mais o USAGE e as permissões padrão. Rodar as ações uma a uma corrige; ao reconciliar de novo, nada falta e `acc_ana` lê `itens`. MySQL: explicação em vez de lista; para corrigir, conceda SELECT no banco `acc_vendas` ao grupo. | |
| 9 | **Inativar** `acc_joana`. | Aparece como inativa; a prévia avisa de sessões abertas dela; ela não consegue mais entrar. **Reativar** devolve o acesso. | |
| 10 | **Validade da senha**: defina uma data futura (PostgreSQL) ou 30 dias (MySQL); depois uma data passada (PostgreSQL) ou "vencer agora" (MySQL); depois remova a validade. | O estado da senha na lista muda (válida, vencida, sem validade). Vencida no PostgreSQL impede o login. | |
| 11 | **Redefinir a senha** de `acc_joana` (ex.: `Outra-Senha-7`). | A senha antiga deixa de entrar e a nova entra. A senha vencida (MySQL) volta a valer. | |
| 12 | **Tirar do grupo** `acc_joana` em `acc_time`. | `acc_time` fica sem membros; `acc_joana` perde a leitura de `acc_estoque`, mas ainda entra. | |
| 13 | **Excluir o grupo** `acc_time`. | PostgreSQL: o app **bloqueia** enquanto houver permissões concedidas ao grupo e explica; revogue o que foi concedido no passo 6 e exclua de novo. MySQL: exclui direto, mostrando quantos membros e permissões ele tinha. | |
| 14 | Abra o **Histórico** de intervenções. | Todas as ações dos passos 3 a 13 aparecem com o comando exato. **Nenhuma senha** aparece (`'***'` no lugar). | |
| 15 | Troque o idioma (PT/EN) e repasse a aba. | Todos os textos novos existem nos dois idiomas. | |

## Limpar

```bash
uv run python -m testenv.carga acessos --engine postgresql --limpar
uv run python -m testenv.carga acessos --engine mysql --limpar
```

## Registrar o resultado

Cole a tabela preenchida numa issue do repositório, com o banco e a versão usados.
