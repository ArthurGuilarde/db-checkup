"""Escuta de tabelas: acompanha um conjunto de tabelas e grava quem toca nelas.

    from dbcheckup.listen import ListenStore, Listener, listener_manager
    store.save_set(connection_id, "Pedidos", ["shop.orders", "shop.items"])
    listener_manager().start(Listener(listen_set, opener, store, settings))

Coleta por amostragem com a conexão ligada, igual ao histórico de clientes: só há dado
do período em que o app ficou aberto. Tudo fica no SQLite local.
"""

from __future__ import annotations

from dbcheckup.listen.heavy import heavy_for_tables
from dbcheckup.listen.io import IoCounters, IoDelta, deltas, read_io
from dbcheckup.listen.listener import Listener, ListenerManager, ListenerStatus, listener_manager
from dbcheckup.listen.reading import (
    EVENT_KINDS,
    Collected,
    ListenEvent,
    Sources,
    collect,
    match_table,
    probe_sources,
    split_key,
    tables_in_sql,
    wanted_tables,
)
from dbcheckup.listen.report import build_listen_report
from dbcheckup.listen.store import (
    ActorCount,
    EventCount,
    IoTotal,
    ListenSet,
    ListenSetError,
    ListenStore,
    StoredEvent,
    StoredIo,
)
from dbcheckup.listen.timeline import (
    TimelinePoint,
    TimelineResult,
    bucket_seconds_for,
    build_timeline,
)

__all__ = [
    "EVENT_KINDS",
    "ActorCount",
    "Collected",
    "EventCount",
    "IoCounters",
    "IoDelta",
    "IoTotal",
    "ListenEvent",
    "ListenSet",
    "ListenSetError",
    "ListenStore",
    "Listener",
    "ListenerManager",
    "ListenerStatus",
    "Sources",
    "StoredEvent",
    "StoredIo",
    "TimelinePoint",
    "TimelineResult",
    "bucket_seconds_for",
    "build_listen_report",
    "build_timeline",
    "collect",
    "deltas",
    "heavy_for_tables",
    "listener_manager",
    "match_table",
    "probe_sources",
    "read_io",
    "split_key",
    "tables_in_sql",
    "wanted_tables",
]
