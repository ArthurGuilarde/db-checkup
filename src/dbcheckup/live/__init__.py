"""Conexões ligadas enquanto o app está aberto.

Depois do Conectar, a conexão fica **ligada** neste processo: a senha digitada fica só na memória
(nunca no SQLite, em arquivo ou no log) e uma sessão somente leitura fica aberta para as abas do
Diagnóstico. Assim nenhuma aba pede a senha de novo.

- Desconectar (`close`) apaga a senha da memória e fecha a sessão.
- Fechar o app perde tudo: ao abrir de novo, nenhuma conexão começa ligada.
- Se o banco derrubar a sessão (pg_terminate_backend, KILL, servidor reiniciado), a próxima
  leitura levanta `DbAccessError(CONNECTION_LOST)`: a conexão é desligada e a queda fica anotada
  em `dropped(id)` até o próximo Conectar.
"""

from __future__ import annotations

from dbcheckup.live.registry import (
    LiveConnection,
    LiveConnections,
    SessionOpener,
    live_connections,
)

__all__ = ["LiveConnection", "LiveConnections", "SessionOpener", "live_connections"]
