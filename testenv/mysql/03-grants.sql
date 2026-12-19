-- O usuário de teste lê as tabelas de diagnóstico (performance_schema e sys) e vê todas as sessões.
GRANT PROCESS ON *.* TO 'dbcheckup'@'%';
GRANT SELECT ON performance_schema.* TO 'dbcheckup'@'%';
GRANT SELECT, EXECUTE ON sys.* TO 'dbcheckup'@'%';
-- tamanho de cada índice (tela de índices e tabelas); sem isso a tela mostra os índices sem o tamanho
GRANT SELECT ON mysql.innodb_index_stats TO 'dbcheckup'@'%';
-- data das estatísticas de cada tabela; sem isso a tela segue sem a coluna e avisa
GRANT SELECT ON mysql.innodb_table_stats TO 'dbcheckup'@'%';
-- logs de acesso: lê o general log quando ele está ligado com log_output=TABLE
GRANT SELECT ON mysql.general_log TO 'dbcheckup'@'%';
-- implantação e consulta da auditoria: cria e apaga o schema da trilha e os triggers
GRANT ALL ON dbcheckup_audit.* TO 'dbcheckup'@'%';
FLUSH PRIVILEGES;
