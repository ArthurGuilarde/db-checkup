# Guia de uso do DB-Checkup

> English: [GUIA-en.md](GUIA-en.md)

O DB-Checkup mostra, em linguagem simples, o que há de errado ou de lento no seu PostgreSQL (15 a 19) ou MySQL (8.0, 8.4, 9.7 ou 26.10). Ele roda no seu computador, sem instalar, e **começa só lendo**: nada muda no banco enquanto o modo seguro estiver ligado.

## 1. Abrir e escolher o idioma

Baixe `DB-Checkup.exe` na [página de releases](https://github.com/ArthurGuilarde/db-checkup/releases) e dê dois cliques. Na primeira vez o app pergunta o idioma (português ou inglês). Dá para trocar a qualquer hora no canto superior direito.

## 2. Conectar a um banco

1. Em **Conexões**, crie uma conexão: nome, banco (PostgreSQL ou MySQL), endereço, porta, usuário e senha. No PostgreSQL, informe também o banco.
2. Clique em **Testar**: o app mostra a versão detectada e qual parte do pacote de regras vai usar.
3. **Salvar**. A senha vai para o cofre do sistema (Windows), nunca para um arquivo do app.
4. **Conectar**: a conexão fica ligada enquanto o app estiver aberto e leva direto ao Diagnóstico.

## 3. Diagnósticos

Em **Diagnósticos**, as abas mostram os achados por área: visão geral, índices e tabelas, bloqueios, clientes conectados e logs de acesso. Cada achado traz o **nome técnico** e uma **explicação simples** lado a lado, mais uma sugestão do que fazer vinda das regras.

- **Clientes:** quem está conectado, com o histórico dos últimos 7 dias (uma leitura a cada 30 s com o app aberto).
- **Bloqueios:** quem bloqueia quem.
- **Índices e tabelas:** índices duplicados, redundantes ou sem uso, e tabelas sem chave primária.

## 4. Modo seguro

Toda conexão nasce com o **modo seguro ligado**: o app só lê, e botões que alteram o banco ficam bloqueados. Para agir (encerrar uma sessão, apagar um índice, ligar logs), desligue o modo seguro **daquela conexão**, confirme, confira o comando exato que vai rodar e confirme de novo. Depois o app mostra o que aconteceu no banco.

## 5. Editor SQL

Em **Editor SQL**, escreva e rode comandos na conexão escolhida. `Ctrl+Enter` roda a seleção ou o comando sob o cursor. O texto fica guardado por conexão. Com o modo seguro ligado o editor só lê. Com ele desligado, comandos que alteram o banco pedem confirmação antes. Resultados de uma tabela podem ser editados na própria grade, com prévia do SQL antes de gravar (`Ctrl+S`).

## 6. Diagrama ER

**Diagrama ER** desenha as tabelas e as relações lidas do banco, em notação pé de galinha. Arraste, dê zoom e use a barra lateral para buscar tabelas e colunas. Em bancos com mais de 150 tabelas, o diagrama abre só com a vizinhança de uma tabela (e avisa quantas aparecem de quantas); escolha outra tabela na lista ou clique em **Mostrar todas**.

## 7. Comparativa

**Comparativa** mostra a mesma ação lado a lado em dois bancos ou versões (por exemplo, "sessão parada com transação aberta" no PostgreSQL 17 e no MySQL 8.4): a consulta, o comando sugerido e a explicação. Cada comando tem botão **Copiar**.

## 8. Atualizar as regras

As regras ficam num **pacote** separado do app, com versão própria (o app traz um embutido).

1. Baixe o arquivo `dbcheckup-rules-<versão>.json` e o SHA-256 publicado ao lado dele, na página de releases.
2. Em **Diagnósticos**, painel **Pacote de regras**, clique em **Importar pacote…** e escolha o arquivo.
3. Confira que o SHA-256 mostrado é igual ao publicado.

O app só aceita um pacote **mais novo** que o em uso e recusa arquivos inválidos sem mudar nada.

## 9. Exportar um relatório

Cada aba do **Diagnóstico** tem os botões **Exportar relatório (.md)** e **Imprimir / salvar PDF**. O relatório é só da aba aberta (não existe um relatório de tudo) e traz a data e hora, a conexão (sem senha), as versões do banco e do pacote de regras, os achados com explicação e comando sugerido, e os dados da aba.

- **.md:** abre o "Salvar como" do sistema; escolha a pasta e o nome.
- **PDF:** abre a janela de impressão; escolha **Salvar como PDF**.
- **Sem ser administrador:** o relatório traz só o que o seu usuário conseguiu ler e uma seção **O que não foi possível ler** diz o que ficou de fora. Dá para levar esse documento a quem administra o servidor.

## Problemas comuns

- **Senha pedida de novo:** o cofre do sistema não estava disponível; o app pede a senha a cada conexão.
- **Diagnóstico vazio no PostgreSQL:** informe o banco na conexão.
- **Falta de permissão:** alguns achados precisam de um usuário que leia as tabelas de estatísticas; o app avisa qual.
