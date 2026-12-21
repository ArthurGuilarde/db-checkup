"""Texto inteiro das consultas que o MySQL só guarda cortado, guardado no SQLite local.

O servidor guarda o texto normalizado e o exemplo com valores só até o limite (1024 bytes por
padrão). Quando o app pega o texto inteiro (uma sessão executando a consulta, ou o exemplo que
veio inteiro), guarda aqui por conexão e digest, para mostrar e copiar depois, quando ninguém
estiver rodando a consulta. O texto tem os valores reais: fica só neste arquivo local.
"""

from __future__ import annotations

import datetime as dt
from collections.abc import Iterable

from dbcheckup.queries.reader import HeavyQuery, RememberedText
from dbcheckup.storage import Database

#: quantos textos guardar por conexão (os vistos há mais tempo saem primeiro)
KEEP_TEXTS = 500


def _iso(moment: dt.datetime) -> str:
    return moment.astimezone(dt.UTC).isoformat(timespec="seconds")


class FullTextStore:
    def __init__(self, database: Database, connection_id: int) -> None:
        self._db = database
        self._connection_id = connection_id

    def load(self) -> dict[str, RememberedText]:
        """Os textos guardados da conexão, por digest."""
        rows = self._db.query(
            "SELECT digest, sql_text, seen_at FROM query_full_texts WHERE connection_id = ?",
            (self._connection_id,),
        )
        return {r["digest"]: {"sql": r["sql_text"], "seen_at": r["seen_at"]} for r in rows}

    def save(self, queries: Iterable[HeavyQuery], now: dt.datetime | None = None) -> int:
        """Guarda o texto inteiro que a leitura acabou de pegar no servidor; devolve quantos."""
        seen = _iso(now or dt.datetime.now(dt.UTC))
        rows = [
            (
                self._connection_id,
                q["digest"],
                q["schema"],
                q["full_sql"],
                q["full_sql_source"],
                seen,
            )
            for q in queries
            if q.get("full_sql")
            and q["digest"]
            and q.get("full_sql_source") in ("running", "sample")
        ]
        if not rows:
            return 0
        with self._db.transaction() as conn:
            conn.executemany(
                "INSERT INTO query_full_texts "
                "(connection_id, digest, schema_name, sql_text, source, seen_at) "
                "VALUES (?, ?, ?, ?, ?, ?) "
                "ON CONFLICT (connection_id, digest) DO UPDATE SET "
                "schema_name = excluded.schema_name, sql_text = excluded.sql_text, "
                "source = excluded.source, seen_at = excluded.seen_at",
                rows,
            )
            conn.execute(
                "DELETE FROM query_full_texts WHERE connection_id = ? AND digest NOT IN ("
                "SELECT digest FROM query_full_texts WHERE connection_id = ? "
                "ORDER BY seen_at DESC LIMIT ?)",
                (self._connection_id, self._connection_id, KEEP_TEXTS),
            )
        return len(rows)
