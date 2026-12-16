/** Busca e filtros da barra lateral do diagrama ER. Sem DOM: só regras. */
import type { SchemaRelation, SchemaTable } from "../bridge/commands";

export type TableFilter = "all" | "with_fk" | "referenced" | "no_relations";
export const TABLE_FILTERS: TableFilter[] = ["all", "with_fk", "referenced", "no_relations"];

export const tableKeyOf = (schema: string, table: string): string => `${schema}.${table}`;

export interface Connectivity {
  /** A tabela tem chave estrangeira (aponta para outra). */
  withFk: boolean;
  /** Outra tabela aponta para ela. */
  referenced: boolean;
}

/** Quem aponta para quem, por tabela. Auto-relação conta nos dois sentidos. */
export function connectivity(relations: SchemaRelation[]): Map<string, Connectivity> {
  const result = new Map<string, Connectivity>();
  const get = (key: string): Connectivity => {
    let item = result.get(key);
    if (!item) {
      item = { withFk: false, referenced: false };
      result.set(key, item);
    }
    return item;
  };
  for (const rel of relations) {
    get(tableKeyOf(rel.child_schema, rel.child_table)).withFk = true;
    get(tableKeyOf(rel.parent_schema, rel.parent_table)).referenced = true;
  }
  return result;
}

function passes(filter: TableFilter, info: Connectivity | undefined): boolean {
  switch (filter) {
    case "all":
      return true;
    case "with_fk":
      return info?.withFk === true;
    case "referenced":
      return info?.referenced === true;
    case "no_relations":
      return !info || (!info.withFk && !info.referenced);
  }
}

/**
 * Tabelas que passam pela busca e pelo filtro, na ordem em que vieram, cada uma com as colunas
 * cujo nome casou com a busca (para destacar). A busca ignora maiúsculas e acentos e casa o nome
 * da tabela ou o de alguma coluna.
 */
export function matchTables(
  tables: SchemaTable[],
  relations: SchemaRelation[],
  search: string,
  filter: TableFilter,
): Map<string, string[]> {
  const info = connectivity(relations);
  const term = normalize(search.trim());
  const result = new Map<string, string[]>();
  for (const table of tables) {
    const key = tableKeyOf(table.schema, table.name);
    if (!passes(filter, info.get(key))) continue;
    if (!term) {
      result.set(key, []);
      continue;
    }
    const columns = table.columns.filter((c) => normalize(c.name).includes(term)).map((c) => c.name);
    if (normalize(table.name).includes(term) || columns.length) result.set(key, columns);
  }
  return result;
}

/** Sem maiúsculas e sem acento, para a busca achar "cliente" em "Clientes". */
export function normalize(text: string): string {
  return text.normalize("NFD").replace(/\p{M}/gu, "").toLowerCase();
}

export interface TextPart {
  text: string;
  hit: boolean;
}

/** Divide o texto em pedaços, marcando onde o termo aparece (para destacar o termo buscado). */
export function highlightParts(text: string, search: string): TextPart[] {
  const term = normalize(search.trim());
  if (!term) return [{ text, hit: false }];
  // normalize pode mudar o tamanho (ex.: ligaturas); só destaca quando os tamanhos batem
  const flat = normalize(text);
  if (flat.length !== text.length) return [{ text, hit: false }];
  const parts: TextPart[] = [];
  let from = 0;
  for (let at = flat.indexOf(term); at !== -1; at = flat.indexOf(term, from)) {
    if (at > from) parts.push({ text: text.slice(from, at), hit: false });
    parts.push({ text: text.slice(at, at + term.length), hit: true });
    from = at + term.length;
  }
  if (from < text.length) parts.push({ text: text.slice(from), hit: false });
  return parts.length ? parts : [{ text, hit: false }];
}
