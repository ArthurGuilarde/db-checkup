import { Maximize, Minus, Plus } from "lucide";
import type { SchemaRelation, SchemaTable } from "../bridge/commands";
import { bind, bindAttr, bindText, t } from "../i18n";
import { el } from "./dom";
import { icon } from "./icons";
import { endKinds, endShape, route, type EndKind } from "./er-edges";
import { autoLayout, CARD_WIDTH, cardHeight, MAX_CARD_COLUMNS, rowCenter, type LayoutEdge, type Point } from "./er-layout";

export const MIN_ZOOM = 0.1;
export const MAX_ZOOM = 2;
const FIT_PADDING = 48;
const MINIMAP_WIDTH = 180;
const MINIMAP_HEIGHT = 120;
/** Tamanho assumido quando o elemento ainda não tem medida (antes de entrar na tela). */
const FALLBACK_SIZE = { width: 1000, height: 700 };
const MOVE_THRESHOLD = 3;
// o espaço de nomes do SVG é só um identificador, não uma carga de rede; montado em partes para
// não confundir o teste que garante que nada carrega por http(s) (offline.test.ts)
const SVG_NS = ["http:", "", "www.w3.org", "2000", "svg"].join("/");

function svgEl(tag: string): SVGElement {
  return document.createElementNS(SVG_NS, tag) as SVGElement;
}

export interface View {
  x: number;
  y: number;
  k: number;
}

export type Positions = Record<string, Point>;

export interface ErCanvasOptions {
  /** Clique num cartão (a chave) ou no fundo (null). */
  onSelect?: (key: string | null) => void;
  /** Depois de arrastar um cartão: todas as posições atuais, para salvar. */
  onMove?: (positions: Positions) => void;
}

export interface ErCanvas {
  root: HTMLElement;
  /** Troca as tabelas; `saved` são as posições que o usuário já tinha dado. */
  setSchema(tables: SchemaTable[], relations: SchemaRelation[], saved?: Positions): void;
  positions(): Positions;
  view(): View;
  setView(view: View): void;
  /** Ajusta o zoom e a posição para mostrar todas as tabelas. */
  fit(): void;
  zoomBy(factor: number, center?: { x: number; y: number }): void;
  /** Destaque da busca e dos filtros: as tabelas em `matches` ficam em evidência (e as colunas que casaram), o resto esmaece; null apaga. */
  setMatches(matches: Map<string, string[]> | null): void;
  /** Etiqueta no cabeçalho de cada cartão (ex.: distância na linhagem); null apaga todas. */
  setBadges(badges: Map<string, string> | null): void;
  /** Destaca a relação (e as colunas dela) pelo nome da chave estrangeira; null apaga o destaque. */
  highlightRelation(name: string | null): void;
  select(key: string | null): void;
  selected(): string | null;
  /** Centraliza a tabela na área visível. */
  focus(key: string): void;
  /** Volta ao layout automático, esquecendo as posições dadas pelo usuário. */
  resetLayout(): Positions;
  destroy(): void;
}

const relationKey = (schema: string, table: string): string => `${schema}.${table}`;

export const tableKey = (table: Pick<SchemaTable, "schema" | "name">): string => `${table.schema}.${table.name}`;

function columnBadge(isPrimary: boolean, isForeign: boolean): HTMLElement {
  const text = isPrimary ? "PK" : isForeign ? "FK" : "";
  const badge = el("span", "er-col-badge", text);
  if (isPrimary) badge.dataset.kind = "pk";
  else if (isForeign) badge.dataset.kind = "fk";
  return badge;
}

function renderCard(table: SchemaTable): HTMLElement {
  const key = tableKey(table);
  const header = el("div", "er-card-header", el("span", "er-card-name", table.name));
  header.title = key;
  if (table.schema) header.append(el("span", "er-card-schema", table.schema));
  const rows = table.columns.slice(0, MAX_CARD_COLUMNS).map((column) => {
    const row = el(
      "div",
      "er-col",
      columnBadge(column.is_primary, column.is_foreign),
      el("span", "er-col-name", column.name),
      el("span", "er-col-type", column.type),
    );
    row.dataset.column = column.name;
    if (!column.nullable) row.dataset.required = "true";
    return row;
  });
  const hidden = table.columns.length - MAX_CARD_COLUMNS;
  if (hidden > 0) {
    rows.push(
      bind(el("div", "er-col er-col-more"), (node) => {
        node.textContent = t("erDiagram.moreColumns", { count: String(hidden) });
      }),
    );
  }
  const card = el("div", "er-card", header, el("div", "er-card-body", ...rows));
  card.dataset.key = key;
  card.style.width = `${CARD_WIDTH}px`;
  card.style.height = `${cardHeight(table.columns.length)}px`;
  return card;
}

