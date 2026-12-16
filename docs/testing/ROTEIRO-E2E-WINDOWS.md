# Roteiro de teste ponta a ponta no Windows

Cobre as jornadas de uso 1 a 7 no **executável portátil** (`DB-Checkup.exe`), contra PostgreSQL 17 e MySQL 8. Rode uma vez em cada banco. Tempo estimado: 40 minutos.

## Antes de começar

- Windows sem Python instalado (é o ponto do teste). Baixe `DB-Checkup.exe` do artefato do build ou do release.
- Bancos de teste: `docker compose -f testenv/compose.yaml up -d --wait` (PostgreSQL 17 em `127.0.0.1:55432`, MySQL 8.4 em `127.0.0.1:53306`, usuário e senha `dbcheckup`, banco `shop`). Ou use seus bancos locais.
- Pasta de dados do app (para apagar entre rodadas): `%APPDATA%\DB-Checkup`.

## Parte automática (já roda no desenvolvimento)

`tests/integration/test_journeys_live.py` repete as jornadas 1 a 7 pela ponte contra os dois bancos, e `test_schema_big_live.py` cria 300 tabelas. Rode com o ambiente de teste no ar: `uv run pytest tests/integration`. O roteiro abaixo cobre o que só se vê na janela e no `.exe`.

## Roteiro manual

Marque **OK** ou **Falhou** e anote o que viu. Falha que não seja só de texto vira correção ou uma issue nova.

| # | Jornada | Passos | Esperado | Resultado |
| --- | --- | --- | --- | --- |
| 1 | Primeiro uso | Apague `%APPDATA%\DB-Checkup`. Dê dois cliques no `.exe`. | Abre sem instalar, em poucos segundos; pergunta o idioma; a escolha vale na hora e fica guardada ao reabrir. | |
| 2 | Nova conexão | Conexões > nova. Preencha o banco local, **Testar**, **Salvar**, **Conectar**. | Teste mostra a versão detectada; salvar não mostra a senha; conectar leva ao Diagnóstico e diz qual pacote de regras está em uso. Reabrir o app pede a senha só se ela não estiver no cofre. | |
| 3 | Check-up | No Diagnóstico, percorra Visão geral, Índices e tabelas, Bloqueios, Clientes, Logs. | Cada achado traz nome técnico e explicação simples, no idioma escolhido. Nenhuma aba trava nem fica vazia sem motivo. | |
| 4 | Investigar um bloqueio | Gere um bloqueio (veja `testenv/README.md`). Veja quem bloqueia quem. Tente encerrar a sessão com o modo seguro **ligado**; depois desligue o modo seguro da conexão, confira o comando e confirme. | Com o modo seguro ligado, o botão de agir fica bloqueado e explica por quê. Depois de desligar, o comando exato aparece, pede confirmação e mostra o que aconteceu no banco. | |
| 5 | Comparar | Abra **Comparativa**. Escolha uma ação, PostgreSQL 17 de um lado e MySQL 8.4 do outro. Copie um comando. | Os dois lados mostram consulta, comando e explicação. Copiar avisa "Copiado". Ação que só existe num banco avisa no outro lado. | |
| 6 | Ligar os logs de acesso | Com o modo seguro desligado, abra Logs de acesso com o log desligado. | O app explica o que significa, oferece ligar com confirmação e, depois de ligar, mostra as conexões. Volte o servidor ao estado anterior. | |
| 7 | Atualizar as regras | Baixe o pacote de regras do release. Em Regras, importe o arquivo. Depois tente importar um arquivo qualquer e o mesmo pacote de novo. | O pacote novo passa a valer (versão e data mudam). Arquivo inválido ou pacote não mais novo é recusado com mensagem clara, sem derrubar o app. | |
| 8 | Diagrama ER | Abra o Diagrama ER. Em um banco com mais de 150 tabelas, confira a faixa de aviso. | Mostra a vizinhança de uma tabela, diz "X de N" e o botão **Mostrar todas** abre tudo. | |
| 9 | Exportar relatório | Em cada aba do Diagnóstico, clique em **Exportar relatório (.md)** e escolha onde salvar; depois em **Imprimir / salvar PDF** e escolha Salvar como PDF. Repita com um usuário sem privilégio de administrador. | O `.md` e o PDF abrem e trazem conexão sem senha, versões, achados e dados da aba. Cancelar o Salvar como não grava nada. Com usuário comum, a seção "O que não foi possível ler" lista o que faltou. | |
| 10 | Executável | Feche e abra o app 3 vezes; mude o idioma; feche pela janela. | Sem processo Python solto no Gerenciador de Tarefas; sem janela de console. | |

## Registrar o resultado

Cole a tabela preenchida numa issue do repositório, com a versão do Windows, o banco usado e a versão do executável (rodapé do app).
