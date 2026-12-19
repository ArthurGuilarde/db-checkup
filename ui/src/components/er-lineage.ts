import type { SchemaRelation, SchemaTable } from "../bridge/commands";
import { tableKeyOf } from "./er-filter";

/** `references`: segue as chaves da tabela para as que ela referencia (filha → pai). `referenced`: as tabelas que a referenciam (pai → filha). */
export type LineageDirection = "references" | "referenced" | "both";
export const LINEAGE_DIRECTIONS: LineageDirection[] = ["references", "referenced", "both"];
export const MIN_LINEAGE_DEPTH = 1;
export const MAX_LINEAGE_DEPTH = 5;

export interface Lineage {
  /** Tabela de partida (distância 0) e as alcançadas, com os saltos de FK até cada uma. */
  distances: Map<string, number>;
  tables: SchemaTable[];
  /** Relações entre as tabelas alcançadas. */
  relations: SchemaRelation[];
}

export const clampDepth = (depth: number): number =>
  Math.min(MAX_LINEAGE_DEPTH, Math.max(MIN_LINEAGE_DEPTH, Number.isFinite(depth) ? Math.round(depth) : MIN_LINEAGE_DEPTH));

/**
 * Tabelas ligadas a `start` por até `depth` saltos de chave estrangeira, na direção pedida
 * (busca em largura: cada tabela fica com a menor distância, e ciclos não repetem nada).
 */
export function lineage(
  tables: SchemaTable[],
  relations: SchemaRelation[],
  start: string,
  depth: number,
  direction: LineageDirection,
): Lineage {
  const limit = clampDepth(depth);
  const next = new Map<string, string[]>();
  const link = (from: string, to: string): void => {
    const list = next.get(from);
    if (list) list.push(to);
    else next.set(from, [to]);
  };
  for (const rel of relations) {
    const child = tableKeyOf(rel.child_schema, rel.child_table);
    const parent = tableKeyOf(rel.parent_schema, rel.parent_table);
    if (direction !== "referenced") link(child, parent);
    if (direction !== "references") link(parent, child);
  }
  const distances = new Map<string, number>();
  if (tables.some((tb) => tableKeyOf(tb.schema, tb.name) === start)) {
    distances.set(start, 0);
    let edge = [start];
    for (let step = 1; step <= limit && edge.length; step += 1) {
      const found: string[] = [];
      for (const key of edge) {
        for (const other of next.get(key) ?? []) {
          if (!distances.has(other)) {
            distances.set(other, step);
            found.push(other);
          }
        }
      }
      edge = found;
    }
  }
  return {
    distances,
    tables: tables.filter((tb) => distances.has(tableKeyOf(tb.schema, tb.name))),
    relations: relations.filter(
      (rel) =>
        distances.has(tableKeyOf(rel.child_schema, rel.child_table)) &&
        distances.has(tableKeyOf(rel.parent_schema, rel.parent_table)),
    ),
  };
}
