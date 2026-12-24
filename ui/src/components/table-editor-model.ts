/** O que a pessoa mudou no editor de tabela e o que vai para o Python (`Changes`). */
import type { DesignChanges, TableDesign } from "../bridge/commands";

export const INDEX_NAME_MAX = 63;

export interface ColumnDraft {
  type: string;
  nullable: boolean;
  /** Texto do campo; vazio = sem padrão. */
  defaultText: string;
}

export interface IndexDraft {
  columns: { name: string; desc: boolean }[];
  name: string;
  /** A pessoa editou o nome: o app para de sugerir. */
  named: boolean;
  unique: boolean;
  concurrently: boolean;
}

export interface Draft {
  columns: Map<string, ColumnDraft>;
  indexes: IndexDraft[];
}

export function createDraft(design: TableDesign): Draft {
  return {
    columns: new Map(design.columns.map((c) => [c.name, { type: c.type, nullable: c.nullable, defaultText: c.default ?? "" }])),
    indexes: [],
  };
}

export function suggestedIndexName(table: string, columns: string[]): string {
  return ["idx", table, ...columns].join("_").slice(0, INDEX_NAME_MAX);
}

export function createIndexDraft(table: string): IndexDraft {
  return { columns: [], name: suggestedIndexName(table, []), named: false, unique: false, concurrently: true };
}

/** Índice aberto e ainda sem nada: não é mudança nem vai para o plano. */
export function isPristine(index: IndexDraft): boolean {
  return !index.columns.length && !index.named && !index.unique;
}

export function toChanges(design: TableDesign, draft: Draft, lockWait: number): DesignChanges {
  const columns: DesignChanges["columns"] = [];
  for (const original of design.columns) {
    const now = draft.columns.get(original.name);
    if (!now) continue;
    const change: DesignChanges["columns"][number] = { name: original.name };
    const type = now.type.trim();
    if (type !== original.type) change.type = type;
    if (now.nullable !== original.nullable) change.nullable = now.nullable;
    const value = now.defaultText.trim() === "" ? null : now.defaultText.trim();
    if (value !== original.default) change.default = value;
    if (Object.keys(change).length > 1) columns.push(change);
  }
  const indexes = draft.indexes
    .filter((index) => !isPristine(index))
    .map((index) => ({
      name: index.name.trim(),
      columns: index.columns.map((c) => ({ ...c })),
      unique: index.unique,
      concurrently: design.engine === "postgresql" && index.concurrently,
    }));
  return { columns, indexes, lock_wait_s: lockWait };
}

export const changeCount = (changes: DesignChanges): number => changes.columns.length + changes.indexes.length;
