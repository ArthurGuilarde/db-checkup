"""I/O por tabela da escuta: leituras e escritas como diferença entre leituras.

Os contadores do servidor são acumulados desde o último reset; a escuta guarda só quanto cada
tabela do conjunto cresceu entre uma leitura e a seguinte, então a linha do tempo mostra quando
houve movimento. Contador que diminuiu (reset das estatísticas ou reinício) recomeça do zero.
"""

from __future__ import annotations

from typing import NamedTuple, TypedDict

from dbcheckup.dbaccess import Session
from dbcheckup.listen.reading import match_table, table_key, wanted_tables


class IoCounters(NamedTuple):
    """Acumulado de uma tabela: linhas lidas, linhas escritas e blocos lidos do disco."""

    reads: int
    writes: int
    #: PostgreSQL: blocos lidos do disco (pg_statio); MySQL não informa e fica 0
    disk_reads: int


class IoDelta(TypedDict):
    table: str
    reads: int
    writes: int
    disk_reads: int


# leituras = linhas devolvidas por varredura e por índice; escritas = inseridas, alteradas, apagadas
_PG_IO = """
SELECT s.schemaname, s.relname,
       coalesce(s.seq_tup_read, 0) + coalesce(s.idx_tup_fetch, 0),
       coalesce(s.n_tup_ins, 0) + coalesce(s.n_tup_upd, 0) + coalesce(s.n_tup_del, 0),
       coalesce(io.heap_blks_read, 0) + coalesce(io.idx_blks_read, 0)
FROM pg_stat_user_tables s
LEFT JOIN pg_statio_user_tables io ON io.relid = s.relid
"""

_MY_IO = """
SELECT OBJECT_SCHEMA, OBJECT_NAME, COUNT_READ, COUNT_WRITE, 0
FROM performance_schema.table_io_waits_summary_by_table
WHERE OBJECT_TYPE = 'TABLE'
  AND OBJECT_SCHEMA NOT IN ('mysql', 'performance_schema', 'information_schema', 'sys')
"""


def read_io(session: Session, tables: list[str]) -> dict[str, IoCounters]:
    """Os contadores acumulados das tabelas do conjunto, por "schema.tabela".

    Levanta `DbAccessError` se o servidor não deixa ler (a escuta avisa e segue sem I/O).
    """
    wanted = wanted_tables(tables)
    sql = _PG_IO if session.server_version.engine == "postgresql" else _MY_IO
    found: dict[str, IoCounters] = {}
    for schema, name, reads, writes, disk in session.fetch_all(sql):
        key = match_table(wanted, str(schema), str(name))
        if key is None:
            continue
        # a tabela vem de um schema do conjunto; sem schema no conjunto, usa o que o banco disse
        found[key if "." in key else table_key(str(schema), str(name))] = IoCounters(
            int(reads or 0), int(writes or 0), int(disk or 0)
        )
    return found


def deltas(before: dict[str, IoCounters] | None, after: dict[str, IoCounters]) -> list[IoDelta]:
    """Quanto cada tabela cresceu desde a leitura anterior; sem leitura anterior não há diferença.

    Tabelas sem movimento ficam de fora. Se um contador diminuiu, o servidor foi reiniciado ou as
    estatísticas zeradas: o valor atual é o que andou desde então.
    """
    if before is None:
        return []
    out: list[IoDelta] = []
    for table, now in after.items():
        prev = before.get(table)
        if prev is None:
            continue
        parts = [a - b if a >= b else a for a, b in zip(now, prev, strict=True)]
        if any(parts):
            out.append(
                {"table": table, "reads": parts[0], "writes": parts[1], "disk_reads": parts[2]}
            )
    return out
