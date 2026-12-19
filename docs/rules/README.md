# Pacote de regras: formato

> Decisões: [ADR-007](../adrs/ADR-007-pacote-de-regras-versionado-separado-do-app.json) (regras fora do código)
> e [ADR-008](../adrs/ADR-008-modo-seguro-somente-leitura-por-padrao.json) (modo seguro).
> Schema (fonte de verdade): [`src/dbcheckup/rules/schema/rules-package.schema.json`](../../src/dbcheckup/rules/schema/rules-package.schema.json).

As regras de diagnóstico não ficam no código Python. Ficam num **pacote de regras**: um JSON com um
manifesto e a lista de regras, gerado a partir da documentação oficial de cada banco e entregue ao
usuário como update (um arquivo baixado do site e importado no app).


## Onde fica

| O quê | Onde |
| --- | --- |
| Schema | `src/dbcheckup/rules/schema/rules-package.schema.json` (JSON Schema Draft 2020-12) |
| Pacote embutido no app | `src/dbcheckup/rules/builtin/`: `manifest.json` + uma regra por arquivo em `rules/<id>.json` |
| Validação | `dbcheckup.rules.package.validate_package()` (schema + conferências abaixo) |
| Arquivo único de update | `uv run python scripts/pack_rules.py [pasta] [saída]` gera `dist/dbcheckup-rules-<versão>.json` e imprime o SHA-256 |

O arquivo de update e o pacote embutido têm o mesmo conteúdo: `{"manifest": {...}, "rules": [...]}`.
A pasta existe só para facilitar escrever e revisar uma regra por vez.

## Manifesto

```json
{
  "format": 1,
  "version": "0.1.0",
  "released_at": "2026-12-14",
  "description": { "pt": "…", "en": "…" },
  "targets": [
    { "engine": "postgresql", "version": "17" },
    { "engine": "mysql", "version": "8.4" }
  ]
}
```

- `format`: versão do formato. Só muda quando o app precisa mudar para ler o pacote.
- `version`: versão do **pacote** (`MAIOR.MENOR.CORREÇÃO`), independente da versão do app. Um update só é aceito se for mais novo que o pacote em uso.
- `released_at`: data de publicação, `AAAA-MM-DD`.
- `targets`: bancos e versões cobertos. PostgreSQL é identificado pela versão principal (`"17"`); MySQL pela principal e menor (`"8.4"`), porque mudam diagnósticos entre 8.0 e 8.4.

## Regra

