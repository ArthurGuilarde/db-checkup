-- Usuário de diagnóstico sem superusuário: vê estatísticas (pg_monitor), mas não lê
-- arquivos do servidor. Serve para testar o que o app mostra quando não pode ler o log.
CREATE ROLE dbcheckup_monitor LOGIN PASSWORD 'dbcheckup' IN ROLE pg_monitor;
GRANT CONNECT ON DATABASE shop TO dbcheckup_monitor;
