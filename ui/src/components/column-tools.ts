/**
 * Colunas das grades redimensionáveis e reordenáveis, com a preferência lembrada.
 *
 * Arrastar a borda do cabeçalho muda a largura; arrastar o cabeçalho muda a ordem; duplo clique
 * na borda ajusta ao conteúdo. A preferência fica por grade no armazenamento do WebView (como as
 * demais preferências de interface) e o botão Restaurar volta ao padrão. As grades são
 * refeitas a cada leitura: `apply` roda depois de cada montagem da tabela.
 */
import { RotateCcw } from "lucide";
import { bindAttr, bindText } from "../i18n";
import { icon } from "./icons";
import { el } from "./dom";
import { loadPref, savePref } from "./prefs";

interface Saved {
  /** Posição de cada coluna original: order[i] é o índice original da coluna que fica em i. */
  order: number[];
  /** Largura em px por índice original. */
  widths: Record<string, number>;
}

export const MIN_WIDTH = 48;

export interface ColumnTools {
  /** Aplica a preferência e liga as alças na tabela recém-montada. */
  apply(table: HTMLTableElement): void;
  /** Depois de trocar só as linhas da tabela: numera as células novas e refaz a ordem das colunas. */
  refreshRows(table: HTMLTableElement): void;
  /** Volta ao padrão (ordem e larguras) e refaz a tabela em tela. */
  reset(): void;
  /** Botão Restaurar colunas, para a barra da grade. */
  resetButton: HTMLButtonElement;
}

function read(key: string): Saved {
  try {
    const raw = loadPref(key);
    if (raw) {
      const parsed = JSON.parse(raw) as Partial<Saved>;
      return { order: Array.isArray(parsed.order) ? parsed.order.map(Number) : [], widths: parsed.widths ?? {} };
    }
  } catch {
    // preferência estragada: vale o padrão
  }
  return { order: [], widths: {} };
}

function isPermutation(order: number[], n: number): boolean {
  return order.length === n && order.toSorted((a, b) => a - b).every((v, i) => v === i);
}