| Campo | Obrigatório | O que é |
| --- | --- | --- |
| `id` | sim | `banco.área.nome`, único no pacote (ex.: `postgresql.tables.no_primary_key`). No pacote embutido, é também o nome do arquivo. |
| `engine` | sim | `postgresql` ou `mysql`. |
| `versions` | sim | Faixa em que a regra vale, inclusive: `{"min": "8.0", "max": "8.4"}`. Sem `max`, vale da `min` em diante. Precisa cobrir pelo menos uma versão de `targets`. |
| `area` | sim | `indexes`, `tables`, `locks`, `clients`, `logs`, `queries`, `config`, `replication`, `disk` ou `audit`: a tela onde o achado aparece. |
| `audit_questions` | não | Só em regras da área `audit`: a que perguntas de auditoria o achado responde, entre `who` (quem), `when` (quando), `where` (de onde), `what` (o quê) e `result` (resultado). |
| `title` | sim | Título curto, `{"pt", "en"}`. |
| `technical_term` | sim | Nome técnico do banco (visão, variável, conceito). **Nunca é traduzido**. |
| `query.sql` | sim | Consulta **só de leitura**: começa com `SELECT`, `WITH` ou `SHOW`. Roda em sessão somente leitura e com tempo limite. |
| `query.columns` | sim | Colunas que a consulta devolve (use `AS` com nome minúsculo). Critérios e textos só podem usar estas. |
| `finding.object` | sim | Objeto afetado montado com as colunas, ex.: `{table_schema}.{table_name}`. |
| `finding.conditions` | não | Condições (todas precisam bater) para uma linha virar achado. Sem condições, cada linha é um achado. |
| `severity` | sim | `info`, `warning` ou `critical`. |
| `params` | não | Limites ajustáveis que as condições usam (veja [Limites](#limites-ajustáveis-params)). |
| `severity_rules` | não | Lista de `{conditions, severity}`: a primeira cujas condições batem troca a severidade. |
| `explanation` | sim | Explicação simples, `{"pt", "en"}`, para quem não é especialista. |
| `suggestion` | sim | O que fazer, `{"pt", "en"}`. |
| `suggested_sql` | não | `{sql, kind}`: comando ou consulta para copiar. `kind` é `read` (só leitura) ou `intervention` (altera o banco: segue o modo seguro, ADR-008). |
| `docs` | sim | Pelo menos um link `https://` para a documentação oficial de onde a regra saiu (`{url, title}`). |

### Condições

`{"column": "idx_scan", "op": "eq", "value": 0}`. Operadores: `eq`, `ne`, `gt`, `gte`, `lt`, `lte`,
`in` e `not_in` (com lista em `value`), `is_null` e `not_null` (sem `value`).

### Limites ajustáveis (`params`)

Um número que decide um achado (linhas, MB, segundos, %) não vai fixo na condição: a regra o declara
em `params` e a condição aponta para ele com `param` no lugar de `value`.

```json
"params": [
  {
    "id": "fragmentation_min_mb",
    "label": { "pt": "Fragmentação: espaço livre mínimo (MB)", "en": "Fragmentation: minimum free space (MB)" },
    "explanation": { "pt": "…", "en": "…" },
    "group": "maintenance", "unit": "MB", "default": 100, "min": 0, "max": 10000000, "factor": 1048576
  }
],
"finding": { "conditions": [{ "column": "free_bytes", "op": "gte", "param": "fragmentation_min_mb" }] }
```

- `default` vale enquanto o usuário não mexer na tela **Configurações** (ele muda o valor global ou o de uma conexão); `min` e `max` limitam o valor aceito.
- `factor` converte a unidade do usuário para a da coluna comparada (1048576 para MB contra bytes). Padrão 1.
- `group` (`use`, `maintenance`, `sessions`, `tables`, `indexes`, `locks`) agrupa o limite na tela.
- O mesmo `id` em regras diferentes precisa ter exatamente a mesma declaração; todo `param` usado precisa estar declarado e todo declarado precisa ser usado.
- Cada achado traz `limits` com os valores usados. Pacotes sem `params` (1.0.0) continuam válidos.
- Um pacote com `params` só abre em app que conhece o campo (v0.2 em diante).

### Marcadores nos textos

- `{coluna}` é trocado pelo valor da coluna na linha do achado. Vale em `title`, `explanation`,
  `suggestion`, `finding.object` e `suggested_sql`. A interface mostra o valor como nome técnico.
- `{coluna:ident}` só vale em `suggested_sql`: entra como identificador entre as aspas do banco
  (`"x"` no PostgreSQL, `` `x` `` no MySQL), para o comando copiado funcionar com qualquer nome.

## Dicas da aba Consultas (`query_hints`)

Campo opcional na raiz do pacote. Cada dica diz o que quer dizer um tipo conhecido de consulta
(COMMIT, ROLLBACK, SET, SELECT de verificação) para quem vê uma delas no topo do ranking e acha que é um
SQL lento. A pasta embutida guarda a lista em `query_hints.json`.

| Campo | O que é |
| --- | --- |
| `id` | Identificador estável (`commit`, `set`). Único no pacote. |
| `engines` | Opcional: `postgresql`, `mysql` ou os dois. Sem ele vale nos dois. |
| `match` | Expressão regular, sem diferenciar maiúsculas, aplicada ao texto normalizado da consulta (sem comentários no começo). A primeira dica que casa vale. |
| `title` | Etiqueta curta em `pt` e `en`. |
| `meaning` | Explicação em `pt` e `en`: o que a consulta quer dizer e o que olhar. |

`match` precisa compilar e os ids não se repetem; o resto segue o schema. Um pacote sem `query_hints`
continua válido e a aba só não mostra dicas.

## Conferências além do schema

`validate_package()` recusa o pacote quando:

- dois `id` se repetem, ou o `id` não começa pelo `engine` da regra;
- `versions.max` é menor que `versions.min`, ou a faixa não cobre nenhum `targets` do manifesto;
- uma condição, `finding.object` ou um texto usa coluna fora de `query.columns`;
- um texto (não `suggested_sql`) usa `{coluna:ident}`.

## Exemplo

As duas regras de exemplo do pacote embutido mostram o formato completo:
[`postgresql.tables.no_primary_key`](../../src/dbcheckup/rules/builtin/rules/postgresql.tables.no_primary_key.json)
e [`mysql.tables.no_primary_key`](../../src/dbcheckup/rules/builtin/rules/mysql.tables.no_primary_key.json).
