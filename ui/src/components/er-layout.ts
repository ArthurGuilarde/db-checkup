/** Layout automático inicial do diagrama ER: pais à esquerda, filhos à direita. */

export const CARD_WIDTH = 260;
export const HEADER_HEIGHT = 38;
export const ROW_HEIGHT = 22;
/** Colunas mostradas no cartão; o resto vira "+N colunas" (o painel mostra todas). */
export const MAX_CARD_COLUMNS = 14;
const CARD_PADDING = 6;
const COLUMN_GAP = 140;
const ROW_GAP = 36;
const GRID_GAP = 40;

export interface LayoutNode {
  key: string;
  /** Quantas colunas a tabela tem (define a altura do cartão). */
  columns: number;
}

/** [filho, pai]: o pai fica à esquerda do filho. */
export type LayoutEdge = [child: string, parent: string];

export type Point = [x: number, y: number];

/** Altura do meio da linha da coluna `index` dentro do cartão (colunas cortadas apontam para a linha "+N"). */
export function rowCenter(index: number): number {
  return HEADER_HEIGHT + Math.min(index, MAX_CARD_COLUMNS) * ROW_HEIGHT + ROW_HEIGHT / 2;
}

export function cardHeight(columns: number): number {
  const shown = Math.min(columns, MAX_CARD_COLUMNS);
  const extra = columns > MAX_CARD_COLUMNS ? 1 : 0;
  return HEADER_HEIGHT + (shown + extra) * ROW_HEIGHT + CARD_PADDING;
}

/** Profundidade de cada tabela ligada: 0 sem pais; filho = maior profundidade dos pais + 1. */
function depths(nodes: LayoutNode[], edges: LayoutEdge[]): Map<string, number> {
  const depth = new Map(nodes.map((n) => [n.key, 0]));
  // relaxamento limitado: ciclos (A→B→A) não prendem o cálculo
  for (let pass = 0; pass < nodes.length; pass++) {
    let changed = false;
    for (const [child, parent] of edges) {
      const wanted = (depth.get(parent) ?? 0) + 1;
      if (wanted > (depth.get(child) ?? 0) && wanted < nodes.length) {
        depth.set(child, wanted);
        changed = true;
      }
    }
    if (!changed) break;
  }
  return depth;
}

/**
 * Posição (canto superior esquerdo) de cada tabela. Tabelas ligadas por chave estrangeira ficam
 * em colunas por profundidade, ordenadas pela média de altura dos pais para cruzar menos linhas;
 * as sem relação ficam numa grade abaixo.
 */
export function autoLayout(nodes: LayoutNode[], edges: LayoutEdge[]): Record<string, Point> {
  const known = new Set(nodes.map((n) => n.key));
  const useful = edges.filter(([c, p]) => c !== p && known.has(c) && known.has(p));
  const linked = new Set(useful.flat());
  const byKey = new Map(nodes.map((n) => [n.key, n]));
  const depth = depths(nodes, useful);
  const parentsOf = new Map<string, string[]>();
  for (const [child, parent] of useful) parentsOf.set(child, [...(parentsOf.get(child) ?? []), parent]);

  const columns: string[][] = [];
  for (const node of [...nodes].sort((a, b) => a.key.localeCompare(b.key))) {
    if (!linked.has(node.key)) continue;
    const d = depth.get(node.key) ?? 0;
    (columns[d] ??= []).push(node.key);
  }

  const result: Record<string, Point> = {};
  const centerY = new Map<string, number>();
  let bottom = 0;
  columns.forEach((keys, index) => {
    if (!keys) return;
    const average = (key: string): number => {
      const ys = (parentsOf.get(key) ?? []).map((p) => centerY.get(p)).filter((y): y is number => y !== undefined);
      return ys.length ? ys.reduce((a, b) => a + b, 0) / ys.length : 0;
    };
    const ordered = index === 0 ? keys : [...keys].sort((a, b) => average(a) - average(b) || a.localeCompare(b));
    let y = 0;
    const x = index * (CARD_WIDTH + COLUMN_GAP);
    for (const key of ordered) {
      const height = cardHeight(byKey.get(key)?.columns ?? 0);
      result[key] = [x, y];
      centerY.set(key, y + height / 2);
      y += height + ROW_GAP;
    }
    bottom = Math.max(bottom, y);
  });

  const loose = nodes.filter((n) => !linked.has(n.key)).sort((a, b) => a.key.localeCompare(b.key));
  if (loose.length) {
    const perRow = Math.max(3, columns.filter(Boolean).length);
    const top = bottom ? bottom + GRID_GAP : 0;
    const rowHeights: number[] = [];
    loose.forEach((node, i) => {
      const row = Math.floor(i / perRow);
      rowHeights[row] = Math.max(rowHeights[row] ?? 0, cardHeight(node.columns));
    });
    loose.forEach((node, i) => {
      const row = Math.floor(i / perRow);
      const y = top + rowHeights.slice(0, row).reduce((sum, h) => sum + h + ROW_GAP, 0);
      result[node.key] = [(i % perRow) * (CARD_WIDTH + GRID_GAP), y];
    });
  }
  return result;
}