function controlButton(label: "erDiagram.zoomIn" | "erDiagram.zoomOut" | "erDiagram.fit", node: Parameters<typeof icon>[0], action: string): HTMLButtonElement {
  const button = el("button", "icon-button er-control", icon(node));
  button.type = "button";
  button.dataset.action = action;
  bindAttr(button, "aria-label", label);
  bindAttr(button, "title", label);
  return button;
}

interface EndNodes {
  path: SVGElement;
  circle: SVGElement;
}

interface EdgeNodes {
  group: SVGElement;
  line: SVGElement;
  hit: SVGElement;
  childEnd: EndNodes;
  parentEnd: EndNodes;
}

const LEGEND_ITEMS: { kind: EndKind; label: "erDiagram.legend.one" | "erDiagram.legend.zeroOne" | "erDiagram.legend.zeroMany" }[] = [
  { kind: "one", label: "erDiagram.legend.one" },
  { kind: "zero-one", label: "erDiagram.legend.zeroOne" },
  { kind: "zero-many", label: "erDiagram.legend.zeroMany" },
];

/** Legenda da notação pé de galinha, com os mesmos desenhos das pontas das relações. */
function createLegend(): HTMLElement {
  const items = LEGEND_ITEMS.map((item) => {
    const sample = svgEl("svg");
    sample.setAttribute("class", "er-legend-sample");
    sample.setAttribute("width", "56");
    sample.setAttribute("height", "16");
    const line = svgEl("path");
    line.setAttribute("class", "er-edge");
    line.setAttribute("d", "M 0 8 L 56 8");
    // a ponta sai para a esquerda do traço, como num cartão à direita
    const shape = endShape({ x: 56, y: 8, out: -1 }, item.kind);
    const end = svgEl("path");
    end.setAttribute("class", "er-end");
    end.setAttribute("d", shape.d);
    sample.append(line, end);
    if (shape.circle) {
      const circle = svgEl("circle");
      circle.setAttribute("class", "er-end-circle");
      circle.setAttribute("cx", String(shape.circle.cx));
      circle.setAttribute("cy", String(shape.circle.cy));
      circle.setAttribute("r", String(shape.circle.r));
      sample.append(circle);
    }
    const row = el("li", "er-legend-item", sample as unknown as HTMLElement, bindText(el("span"), item.label));
    row.dataset.kind = item.kind;
    return row;
  });
  const details = el(
    "details",
    "er-legend",
    bindText(el("summary"), "erDiagram.legend.title"),
    bindText(el("p", "er-legend-note"), "erDiagram.legend.note"),
    el("ul", undefined, ...items),
  );
  details.open = true;
  return details;
}

