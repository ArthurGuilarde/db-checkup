# DB-Checkup

**Um check-up amigável para PostgreSQL e MySQL: encontra o que está lento ou errado, explica em linguagem simples e diz o que fazer, de acordo com a versão do seu banco.**

🇺🇸 [Read in English](README.md)

O DB-Checkup é um app desktop portátil para DBAs, inclusive iniciantes. Conecte a um banco, rode os diagnósticos e, para cada achado, veja o nome técnico, uma explicação simples e uma sugestão de correção com o comando exato e links para a documentação oficial. Ele **começa só lendo**: nada muda no banco a menos que você desligue o modo seguro, naquela conexão, e confirme.

![Achados no MySQL 8.0: um índice duplicado com termo técnico, explicação simples, comando sugerido e a documentação da 8.0](docs/img/pt/achados-mysql.png)

## Baixar

Baixe a versão mais recente na [página de releases](https://github.com/ArthurGuilarde/db-checkup/releases):

- `DB-Checkup.exe`: versão portátil para Windows, sem instalador. Dois cliques e pronto.
- `dbcheckup-rules-<versão>.json`: o pacote de regras, com o SHA-256. O app já traz um embutido; importe um mais novo para atualizar as regras sem atualizar o app.

> O executável ainda não é assinado, então o Windows SmartScreen pode mostrar um aviso na primeira vez. Escolha *Mais informações* → *Executar assim mesmo*.

## O que faz

- **Diagnósticos por versão do banco.** Mais de 50 regras para PostgreSQL 15 a 19 e MySQL 8.0, 8.4, 9.7 e 26.10 em índices, tabelas, bloqueios, clientes conectados, logs de acesso e prontidão de auditoria, com um aviso de contexto dos contadores que diz há quanto tempo o servidor acumula estatísticas. Cada regra é escrita para a versão que atende, e os links de documentação apontam para essa versão.
- **Achados que um iniciante consegue usar.** Termo técnico e explicação simples lado a lado, comando sugerido (copie, ou execute direto do achado) e a documentação oficial daquela versão. Progresso por regra, tempo limite por consulta e achados agrupados deixam bancos grandes legíveis.
- **Seguro por padrão.** Toda conexão nasce em modo seguro, só leitura. Agir no banco exige desligar o modo seguro daquela conexão, conferir o comando exato e confirmar.
- **Inventário e manutenção de tabelas.** Todas as tabelas e índices com tamanho, uso recente (ativa, parada, inativa), fragmentação e idade das estatísticas, com `OPTIMIZE TABLE` / `ANALYZE TABLE` no MySQL e `VACUUM` / `ANALYZE` no PostgreSQL, mostrando o antes e o depois. Filtre por uso e exporte a lista em CSV ou xlsx.
- **Sessões com histórico.** Quem está conectado, fazendo o quê, há quanto tempo, com painel de inspeção em mestre-detalhe. Filtre por vários estados de uma vez, marque sessões e cancele as consultas ou encerre as sessões em lote, e veja a Duração em relação ao limite de tempo do próprio servidor. Um histórico de 7 dias, agrupado por cliente e fácil de ler, guarda os rollbacks e as linhas e tabelas que cada sessão travou, e dá para abrir o histórico de qualquer usuário do banco, mesmo sem sessão aberta agora, com o IP e o programa de onde veio cada sessão. Consultas longas vêm inteiras para copiar; quando o próprio servidor só guarda o começo, o app avisa e diz qual parâmetro aumentar.
- **Bloqueios.** Quem bloqueia quem, em qual objeto e desde quando, e as transações abertas que já seguram locks antes de alguém ficar esperando.
- **Servidor e usuários.** Limites de sessão e de conexões com o pico, atividade dos usuários nos últimos dois meses e mudança de limites como ação confirmada.
- **Consultas mais pesadas.** Top N geral, de um banco ou schema inteiro ou de uma tabela, com snapshots locais para comparar dois momentos.
- **Acompanhar consulta.** Marque uma consulta, em Consultas ou numa sessão, e o app guarda cada execução dela (duração, linhas lidas e linhas travadas) enquanto está aberto. Quando você muda a consulta, ele compara a versão anterior com a atual: quantas vezes ficou mais rápida ou mais lenta e a variação das linhas lidas e travadas, num gráfico de cada execução com uma cor por versão, mais o trecho do texto que mudou. As execuções que o app não viu uma a uma entram como lote, com a média. Funciona no PostgreSQL e no MySQL, sem instalar nada no servidor.
- **Logs de acesso.** Quem conectou, de onde, com qual programa, e as tentativas recusadas (PostgreSQL em stderr, csvlog e jsonlog).
- **Editor SQL.** Rode consultas por conexão, veja há quanto tempo a atual está rodando e pare quando quiser, defina o seu tempo limite (ou nenhum) e edite resultados direto na grade, com prévia do SQL antes de gravar (`Ctrl+S`).
- **Diagrama ER.** Notação pé de galinha lida do esquema real. Ele abre em branco com a árvore banco > schema > tabela à vista e só lê o banco no Atualizar, com as tabelas que você marcou. Depois busque, filtre, inspecione e siga a linhagem: mude os Saltos ou a Direção e o diagrama se redesenha sozinho com as tabelas a até N saltos de chave estrangeira de qualquer tabela, para os pais, para os filhos ou nos dois sentidos. A Inspeção da tabela mostra uma amostra das linhas e deixa mudar tipo, nulo e padrão das colunas ou criar índices: o app monta o SQL, diz se cada comando trava a tabela, copia ou pode perder dados, e confere tudo de novo antes de executar.
- **Usuários e Acessos.** Uma aba com todas as contas: se cada uma pode entrar, se está em uso, os grupos e a senha, com filtros. Usuários e Grupos em subabas lado a lado, com as permissões de cada usuário e de onde vêm (direta, herdada de um grupo, herança desligada). No painel de inspeção, o que o usuário ou o grupo já tem fica separado da área de conceder e revogar. Crie, inative, reative e remova usuários, um a um ou vários de uma vez, redefina a senha e a validade, crie grupos, conceda ou revogue por banco, schema ou várias tabelas de uma vez (com permissões padrão para objetos novos), reconcilie as permissões de um grupo no PostgreSQL e clone as permissões de um usuário ou grupo para outro, numa prévia única com todos os GRANTs e REVOKEs. Toda mudança é uma ação confirmada com o comando exato; senhas nunca são guardadas.
- **Escuta de tabelas.** Escolha um conjunto de tabelas e o app grava, enquanto está aberto, quem as usa, quem segura locks e quem espera, com o I/O por tabela, as consultas mais pesadas que as tocam, uma linha do tempo e o relatório do período. Tudo fica no seu computador.
- **Auditoria.** Prontidão: o quanto cada banco consegue responder quem, quando, de onde, o quê e com qual resultado (as cinco perguntas por trás do art. 37 da LGPD), e o que falta. Implantação guiada: a tabela de trilha e os triggers como ação confirmada, com passo a passo para o que exige reinício do servidor. Rastro: busque quem fez o quê, com o antes e o depois de cada mudança.
- **Comparativa.** A mesma ação lado a lado entre bancos e versões: a consulta, o comando sugerido e a explicação.
- **Histórico de ações.** Toda ação que o app rodou num banco, com o comando exato, o resultado e a duração; senhas nunca aparecem.
- **Saber o que o usuário do banco pode fazer.** Ao criar a conexão, o app mostra as permissões recomendadas por categoria (Leitura, Monitoramento, Operação, Administração), com um script de exemplo para cada uma, e confere os privilégios ao conectar. As partes do app que o usuário não pode usar ficam apagadas, com o motivo.
- **Configurações e relatórios.** Limites ajustáveis, globais ou por conexão; exporte qualquer aba do diagnóstico em Markdown ou PDF e qualquer grade em CSV ou xlsx, com o módulo e a tabela escritos no arquivo.
- **Interface padronizada.** A mesma grade em todas as telas (ordenar, mover, redimensionar e escolher colunas, paginar), o mesmo indicador de carregamento, botão de copiar em todo bloco de SQL, painel de inspeção com largura ajustável e cada tela guardando o seu estado enquanto o app está aberto. Grades, painel de inspeção e Comparativa se ajustam ao espaço que sobra, não à largura da janela. Os diálogos são nativos (o Tab não sai deles, o Esc fecha), menus e abas funcionam com o teclado (setas, Home e End), as dicas também chegam ao teclado e a seleção de linha é anunciada para o leitor de tela.
- **Continua trabalhando enquanto você trabalha.** A conexão ligada se mantém viva quando está parada e reconecta sozinha se o servidor ou a rede a derrubar. Ações longas podem ser minimizadas para uma bandeja no canto da tela, e o resultado abre quando você pedir.
- Interface em **português e inglês**, menu lateral recolhível, modo janela ou tela cheia.
- **Senhas no cofre do sistema operacional**, nunca em arquivo.

## Telas

Todos os prints são do DB-Checkup v1.4.0, rodando contra os bancos de teste que acompanham o projeto (PostgreSQL e MySQL 8.0 com os cenários de carga), nunca dados reais. A interface aparece em português; a série em inglês está em [`docs/img/en/`](docs/img/en/) e no [README em inglês](README.md).

![Achados no MySQL 8.0: um índice duplicado com termo técnico, explicação simples, comando sugerido e a documentação da 8.0](docs/img/pt/achados-mysql.png)

![Achados no PostgreSQL: tabelas sem chave primária, com a correção e a documentação da versão](docs/img/pt/achados-pg.png)

![Inventário no MySQL 8.0: tamanho, uso recente, espaço livre, idade das estatísticas, filtro por uso e exportação CSV / xlsx](docs/img/pt/inventario-mysql.png)

![Consultas mais pesadas no PostgreSQL, por tempo total, com snapshots e o botão Acompanhar em cada consulta](docs/img/pt/consultas-pg.png)

![Consultas mais pesadas no MySQL 8.0 filtradas por um banco inteiro, com a nota que explica o que entra no filtro](docs/img/pt/consultas-schema-mysql.png)

![Acompanhar consulta no MySQL 8.0: a versão atual, uma anterior como linha de base e como reconhecer as próximas execuções](docs/img/pt/acompanhar-dialogo-mysql.png)

![Aba Acompanhar no MySQL 8.0: versão anterior e atual lado a lado, quantas vezes ficou mais rápida e o gráfico de cada execução com uma cor por versão](docs/img/pt/acompanhar-mysql.png)

![Cadeia de bloqueio no PostgreSQL: quem bloqueia, quem espera e o achado que explica](docs/img/pt/bloqueios-pg.png)

![Sessões no PostgreSQL: vários estados de uma vez, cancelar ou encerrar em lote, a coluna de problemas e as sessões paradas em transação](docs/img/pt/sessoes-pg.png)

![Histórico de sessões de um usuário do banco, com o IP de onde veio cada sessão: linha do tempo colorida pelo pior estado e os pontos mais recentes com a consulta que rodava](docs/img/pt/historico-sessoes-usuario-pg.png)

![Logs de acesso no PostgreSQL: conexões e tentativas recusadas](docs/img/pt/logs-de-acesso-pg.png)

![Servidor no PostgreSQL: limite de conexões, pico e limites de tempo com o que cada um significa](docs/img/pt/servidor-pg.png)

![Servidor no MySQL 8.0: conexões, pico e timeouts](docs/img/pt/servidor-mysql.png)

![Usuários e Acessos no PostgreSQL: cada conta numa linha, com estado, atividade, grupos, senha e filtros](docs/img/pt/usuarios-pg.png)

![Usuários e Acessos no PostgreSQL: um usuário na Inspeção, com as ações e as permissões herdadas de um grupo](docs/img/pt/acessos-usuario-pg.png)

![Conceder em várias tabelas de uma vez no PostgreSQL: a árvore de schemas e tabelas, com um schema inteiro e mais quatro tabelas marcadas](docs/img/pt/conceder-tabelas-pg.png)

![Grupos no PostgreSQL: as permissões de um grupo por schema, com a tabela que o grupo não consegue ler](docs/img/pt/acessos-grupo-pg.png)

![Reconciliar no PostgreSQL: os objetos sem a permissão que o modelo espera, cada um corrigido com um comando confirmado](docs/img/pt/acessos-reconciliar-pg.png)

![Vários usuários de uma vez no MySQL 8.0: quatro contas marcadas e as ações que valem para todas](docs/img/pt/usuarios-em-lote-mysql.png)

![Escuta de tabelas no PostgreSQL: linha do tempo de acessos, locks e esperas, e o que foi gravado do conjunto de tabelas](docs/img/pt/escuta-pg.png)

![Escuta de tabelas no MySQL 8.0: sessões que usam e travam as tabelas, com metadata locks](docs/img/pt/escuta-mysql.png)

![Prontidão de auditoria no PostgreSQL: quem, quando, de onde, o quê e com qual resultado, e o que ainda falta](docs/img/pt/auditoria-prontidao-pg.png)

![Implantação guiada da auditoria no MySQL 8.0: os comandos exatos que o app pode aplicar, como ação confirmada](docs/img/pt/auditoria-implantacao-mysql.png)

![Rastro de auditoria no PostgreSQL: quem mudou o quê, quando e de onde, com o antes e o depois de uma mudança](docs/img/pt/auditoria-rastro-pg.png)

![Diagrama ER em notação pé de galinha, com a árvore banco > schema > tabela para escolher o que carregar](docs/img/pt/diagrama-er.png)

![Linhagem do Diagrama ER: tabelas a até dois saltos de chave estrangeira de order_items, com a distância em cada tabela](docs/img/pt/diagrama-er-linhagem.png)

![Inspeção do Diagrama ER no PostgreSQL: a aba Dados com uma amostra das linhas da tabela e os botões para alterar a tabela ou criar um índice](docs/img/pt/er-dados-pg.png)

![Alterar tabela pelo Diagrama ER no MySQL 8.0: o tipo novo da coluna, o SQL montado pelo app e o aviso de que trava gravações](docs/img/pt/er-alterar-tabela-mysql.png)

![Criar índice pelo Diagrama ER no PostgreSQL sem travar gravações, com o aviso de índice parecido](docs/img/pt/er-criar-indice-pg.png)

![Editor SQL no PostgreSQL com o resultado na grade](docs/img/pt/editor-sql-pg.png)

![Editor SQL no PostgreSQL com uma consulta longa rodando: o tempo decorrido e o botão Parar](docs/img/pt/editor-consulta-longa-pg.png)

![A mesma consulta minimizada na bandeja do canto enquanto outra aba está em uso](docs/img/pt/bandeja-pg.png)

![Comparativa: a mesma ação no PostgreSQL e no MySQL 8.0, lado a lado](docs/img/pt/comparativa.png)

![Nova conexão no PostgreSQL: as permissões recomendadas por categoria, cada uma com um script de exemplo](docs/img/pt/nova-conexao-pg.png)

![Histórico de ações: toda intervenção com o comando exato, o resultado e a duração](docs/img/pt/historico-de-acoes.png)

![Configurações: limites do diagnóstico, globais ou por conexão](docs/img/pt/configuracoes.png)

## Bancos e versões suportados

| Banco | Versão | Situação |
| --- | --- | --- |
| PostgreSQL | 15, 16, 17, 18, 19 | Suportado |
| MySQL | 8.0, 8.4 (LTS), 9.7 (LTS), 26.10 (Innovation atual) | Suportado |

Cada versão tem regras próprias e foi testada num servidor real. Outras versões (PostgreSQL 14, Innovation do MySQL de 9.0 a 9.6 e 26.7) ainda conectam, usam as regras da versão mais próxima e mostram um aviso. MariaDB e serviços gerenciados na nuvem estão nos planos. O suporte por versão vem do pacote de regras: o app lê a versão do servidor e escolhe o conjunto de regras mais próximo. Hoje ele conecta a servidores acessíveis a partir do seu computador (ainda sem túnel SSH nem opções de SSL).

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
