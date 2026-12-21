"""Clientes conectados: quem está conectado agora, fazendo o quê e há quanto tempo.

Como o inventário, esta parte só descreve as sessões para a tela listar, ordenar e
filtrar. O julgamento (sessão parada com transação aberta, consulta longa) fica nas regras da
área `clients` do pacote (ADR-007); a tela liga achado e sessão pela coluna `pid`.

    from dbcheckup.clients import read_clients
    clients = read_clients(session)   # sessão somente leitura
    clients["sessions"][0]["state"]   # 'active', 'idle', 'idle_in_transaction' ou 'other'
"""

from __future__ import annotations

from dbcheckup.clients.reader import (
    MAX_SESSIONS,
    QUERY_MAX_CHARS,
    Clients,
    ClientSession,
    NotReadOnlyError,
    QueryTextLimit,
    read_clients,
)

__all__ = [
    "MAX_SESSIONS",
    "QUERY_MAX_CHARS",
    "ClientSession",
    "Clients",
    "NotReadOnlyError",
    "QueryTextLimit",
    "read_clients",
]
