# DB-Checkup

**Um check-up amigável para PostgreSQL e MySQL: encontra o que está lento ou errado, explica em linguagem simples e diz o que fazer, de acordo com a versão do seu banco.**

🇺🇸 [Read in English](README.md)

O DB-Checkup é um app desktop portátil para DBAs, inclusive iniciantes. Conecte a um banco, rode os diagnósticos e, para cada achado, veja o nome técnico, uma explicação simples e uma sugestão de correção com o comando exato e links para a documentação oficial. Ele **começa só lendo**: nada muda no banco a menos que você desligue o modo seguro, naquela conexão, e confirme.

![Um diagnóstico no MySQL 8.4: achados com termo técnico e explicação simples](docs/img/diagnostico-mysql.png)

## Baixar

Baixe a versão mais recente na [página de releases](https://github.com/ArthurGuilarde/db-checkup/releases):

- `DB-Checkup.exe`: versão portátil para Windows, sem instalador. Dois cliques e pronto.
- `dbcheckup-rules-<versão>.json`: o pacote de regras, com o SHA-256. O app já traz um embutido; importe um mais novo para atualizar as regras sem atualizar o app.

> O executável ainda não é assinado, então o Windows SmartScreen pode mostrar um aviso na primeira vez. Escolha *Mais informações* → *Executar assim mesmo*.

## O que faz

- **Diagnósticos por versão do banco.** 24 regras para PostgreSQL 17 e MySQL 8.4 em cinco áreas: índices, tabelas, bloqueios, clientes conectados e logs de acesso. Cada regra é escrita para a versão que atende.
- **Achados que um iniciante consegue usar.** Termo técnico e explicação simples lado a lado, comando sugerido (copie, ou execute direto do achado) e a documentação oficial daquela versão.
- **Seguro por padrão.** Toda conexão nasce em modo seguro, só leitura. Agir no banco exige desligar o modo seguro daquela conexão, conferir o comando exato e confirmar.
- **Clientes conectados com histórico.** Quem está conectado, fazendo o quê, há quanto tempo, e um histórico de 7 dias com leitura a cada 30 s enquanto o app está aberto.
- **Cadeias de bloqueio.** Quem bloqueia quem, em qual objeto e desde quando.
- **Editor SQL.** Rode consultas por conexão e edite resultados direto na grade, com prévia do SQL antes de gravar (`Ctrl+S`).
- **Diagrama ER.** Notação pé de galinha lida do esquema real, com busca, filtros, painel de inspeção e modo de vizinhança para bancos com centenas de tabelas.
- **Comparativa.** A mesma ação lado a lado entre bancos e versões: a consulta, o comando sugerido e a explicação.
- **Relatórios.** Exporte qualquer aba do diagnóstico em Markdown ou PDF.
- Interface em **português e inglês**.
- **Senhas no cofre do sistema**, nunca em arquivo.

![Diagrama ER em pé de galinha, com busca, filtros e painel de inspeção](docs/img/diagrama-er.png)

![Comparativa: a mesma ação no PostgreSQL 17 e no MySQL 8.4, lado a lado](docs/img/comparativa.png)

![Cadeia de bloqueio no PostgreSQL 17: quem bloqueia, quem espera e o achado que explica](docs/img/bloqueios-pg.png)

![Clientes conectados com coluna de problemas, histórico e filtros](docs/img/clientes-pg.png)

![Logs de acesso no PostgreSQL 17: quem conectou, de onde e com qual programa](docs/img/logs-de-acesso-pg.png)

![Achado no MySQL 8.4, interface em inglês](docs/img/diagnostico-achado-mysql-en.png)

## Bancos e versões suportados

| Banco | Versão | Situação |
| --- | --- | --- |
| PostgreSQL | 17 | Suportado |
| MySQL | 8.4 | Suportado |

Outras versões, MariaDB e serviços gerenciados na nuvem estão nos planos. O suporte por versão vem do pacote de regras: o app lê a versão do servidor e escolhe o conjunto de regras mais próximo. Hoje ele conecta a servidores acessíveis a partir do seu computador (ainda sem túnel SSH nem opções de SSL).

## Guia de uso

[Português](docs/guia/GUIA-pt.md) · [English](docs/guia/GUIA-en.md)

## Rodar do código

Requer [uv](https://docs.astral.sh/uv/) (ele baixa o Python 3.12 se faltar) e Node 22.

```bash
# 1. Compilar a interface para src/dbcheckup/web/
cd ui && npm ci && npm run build && cd ..

# 2. Criar a venv e rodar o app
uv sync
uv run dbcheckup

# Lint, tipos e testes
uv run python scripts/check.py

# Executável portátil (gera dist/DB-Checkup.exe, no Windows)
uv run --group build python scripts/build_exe.py
```

Feito com Python 3.12, pywebview, psycopg 3 e PyMySQL; a interface é TypeScript com Vite e CodeMirror 6. Os dados do app ficam num arquivo SQLite local.

## Licença

Copyright (C) 2026 Arthur Guilarde. O DB-Checkup é software livre sob a [GNU General Public License v3.0 ou posterior](LICENSE): você pode usar, estudar, modificar e compartilhar, e qualquer derivado distribuído deve continuar sob a mesma licença, com o código-fonte disponível.
