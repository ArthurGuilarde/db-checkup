import type { SchemaRelation, SchemaTable } from "../bridge/commands";
import { tableKeyOf } from "./er-filter";

/** Acima disso o diagrama abre só com a vizinhança de uma tabela (decisão a confirmar). */
export const LARGE_SCHEMA_TABLES = 150;

export interface ErScope {
  tables: SchemaTable[];
  relations: SchemaRelation[];
}

export const isLargeSchema = (tableCount: number): boolean => tableCount > LARGE_SCHEMA_TABLES;

/** Tabela com mais relações: o ponto de partida quando o usuário ainda não escolheu nenhuma. */
export function mostConnected(tables: SchemaTable[], relations: SchemaRelation[]): string | null {
  const counts = new Map<string, number>();
  for (const rel of relations) {
    for (const key of [
      tableKeyOf(rel.child_schema, rel.child_table),
      tableKeyOf(rel.parent_schema, rel.parent_table),
    ]) {
      counts.set(key, (counts.get(key) ?? 0) + 1);
    }
  }
  let best: string | null = null;
  let bestCount = -1;
  for (const table of tables) {
    const key = tableKeyOf(table.schema, table.name);
    const count = counts.get(key) ?? 0;
    if (count > bestCount) {
      best = key;
      bestCount = count;
    }
  }
  return best;
}

/** A tabela e as ligadas a ela por chave estrangeira (até `depth` saltos), com as relações entre elas. */
export function neighborhood(
  tables: SchemaTable[],
  relations: SchemaRelation[],
  focus: string,
  depth = 1,
): ErScope {
  const keep = new Set<string>([focus]);
  for (let step = 0; step < depth; step += 1) {
    const next = new Set(keep);
    for (const rel of relations) {
      const child = tableKeyOf(rel.child_schema, rel.child_table);
      const parent = tableKeyOf(rel.parent_schema, rel.parent_table);
      if (keep.has(child)) next.add(parent);
      if (keep.has(parent)) next.add(child);
    }
    for (const key of next) keep.add(key);
  }
  return {
    tables: tables.filter((tb) => keep.has(tableKeyOf(tb.schema, tb.name))),
    relations: relations.filter(
      (rel) =>
        keep.has(tableKeyOf(rel.child_schema, rel.child_table)) &&
        keep.has(tableKeyOf(rel.parent_schema, rel.parent_table)),
    ),
  };
}