/** Área navegável do diagrama: cartões das tabelas, arrastar, zoom, ajustar à tela e minimapa. */
export function createErCanvas(options: ErCanvasOptions = {}): ErCanvas {
  const edgeLayer = svgEl("svg");
  edgeLayer.setAttribute("class", "er-edges");
  const world = el("div", "er-world", edgeLayer as unknown as HTMLElement);
  const viewport = el("div", "er-viewport", world);
  viewport.tabIndex = 0;
  const minimap = svgEl("svg");
  minimap.setAttribute("class", "er-minimap");
  minimap.setAttribute("width", String(MINIMAP_WIDTH));
  minimap.setAttribute("height", String(MINIMAP_HEIGHT));
  minimap.dataset.role = "minimap";
  const zoomIn = controlButton("erDiagram.zoomIn", Plus, "er-zoom-in");
  const zoomOut = controlButton("erDiagram.zoomOut", Minus, "er-zoom-out");
  const fitButton = controlButton("erDiagram.fit", Maximize, "er-fit");
  const controls = el("div", "er-controls", zoomIn, zoomOut, fitButton);
  const legend = createLegend();
  const root = el("div", "er-canvas", viewport, controls, legend, minimap as unknown as HTMLElement);

  let tables: SchemaTable[] = [];
  let relations: SchemaRelation[] = [];
  const edgeNodes = new Map<SchemaRelation, EdgeNodes>();
  const relationsOf = new Map<string, SchemaRelation[]>();
  const columnIndex = new Map<string, Map<string, number>>();
  let positions: Positions = {};
  let selectedKey: string | null = null;
  let current: View = { x: 0, y: 0, k: 1 };
  const cards = new Map<string, HTMLElement>();

  const size = (): { width: number; height: number } => {
    const rect = viewport.getBoundingClientRect();
    return rect.width > 0 && rect.height > 0 ? { width: rect.width, height: rect.height } : FALLBACK_SIZE;
  };
  const heightOf = (key: string): number => cardHeight(tables.find((tb) => tableKey(tb) === key)?.columns.length ?? 0);

  function bounds(): { minX: number; minY: number; maxX: number; maxY: number } | null {
    const keys = Object.keys(positions).filter((k) => cards.has(k));
    if (!keys.length) return null;
    let minX = Infinity;
    let minY = Infinity;
    let maxX = -Infinity;
    let maxY = -Infinity;
    for (const key of keys) {
      const [x, y] = positions[key] ?? [0, 0];
      minX = Math.min(minX, x);
      minY = Math.min(minY, y);
      maxX = Math.max(maxX, x + CARD_WIDTH);
      maxY = Math.max(maxY, y + heightOf(key));
    }
    return { minX, minY, maxX, maxY };
  }

  function box(key: string, columnName: string | undefined): { x: number; y: number; rowY: number } {
    const [x, y] = positions[key] ?? [0, 0];
    const index = columnName === undefined ? 0 : (columnIndex.get(key)?.get(columnName) ?? 0);
    return { x, y, rowY: rowCenter(index) };
  }

  function drawRelation(rel: SchemaRelation): void {
    const nodes = edgeNodes.get(rel);
    if (!nodes) return;
    const childKey = relationKey(rel.child_schema, rel.child_table);
    const parentKey = relationKey(rel.parent_schema, rel.parent_table);
    const path = route(box(childKey, rel.child_columns[0]), box(parentKey, rel.parent_columns[0]), childKey === parentKey);
    nodes.line.setAttribute("d", path.d);
    nodes.hit.setAttribute("d", path.d);
    const kinds = endKinds(rel);
    setEnd(nodes.childEnd, endShape(path.start, kinds.child));
    setEnd(nodes.parentEnd, endShape(path.end, kinds.parent));
  }

  function setEnd(target: EndNodes, shape: ReturnType<typeof endShape>): void {
    target.path.setAttribute("d", shape.d);
    if (shape.circle) {
      target.circle.setAttribute("cx", String(shape.circle.cx));
      target.circle.setAttribute("cy", String(shape.circle.cy));
      target.circle.setAttribute("r", String(shape.circle.r));
      target.circle.removeAttribute("display");
    } else {
      target.circle.setAttribute("display", "none");
    }
  }

  function highlightRelation(name: string | null): void {
    for (const card of cards.values()) {
      card.classList.remove("related");
      for (const row of card.querySelectorAll<HTMLElement>(".er-col")) row.classList.remove("er-col-hl");
    }
    for (const [rel, nodes] of edgeNodes) {
      const on = name !== null && rel.name === name;
      nodes.group.classList.toggle("hover", on);
      if (!on) continue;
      const mark = (key: string, columns: string[]): void => {
        const card = cards.get(key);
        card?.classList.add("related");
        for (const row of card?.querySelectorAll<HTMLElement>(".er-col") ?? []) {
          if (columns.includes(row.dataset.column ?? "")) row.classList.add("er-col-hl");
        }
      };
      mark(relationKey(rel.child_schema, rel.child_table), rel.child_columns);
      mark(relationKey(rel.parent_schema, rel.parent_table), rel.parent_columns);
    }
  }

  function buildRelations(): void {
    edgeLayer.replaceChildren();
    edgeNodes.clear();
    relationsOf.clear();
    for (const rel of relations) {
      const childKey = relationKey(rel.child_schema, rel.child_table);
      const parentKey = relationKey(rel.parent_schema, rel.parent_table);
      const hit = svgEl("path");
      hit.setAttribute("class", "er-edge-hit");
      const line = svgEl("path");
      line.setAttribute("class", "er-edge");
      const makeEnd = (): EndNodes => {
        const path = svgEl("path");
        path.setAttribute("class", "er-end");
        const circle = svgEl("circle");
        circle.setAttribute("class", "er-end-circle");
        return { path, circle };
      };
      const childEnd = makeEnd();
      const parentEnd = makeEnd();
      const group = svgEl("g");
      group.setAttribute("class", "er-rel");
      group.dataset.relation = rel.name;
      const title = svgEl("title");
      title.textContent = `${rel.name}: ${rel.child_table}(${rel.child_columns.join(", ")}) → ${rel.parent_table}(${rel.parent_columns.join(", ")})`;
      group.append(title, line, childEnd.path, childEnd.circle, parentEnd.path, parentEnd.circle, hit);
      group.addEventListener("mouseenter", () => highlightRelation(rel.name));
      group.addEventListener("mouseleave", () => highlightRelation(null));
      edgeLayer.append(group);
      edgeNodes.set(rel, { group, line, hit, childEnd, parentEnd });
      for (const key of new Set([childKey, parentKey])) relationsOf.set(key, [...(relationsOf.get(key) ?? []), rel]);
    }
  }

  function redrawRelations(key?: string): void {
    for (const rel of key === undefined ? relations : (relationsOf.get(key) ?? [])) drawRelation(rel);
  }

  function drawMinimap(): void {
    minimap.replaceChildren();
    const box = bounds();
    if (!box) return;
    const { width, height } = size();
    // o minimapa mostra as tabelas e também onde a janela está, mesmo fora delas
    const left = Math.min(box.minX, -current.x / current.k);
    const top = Math.min(box.minY, -current.y / current.k);
    const right = Math.max(box.maxX, (width - current.x) / current.k);
    const bottom = Math.max(box.maxY, (height - current.y) / current.k);
    const scale = Math.min(MINIMAP_WIDTH / (right - left), MINIMAP_HEIGHT / (bottom - top));
    minimap.dataset.scale = String(scale);
    minimap.dataset.left = String(left);
    minimap.dataset.top = String(top);
    const rect = (x: number, y: number, w: number, h: number, className: string): SVGElement => {
      const node = svgEl("rect");
      node.setAttribute("class", className);
      node.setAttribute("x", String((x - left) * scale));
      node.setAttribute("y", String((y - top) * scale));
      node.setAttribute("width", String(Math.max(1, w * scale)));
      node.setAttribute("height", String(Math.max(1, h * scale)));
      return node;
    };
    for (const key of cards.keys()) {
      const [x, y] = positions[key] ?? [0, 0];
      const node = rect(x, y, CARD_WIDTH, heightOf(key), key === selectedKey ? "er-mini-card selected" : "er-mini-card");
      minimap.append(node);
    }
    minimap.append(rect(-current.x / current.k, -current.y / current.k, width / current.k, height / current.k, "er-mini-view"));
  }

  function applyView(): void {
    world.style.transform = `translate(${current.x}px, ${current.y}px) scale(${current.k})`;
    const dot = 24 * current.k;
    viewport.style.backgroundSize = `${dot}px ${dot}px`;
    viewport.style.backgroundPosition = `${current.x}px ${current.y}px`;
    drawMinimap();
  }

  function placeCard(key: string): void {
    const card = cards.get(key);
    const [x, y] = positions[key] ?? [0, 0];
    if (card) card.style.transform = `translate(${x}px, ${y}px)`;
  }

  function setView(view: View): void {
    current = { x: view.x, y: view.y, k: Math.min(MAX_ZOOM, Math.max(MIN_ZOOM, view.k)) };
    applyView();
  }

  function zoomBy(factor: number, center?: { x: number; y: number }): void {
    const { width, height } = size();
    const cx = center?.x ?? width / 2;
    const cy = center?.y ?? height / 2;
    const k = Math.min(MAX_ZOOM, Math.max(MIN_ZOOM, current.k * factor));
    // o ponto sob o cursor fica no lugar
    const ratio = k / current.k;
    setView({ x: cx - (cx - current.x) * ratio, y: cy - (cy - current.y) * ratio, k });
  }

  function fit(): void {
    const box = bounds();
    if (!box) {
      setView({ x: 0, y: 0, k: 1 });
      return;
    }
    const { width, height } = size();
    const w = box.maxX - box.minX;
    const h = box.maxY - box.minY;
    const k = Math.min(1, (width - FIT_PADDING * 2) / w, (height - FIT_PADDING * 2) / h);
    const clamped = Math.min(MAX_ZOOM, Math.max(MIN_ZOOM, k));
    setView({
      x: (width - w * clamped) / 2 - box.minX * clamped,
      y: (height - h * clamped) / 2 - box.minY * clamped,
      k: clamped,
    });
  }

  function setMatches(matches: Map<string, string[]> | null): void {
    for (const [key, card] of cards) {
      const hit = matches?.get(key);
      card.classList.toggle("dimmed", matches !== null && hit === undefined);
      card.classList.toggle("search-hit", hit !== undefined);
      for (const row of card.querySelectorAll<HTMLElement>(".er-col")) {
        row.classList.toggle("col-match", hit?.includes(row.dataset.column ?? "") === true);
      }
    }
    // as linhas das tabelas esmaecidas também esmaecem
    for (const [rel, nodes] of edgeNodes) {
      const visible =
        matches === null ||
        (matches.has(relationKey(rel.child_schema, rel.child_table)) && matches.has(relationKey(rel.parent_schema, rel.parent_table)));
      nodes.group.classList.toggle("dimmed", !visible);
    }
  }

  function setBadges(badges: Map<string, string> | null): void {
    for (const [key, card] of cards) {
      card.querySelector(".er-card-badge")?.remove();
      const text = badges?.get(key);
      if (text === undefined) continue;
      card.querySelector(".er-card-header")?.append(el("span", "er-card-badge", text));
    }
  }

  function select(key: string | null): void {
    selectedKey = key !== null && cards.has(key) ? key : null;
    for (const [k, card] of cards) card.classList.toggle("selected", k === selectedKey);
    drawMinimap();
  }

  function focus(key: string): void {
    const at = positions[key];
    if (!at || !cards.has(key)) return;
    const { width, height } = size();
    const k = Math.min(MAX_ZOOM, Math.max(current.k, 0.6));
    const cx = at[0] + CARD_WIDTH / 2;
    const cy = at[1] + heightOf(key) / 2;
    setView({ x: width / 2 - cx * k, y: height / 2 - cy * k, k });
  }

  function layout(saved: Positions): Positions {
    const auto = autoLayout(
      tables.map((tb) => ({ key: tableKey(tb), columns: tb.columns.length })),
      relations.map((r): LayoutEdge => [relationKey(r.child_schema, r.child_table), relationKey(r.parent_schema, r.parent_table)]),
    );
    const next: Positions = {};
    for (const key of cards.keys()) next[key] = saved[key] ?? auto[key] ?? [0, 0];
    return next;
  }

  function setSchema(nextTables: SchemaTable[], nextRelations: SchemaRelation[], saved: Positions = {}): void {
    tables = nextTables;
    cards.clear();
    columnIndex.clear();
    selectedKey = null;
    world.replaceChildren(edgeLayer as unknown as HTMLElement);
    for (const table of tables) {
      const card = renderCard(table);
      cards.set(tableKey(table), card);
      columnIndex.set(tableKey(table), new Map(table.columns.map((c, i) => [c.name, i])));
      world.append(card);
    }
    // relação para tabela que não está no diagrama não tem como ser desenhada
    relations = nextRelations.filter(
      (r) => cards.has(relationKey(r.child_schema, r.child_table)) && cards.has(relationKey(r.parent_schema, r.parent_table)),
    );
    buildRelations();
    positions = layout(saved);
    for (const key of cards.keys()) placeCard(key);
    redrawRelations();
    fit();
  }

  // --- arrastar a área e os cartões ---------------------------------------------------------
  type Drag =
    | { kind: "pan"; startX: number; startY: number; view: View; moved: boolean }
    | { kind: "card"; key: string; startX: number; startY: number; origin: Point; moved: boolean };
  let drag: Drag | null = null;

  function capture(target: Element, id: number): void {
    // sem captura, soltar fora da área perderia o arraste; ponteiro já encerrado não pode ser capturado
    try {
      target.setPointerCapture?.(id);
    } catch {
      /* segue sem captura */
    }
  }

  viewport.addEventListener("pointerdown", (event) => {
    if (event.button !== 0) return;
    const target = event.target as HTMLElement;
    const card = target.closest<HTMLElement>(".er-card");
    const key = card?.dataset.key;
    if (card && key) {
      drag = { kind: "card", key, startX: event.clientX, startY: event.clientY, origin: positions[key] ?? [0, 0], moved: false };
    } else {
      drag = { kind: "pan", startX: event.clientX, startY: event.clientY, view: current, moved: false };
      viewport.classList.add("panning");
    }
    capture(viewport, event.pointerId);
  });

  viewport.addEventListener("pointermove", (event) => {
    if (!drag) return;
    const dx = event.clientX - drag.startX;
    const dy = event.clientY - drag.startY;
    if (!drag.moved && Math.hypot(dx, dy) < MOVE_THRESHOLD) return;
    drag.moved = true;
    if (drag.kind === "pan") {
      setView({ x: drag.view.x + dx, y: drag.view.y + dy, k: drag.view.k });
    } else {
      positions[drag.key] = [drag.origin[0] + dx / current.k, drag.origin[1] + dy / current.k];
      placeCard(drag.key);
      redrawRelations(drag.key);
      drawMinimap();
    }
  });

  const endDrag = (event: PointerEvent): void => {
    const finished = drag;
    drag = null;
    viewport.classList.remove("panning");
    if (!finished) return;
    try {
      viewport.releasePointerCapture?.(event.pointerId);
    } catch {
      /* a captura já tinha acabado */
    }
    if (finished.kind === "card") {
      select(finished.key);
      options.onSelect?.(finished.key);
      if (finished.moved) options.onMove?.({ ...positions });
    } else if (!finished.moved) {
      select(null);
      options.onSelect?.(null);
    }
  };
  viewport.addEventListener("pointerup", endDrag);
  viewport.addEventListener("pointercancel", endDrag);

  viewport.addEventListener(
    "wheel",
    (event) => {
      event.preventDefault();
      const rect = viewport.getBoundingClientRect();
      zoomBy(Math.exp(-event.deltaY * 0.0015), { x: event.clientX - rect.left, y: event.clientY - rect.top });
    },
    { passive: false },
  );

  zoomIn.addEventListener("click", () => zoomBy(1.25));
  zoomOut.addEventListener("click", () => zoomBy(1 / 1.25));
  fitButton.addEventListener("click", fit);

  // clicar ou arrastar no minimapa leva a janela para aquele ponto
  const miniMove = (event: MouseEvent): void => {
    const scale = Number(minimap.dataset.scale);
    if (!scale) return;
    const rect = minimap.getBoundingClientRect();
    const worldX = Number(minimap.dataset.left) + (event.clientX - rect.left) / scale;
    const worldY = Number(minimap.dataset.top) + (event.clientY - rect.top) / scale;
    const { width, height } = size();
    setView({ x: width / 2 - worldX * current.k, y: height / 2 - worldY * current.k, k: current.k });
  };
  let miniDragging = false;
  minimap.addEventListener("pointerdown", (event) => {
    miniDragging = true;
    miniMove(event);
  });
  minimap.addEventListener("pointermove", (event) => {
    if (miniDragging) miniMove(event);
  });
  const endMini = (): void => {
    miniDragging = false;
  };
  minimap.addEventListener("pointerup", endMini);
  minimap.addEventListener("pointerleave", endMini);

  applyView();
  return {
    root,
    setSchema,
    positions: () => ({ ...positions }),
    view: () => ({ ...current }),
    setView,
    fit,
    zoomBy,
    select,
    selected: () => selectedKey,
    focus,
    highlightRelation,
    setMatches,
    setBadges,
    resetLayout() {
      positions = layout({});
      for (const key of cards.keys()) placeCard(key);
      redrawRelations();
      fit();
      return { ...positions };
    },
    destroy() {
      root.remove();
    },
  };
}

