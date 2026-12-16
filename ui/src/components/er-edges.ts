/** Geometria das relações do diagrama ER em notação pé de galinha. Sem DOM: só números. */
import { CARD_WIDTH } from "./er-layout";

/**
 * Ponta da relação, vista do lado de quem lê:
 * - `one`: um e só um (barra dupla), o lado pai de uma chave obrigatória;
 * - `zero-one`: zero ou um (círculo e barra), o pai de uma chave que aceita nulo, ou o filho
 *   quando a chave é única (um para um);
 * - `zero-many`: zero ou muitos (pé de galinha e círculo), o lado filho comum.
 */
export type EndKind = "one" | "zero-one" | "zero-many";

/** `out` é a direção em que a linha sai do cartão: +1 para a direita, -1 para a esquerda. */
export interface Anchor {
  x: number;
  y: number;
  out: 1 | -1;
}

export interface Box {
  x: number;
  y: number;
  /** Altura do meio da linha da coluna da chave, dentro do cartão. */
  rowY: number;
}

export interface Route {
  start: Anchor;
  end: Anchor;
  /** Caminho SVG (curva de Bézier) do filho ao pai. */
  d: string;
}

const SIDE_GAP = 30;
const MIN_REACH = 50;
const MAX_REACH = 220;
const BAR = 6;
const CIRCLE_RADIUS = 4.5;

/** Caminho entre o cartão filho (quem tem a chave estrangeira) e o pai, saindo pelos lados que se veem. */
export function route(child: Box, parent: Box, same: boolean): Route {
  const y1 = child.y + child.rowY;
  const y2 = parent.y + parent.rowY;
  let start: Anchor;
  let end: Anchor;
  if (same) {
    start = { x: child.x + CARD_WIDTH, y: y1, out: 1 };
    end = { x: parent.x + CARD_WIDTH, y: y2, out: 1 };
  } else if (child.x + CARD_WIDTH + SIDE_GAP <= parent.x) {
    start = { x: child.x + CARD_WIDTH, y: y1, out: 1 };
    end = { x: parent.x, y: y2, out: -1 };
  } else if (parent.x + CARD_WIDTH + SIDE_GAP <= child.x) {
    start = { x: child.x, y: y1, out: -1 };
    end = { x: parent.x + CARD_WIDTH, y: y2, out: 1 };
  } else {
    // um sobre o outro: sai pela esquerda dos dois
    start = { x: child.x, y: y1, out: -1 };
    end = { x: parent.x, y: y2, out: -1 };
  }
  const reach = Math.min(MAX_REACH, Math.max(MIN_REACH, Math.abs(end.x - start.x) / 2));
  const c1 = start.x + start.out * reach;
  const c2 = end.x + end.out * reach;
  const d = `M ${start.x} ${start.y} C ${c1} ${start.y}, ${c2} ${end.y}, ${end.x} ${end.y}`;
  return { start, end, d };
}

export interface EndShape {
  /** Traços (barras ou pé de galinha), num só caminho SVG. */
  d: string;
  circle: { cx: number; cy: number; r: number } | null;
}

/** Desenho da ponta: barras, pé de galinha e círculo, a partir do ponto em que a linha toca o cartão. */
export function endShape(anchor: Anchor, kind: EndKind): EndShape {
  const { x, y, out } = anchor;
  const bar = (distance: number): string => `M ${x + out * distance} ${y - BAR} L ${x + out * distance} ${y + BAR}`;
  if (kind === "one") return { d: `${bar(8)} ${bar(14)}`, circle: null };
  if (kind === "zero-one") return { d: bar(8), circle: { cx: x + out * 17, cy: y, r: CIRCLE_RADIUS } };
  const apex = x + out * 12;
  const foot = `M ${apex} ${y} L ${x} ${y - BAR} M ${apex} ${y} L ${x} ${y} M ${apex} ${y} L ${x} ${y + BAR}`;
  return { d: foot, circle: { cx: x + out * 20, cy: y, r: CIRCLE_RADIUS } };
}

/** Pontas de uma relação: pai sempre "um" (obrigatório ou opcional); filho "muitos" ou "um". */
export function endKinds(relation: { child_many: boolean; parent_optional: boolean }): { child: EndKind; parent: EndKind } {
  return {
    child: relation.child_many ? "zero-many" : "zero-one",
    parent: relation.parent_optional ? "zero-one" : "one",
  };
}