export function columnTools(gridId: string): ColumnTools {
  const key = `cols.${gridId}`;
  let saved = read(key);
  let current: HTMLTableElement | null = null;

  const persist = (): void => savePref(key, JSON.stringify(saved));

  function layout(table: HTMLTableElement): void {
    const head = table.tHead?.rows[0];
    if (!head) return;
    const n = head.cells.length;
    const order = isPermutation(saved.order, n) ? saved.order : [...Array(n).keys()];
    const rank = new Map(order.map((original, position) => [original, position]));
    for (const row of table.rows) {
      if (row.cells.length !== n) continue; // linhas de grupo ou de aviso ficam como estão
      const cells = [...row.cells];
      cells.sort((a, b) => (rank.get(Number(a.dataset.col)) ?? 0) - (rank.get(Number(b.dataset.col)) ?? 0));
      for (const cell of cells) row.append(cell);
    }
    table.querySelector("colgroup")?.remove();
    const widths = Object.keys(saved.widths).length > 0;
    table.classList.toggle("col-fixed", widths);
    if (widths) {
      const group = el("colgroup");
      for (const original of order) {
        const col = el("col");
        const width = saved.widths[String(original)];
        if (width) col.style.width = `${width}px`;
        group.append(col);
      }
      table.prepend(group);
      const total = order.reduce((sum, original) => sum + (saved.widths[String(original)] ?? 0), 0);
      // com todas as larguras fixas a tabela tem o tamanho da soma; com mistura, ocupa o espaço
      table.style.minWidth = order.every((o) => saved.widths[String(o)]) ? `${total}px` : "";
    } else {
      table.style.minWidth = "";
    }
  }

  function setWidth(table: HTMLTableElement, original: number, width: number): void {
    // fixa a largura de todas as colunas na primeira mudança, para a soma não "pular"
    const head = table.tHead?.rows[0];
    if (head && Object.keys(saved.widths).length === 0) {
      for (const th of head.cells) saved.widths[th.dataset.col ?? ""] = Math.round(th.getBoundingClientRect().width) || MIN_WIDTH;
    }
    saved.widths[String(original)] = Math.max(MIN_WIDTH, Math.round(width));
    layout(table);
  }

  function fit(table: HTMLTableElement, original: number): void {
    let widest = MIN_WIDTH;
    for (const row of table.rows) {
      for (const cell of row.cells) {
        if (Number(cell.dataset.col) !== original || row.cells.length !== table.tHead?.rows[0]?.cells.length) continue;
        widest = Math.max(widest, cell.scrollWidth + 24);
      }
    }
    setWidth(table, original, Math.min(widest, 640));
    persist();
  }

  function startResize(table: HTMLTableElement, th: HTMLTableCellElement, event: MouseEvent): void {
    event.preventDefault();
    event.stopPropagation();
    const original = Number(th.dataset.col);
    const startX = event.clientX;
    const startWidth = th.getBoundingClientRect().width;
    const move = (e: MouseEvent): void => setWidth(table, original, startWidth + (e.clientX - startX));
    const up = (): void => {
      document.removeEventListener("mousemove", move);
      document.removeEventListener("mouseup", up);
      persist();
    };
    document.addEventListener("mousemove", move);
    document.addEventListener("mouseup", up);
  }

  function move(table: HTMLTableElement, from: number, to: number): void {
    const n = table.tHead?.rows[0]?.cells.length ?? 0;
    const order = isPermutation(saved.order, n) ? [...saved.order] : [...Array(n).keys()];
    const a = order.indexOf(from);
    const b = order.indexOf(to);
    if (a < 0 || b < 0 || a === b) return;
    order.splice(a, 1);
    order.splice(b, 0, from);
    saved.order = order;
    persist();
    layout(table);
  }

  const resetButton = el("button", "btn btn-small btn-quiet col-reset", icon(RotateCcw), bindText(el("span"), "columns.reset"));
  resetButton.type = "button";
  resetButton.dataset.action = "reset-columns";
  bindAttr(resetButton, "title", "columns.resetHint");

  const tools: ColumnTools = {
    resetButton,
    reset() {
      saved = { order: [], widths: {} };
      persist();
      if (current?.isConnected) layout(current);
    },
    refreshRows(table) {
      const head = table.tHead?.rows[0];
      if (!head) return;
      for (const row of table.rows) {
        if (row.cells.length !== head.cells.length) continue;
        // linha nova vem na ordem original; a que já foi numerada mantém o número
        if ([...row.cells].some((cell) => cell.dataset.col === undefined)) {
          [...row.cells].forEach((cell, i) => {
            cell.dataset.col = String(i);
          });
        }
      }
      layout(table);
    },
    apply(table) {
      current = table;
      const head = table.tHead?.rows[0];
      if (!head) return;
      for (const row of table.rows) {
        if (row.cells.length !== head.cells.length) continue;
        [...row.cells].forEach((cell, i) => {
          cell.dataset.col = String(i);
        });
      }
      table.classList.add("col-tools");
      for (const th of head.cells) {
        const original = Number(th.dataset.col);
        th.draggable = true;
        const handle = el("span", "col-resize");
        handle.setAttribute("role", "separator");
        handle.addEventListener("mousedown", (e) => startResize(table, th, e));
        handle.addEventListener("click", (e) => e.stopPropagation());
        handle.addEventListener("dblclick", (e) => {
          e.stopPropagation();
          fit(table, original);
        });
        handle.draggable = false;
        th.append(handle);
        th.addEventListener("dragstart", (e) => {
          e.dataTransfer?.setData("text/plain", String(original));
          if (e.dataTransfer) e.dataTransfer.effectAllowed = "move";
        });
        th.addEventListener("dragover", (e) => e.preventDefault());
        th.addEventListener("drop", (e) => {
          e.preventDefault();
          const from = Number(e.dataTransfer?.getData("text/plain"));
          if (Number.isInteger(from)) move(table, from, original);
        });
      }
      layout(table);
    },
  };
  resetButton.addEventListener("click", () => tools.reset());
  return tools;
}
