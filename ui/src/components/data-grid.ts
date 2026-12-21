/**
 * Componente de grade único: ordenar pelo cabeçalho (crescente, decrescente, sem),
 * mover e redimensionar colunas, escolher quais mostrar e paginar (25, 50, 100, 500). Ordem,
 * larguras, colunas visíveis, ordenação e tamanho da página ficam lembrados por grade; Restaurar
 * Volta ao padrão. Clicar numa linha a seleciona (a tela abre a Inspeção) e a seleção, a
 * ordenação, a página e a rolagem sobrevivem a `setRows` (atualizar os dados). A grade expõe as
 * linhas filtradas e na ordem atual para exportar. As telas não montam tabelas à mão: usam este
 * Componente.
 */
import { ArrowDown, ArrowUp, ChevronLeft, ChevronRight, Columns3, RotateCcw } from "lucide";
import type { BridgeClient } from "../bridge/client";
import { bind, getLanguage, t, type MessageKey } from "../i18n";
import { el } from "./dom";
import { attachPopover } from "./popover";
import { createHint } from "./hint";
import { createRowAnnouncer } from "./row-announcer";
import { icon } from "./icons";
import { loadPref, savePref } from "./prefs";
import { withoutReveal } from "./reveal";
import { createExportMenu, saveTable, type ExportCell, type ExportFormat, type ExportOrigin } from "./table-export";

export const PAGE_SIZES = [25, 50, 100, 500] as const;
export const DEFAULT_PAGE_SIZE = 100;
export const MIN_COLUMN_WIDTH = 48;

export interface GridColumn<R> {
  /** Identifica a coluna nas preferências; não muda entre versões. */
  key: string;
  label: MessageKey;
  numeric?: boolean;
  /** Valor para ordenar (e exportar). `null` vai sempre para o fim. */
  value(row: R): string | number | null;
  /** Valor na exportação CSV/xlsx; sem isto vale `value`. */
  exportValue?(row: R): string | number | boolean | null;
  /** Fora da exportação (ex.: coluna de botões). */
  noExport?: boolean;
  /** Conteúdo da célula; sem isto mostra o valor. */
  render?(row: R): Node | string;
  /**
   * Coluna fixa (a caixa de marcar linhas): sempre visível e primeira, fora do seletor de
   * colunas, sem ordenar nem arrastar.
   */
  pinned?: boolean;
  /** Cabeçalho próprio (ex.: caixa de marcar todas); sem isto é o botão de ordenar com o rótulo. */
  header?(): Node;
  /**
   * Texto inteiro de uma célula cortada (ex.: a consulta), numa dica que abre no mouse e, pelo
   * Teclado, na linha escolhida com as setas. Substitui o `title`.
   */
  hint?(row: R): string | null;
}

export type SortDir = "asc" | "desc";
export interface GridSort {
  key: string;
  dir: SortDir;
}

export interface GridOptions<R> {
  /** Nome da grade nas preferências lembradas (um por grade). */
  id: string;
  columns: GridColumn<R>[];
  /** Chave estável de uma linha (para a seleção sobreviver à atualização). */
  rowKey(row: R): string;
  /** Ordenação inicial, que o Restaurar recupera. */
  defaultSort?: GridSort | null;
  /** Colunas escondidas por padrão. */
  defaultHidden?: string[];
  /** Linha clicada (ou null quando a seleção acaba): a tela abre a Inspeção. */
  onSelect?(row: R | null, key: string | null): void;
  /** Atributos extras de cada linha (ex.: estado), para a tela estilizar. */
  rowAttrs?(row: R): Record<string, string>;
  /** Texto de quando não há linhas. */
  emptyText?: string;
  /** Classe extra de cada linha (a tela estiliza). */
  rowClass?(row: R): string | undefined;
  /** Classe extra na tabela (a tela estiliza). */
  tableClass?: string;
  /** Atributos de dados na tabela (a tela estiliza ou localiza pelo tipo). */
  tableAttrs?: Record<string, string>;
  /**
   * Se a linha selecionada some numa nova leitura, a seleção continua guardada e `onSelect` recebe
   * `(null, chave)`: a tela diz que o item terminou em vez de fechar a Inspeção.
   */
  keepMissingSelection?: boolean;
  /**
   * Assinatura de uma linha: se não mudou entre duas leituras, o nó da linha em tela fica como está
   *. Sem ela, vale o valor das colunas visíveis.
   */
  rowSignature?(row: R): string;
  /**
   * De onde a tabela vem (módulo e tabela): liga o botão Exportar (CSV ou xlsx) da barra e é
   * gravado no topo do arquivo. Toda grade do app informa a sua (um teste confere).
   */
  exportOrigin?(): ExportOrigin;
  /** Cliente da ponte para gravar o arquivo; sem isto vale o que o app configurou. */
  exportClient?: BridgeClient;
}

export interface DataGrid<R> {
  root: HTMLElement;
  /** Troca os dados mantendo ordenação, página, seleção, rolagem e preferências. */
  setRows(rows: R[]): void;
  /** Mostra só as linhas que passam no filtro (null tira o filtro). */
  setFilter(filter: ((row: R) => boolean) | null): void;
  /** Linhas filtradas, na ordem atual e de todas as páginas: o que se exporta. */
  rows(): R[];
  /** Colunas visíveis, na ordem atual. */
  visibleColumns(): GridColumn<R>[];
  /** O que se exporta: cabeçalho e linhas das colunas visíveis exportáveis, como a grade mostra. */
  exportData(): { headers: string[]; rows: ExportCell[][] };
  /** Grava o que a grade mostra no formato pedido, com a origem. Sem origem, não faz nada. */
  exportAs(format: ExportFormat): Promise<string | null>;
  sort(): GridSort | null;
  /** Cicla a ordenação da coluna: crescente, decrescente, sem. */
  toggleSort(key: string): void;
  moveColumn(key: string, beforeKey: string): void;
  setWidth(key: string, width: number): void;
  setColumnHidden(key: string, hidden: boolean): void;
  page(): number;
  pageCount(): number;
  setPage(page: number): void;
  pageSize(): number;
  setPageSize(size: number): void;
  selectedKey(): string | null;
  select(key: string | null): void;
  /** Volta ao padrão: ordem, larguras, colunas, ordenação e tamanho da página. */
  reset(): void;
}

interface Saved {
  order: string[];
  widths: Record<string, number>;
  hidden: string[];
  sort: GridSort | null;
  pageSize: number;
}

function isSort(value: unknown): value is GridSort {
  const v = value as GridSort | null;
  return !!v && typeof v.key === "string" && (v.dir === "asc" || v.dir === "desc");
}

/** Lê a preferência: a nova, ou a antiga (por posição) migrada para chaves. */
function readSaved<R>(id: string, columns: GridColumn<R>[], defaults: Saved): Saved {
  try {
    const raw = loadPref(`grid.${id}`);
    if (raw) {
      const p = JSON.parse(raw) as Partial<Saved>;
      return {
        order: Array.isArray(p.order) ? p.order.map(String) : [],
        widths: p.widths && typeof p.widths === "object" ? p.widths : {},
        hidden: Array.isArray(p.hidden) ? p.hidden.map(String) : defaults.hidden,
        sort: p.sort === null ? null : isSort(p.sort) ? p.sort : defaults.sort,
        pageSize: (PAGE_SIZES as readonly number[]).includes(Number(p.pageSize)) ? Number(p.pageSize) : defaults.pageSize,
      };
    }
    const old = loadPref(`cols.${id}`);
    if (old) {
      const p = JSON.parse(old) as { order?: number[]; widths?: Record<string, number> };
      const order = Array.isArray(p.order) ? p.order.map((i) => columns[Number(i)]?.key).filter((k): k is string => !!k) : [];
      const widths: Record<string, number> = {};
      for (const [index, width] of Object.entries(p.widths ?? {})) {
        const key = columns[Number(index)]?.key;
        if (key && Number(width) > 0) widths[key] = Number(width);
      }
      return { ...defaults, order, widths };
    }
  } catch {
    // preferência estragada: vale o padrão
  }
  return { ...defaults };
}

export function createDataGrid<R>(options: GridOptions<R>): DataGrid<R> {
  const all = options.columns;
  const defaults: Saved = {
    order: [],
    widths: {},
    hidden: [...(options.defaultHidden ?? [])],
    sort: options.defaultSort ?? null,
    pageSize: DEFAULT_PAGE_SIZE,
  };
  let saved = readSaved(options.id, all, defaults);
  let data: R[] = [];
  let filter: ((row: R) => boolean) | null = null;
  let page = 0;
  let selected: string | null = null;
  let ordered: R[] | null = null; // cache de filtro + ordenação
  let current: HTMLTableElement | null = null;
  let rowCache = new Map<string, { tr: HTMLTableRowElement; signature: string }>();
  // Dica das células cortadas: uma por grade, ancorada na célula da vez
  const cellHint = createHint("hint-sql");
  // Anúncio da linha escolhida para o leitor de tela
  const announcer = createRowAnnouncer();
  const announceSelected = (table: HTMLTableElement): void => {
    announcer.announce(selected === null ? null : table.querySelector<HTMLTableRowElement>(`tbody tr[data-key="${CSS.escape(selected)}"]`));
  };
  const hintText = new WeakMap<HTMLElement, () => string | null>();
  const hintSelected = (table: HTMLTableElement): void => {
    const td = selected === null ? null : table.querySelector<HTMLElement>(`tr[data-key="${CSS.escape(selected)}"] td[data-hint]`);
    const text = td ? hintText.get(td)?.() : null;
    if (td && text) cellHint.showFor(td, text);
    else cellHint.hide();
  };
  const byKey = (key: string): GridColumn<R> | undefined => all.find((c) => c.key === key);

  const persist = (): void => savePref(`grid.${options.id}`, JSON.stringify(saved));

  // ---- barra, tabela e rodapé
  const chooserLabel = el("span");
  const chooserButton = el("button", "btn btn-small dg-columns-btn", icon(Columns3), chooserLabel);
  chooserButton.type = "button";
  chooserButton.dataset.action = "choose-columns";
  const chooser = el("div", "dg-chooser");
  attachPopover(chooserButton, chooser);
  const resetLabel = el("span");
  const resetButton = el("button", "btn btn-small btn-quiet dg-reset", icon(RotateCcw), resetLabel);
  resetButton.type = "button";
  resetButton.dataset.action = "reset-grid";
  const exportBox = createExportMenu((format) => void grid.exportAs(format));
  exportBox.hidden = !options.exportOrigin;
  const info = el("span", "dg-info muted");
  const sizeSelect = el("select", "dg-size");
  sizeSelect.dataset.action = "page-size";
  const prev = el("button", "btn btn-small dg-prev", icon(ChevronLeft));
  prev.type = "button";
  prev.dataset.action = "page-prev";
  const next = el("button", "btn btn-small dg-next", icon(ChevronRight));
  next.type = "button";
  next.dataset.action = "page-next";
  const pageText = el("span", "dg-page-text");
  const toolbar = el("div", "dg-toolbar", el("div", "dg-columns", chooserButton, chooser), resetButton, exportBox, el("span", "spacer"), info, sizeSelect, prev, pageText, next);
  const tableHost = el("div", "dg-scroll");
  const root = el("div", "data-grid", toolbar, tableHost, announcer.root);
  root.dataset.grid = options.id;

  // ---- dados derivados
  const collator = (): Intl.Collator => new Intl.Collator(getLanguage() === "pt" ? "pt-BR" : "en-US", { sensitivity: "base", numeric: true });

  function visible(): GridColumn<R>[] {
    const hidden = new Set(saved.hidden);
    const rank = new Map(saved.order.map((key, i) => [key, i]));
    const list = all.filter((c) => !c.pinned && !hidden.has(c.key));
    // Colunas fixas vêm sempre primeiro; as sem posição salva ficam na ordem original,
    // depois das que têm
    return [
      ...all.filter((c) => c.pinned),
      ...list
      .map((c, i) => ({ c, i }))
      .sort((a, b) => (rank.get(a.c.key) ?? 1e6 + a.i) - (rank.get(b.c.key) ?? 1e6 + b.i))
      .map((x) => x.c),
    ];
  }

  function sorted(): R[] {
    if (ordered) return ordered;
    let list = filter ? data.filter(filter) : data.slice();
    const sort = saved.sort;
    const column = sort ? byKey(sort.key) : undefined;
    if (sort && column) {
      const compare = collator().compare;
      const keyed = list.map((row, index) => ({ row, index, value: column.value(row) }));
      const sign = sort.dir === "asc" ? 1 : -1;
      keyed.sort((a, b) => {
        if (a.value === null || b.value === null) return a.value === b.value ? a.index - b.index : a.value === null ? 1 : -1;
        const order = typeof a.value === "number" && typeof b.value === "number" ? a.value - b.value : compare(String(a.value), String(b.value));
        return order === 0 ? a.index - b.index : sign * order;
      });
      list = keyed.map((k) => k.row);
    }
    ordered = list;
    return list;
  }

  const pageCount = (): number => Math.max(1, Math.ceil(sorted().length / saved.pageSize));

  // ---- desenho
  function paintToolbar(): void {
    chooserLabel.textContent = t("grid.columns");
    resetLabel.textContent = t("grid.reset");
    resetButton.title = t("grid.resetHint");
    const total = sorted().length;
    const from = total === 0 ? 0 : page * saved.pageSize + 1;
    const to = Math.min(total, (page + 1) * saved.pageSize);
    info.textContent = t("grid.range", { from: String(from), to: String(to), total: String(total) });
    pageText.textContent = t("grid.page", { page: String(page + 1), pages: String(pageCount()) });
    prev.disabled = page <= 0;
    next.disabled = page >= pageCount() - 1;
    // Com uma página só, as setas e "Página 1 de 1" não dizem nada; sem linhas, nem a contagem
    root.dataset.pages = pageCount() <= 1 ? "one" : "many";
    root.dataset.empty = String(total === 0);
    prev.title = prev.ariaLabel = t("grid.prev");
    next.title = next.ariaLabel = t("grid.next");
    sizeSelect.setAttribute("aria-label", t("grid.perPage"));
    sizeSelect.replaceChildren(
      ...PAGE_SIZES.map((size) => {
        const option = el("option", undefined, t("grid.perPageOption", { size: String(size) }));
        option.value = String(size);
        option.selected = size === saved.pageSize;
        return option;
      }),
    );
    // seletor de colunas: uma caixa por coluna; a última visível não se desmarca
    const shown = visible().filter((c) => !c.pinned).length;
    chooser.replaceChildren(
      ...all.filter((c) => !c.pinned).map((c) => {
        const box = el("input");
        box.type = "checkbox";
        box.checked = !saved.hidden.includes(c.key);
        box.disabled = box.checked && shown <= 1;
        box.dataset.col = c.key;
        box.addEventListener("change", () => grid.setColumnHidden(c.key, !box.checked));
        return el("label", "dg-chooser-item", box, el("span", undefined, t(c.label)));
      }),
    );
  }

  function startResize(th: HTMLTableCellElement, key: string, event: MouseEvent): void {
    event.preventDefault();
    event.stopPropagation();
    const startX = event.clientX;
    const start = th.getBoundingClientRect().width || MIN_COLUMN_WIDTH;
    const table = th.closest("table");
    const move = (e: MouseEvent): void => {
      const width = Math.max(MIN_COLUMN_WIDTH, Math.round(start + e.clientX - startX));
      saved.widths[key] = width;
      const col = table?.querySelector<HTMLElement>(`col[data-col="${key}"]`);
      if (col) col.style.width = `${width}px`;
    };
    const up = (): void => {
      document.removeEventListener("mousemove", move);
      document.removeEventListener("mouseup", up);
      persist();
    };
    document.addEventListener("mousemove", move);
    document.addEventListener("mouseup", up);
  }

  function pageSlice(): R[] {
    const list = sorted();
    page = Math.min(page, pageCount() - 1);
    return list.slice(page * saved.pageSize, (page + 1) * saved.pageSize);
  }

  function signatureOf(row: R, cols: GridColumn<R>[]): string {
    return options.rowSignature ? options.rowSignature(row) : JSON.stringify([cols.map((c) => c.value(row)), options.rowAttrs?.(row) ?? null]);
  }

  function buildRow(row: R, cols: GridColumn<R>[]): HTMLTableRowElement {
    const key = options.rowKey(row);
    const tr = el("tr", [options.rowClass?.(row), key === selected ? "row-selected" : undefined].filter(Boolean).join(" ") || undefined);
    tr.dataset.key = key;
    tr.setAttribute("aria-selected", String(key === selected));
    for (const [name, value] of Object.entries(options.rowAttrs?.(row) ?? {})) tr.dataset[name] = value;
    for (const col of cols) {
      const content = col.render ? col.render(row) : String(col.value(row) ?? "—");
      const td = el("td", col.numeric ? "num" : undefined, content);
      if (col.hint) {
        const hintOf = col.hint;
        td.dataset.hint = "true";
        cellHint.wire(td, () => hintOf(row));
        hintText.set(td, () => hintOf(row));
      }
      tr.append(td);
    }
    return tr;
  }

  function emptyRow(cols: GridColumn<R>[]): HTMLTableRowElement {
    const cell = el("td", "muted dg-empty", options.emptyText ?? t("grid.empty"));
    cell.colSpan = Math.max(1, cols.length);
    return el("tr", undefined, cell);
  }

  /** Linhas da página: reaproveita o nó das que não mudaram e atualiza só as que mudaram. */
  function buildBody(slice: R[], cols: GridColumn<R>[]): HTMLTableRowElement[] {
    const next = new Map<string, { tr: HTMLTableRowElement; signature: string }>();
    const rows = slice.map((row) => {
      const key = options.rowKey(row);
      const signature = signatureOf(row, cols);
      const old = rowCache.get(key);
      let tr: HTMLTableRowElement;
      if (old && old.signature === signature) {
        tr = old.tr;
        tr.classList.toggle("row-selected", key === selected);
        tr.setAttribute("aria-selected", String(key === selected));
      } else {
        const fresh = buildRow(row, cols);
        if (old) {
          old.tr.replaceChildren(...fresh.children);
          for (const [name, value] of Object.entries(fresh.dataset)) old.tr.dataset[name] = value ?? "";
          old.tr.className = fresh.className;
          tr = old.tr;
        } else {
          tr = fresh;
        }
      }
      next.set(key, { tr, signature });
      return tr;
    });
    rowCache = next;
    return rows.length ? rows : [emptyRow(cols)];
  }

  /** Atualiza aria-sort e a seta do cabeçalho já desenhado. Sem tabela na tela, devolve false. */
  function paintSortHeader(): boolean {
    const head = current?.tHead;
    if (!current || !head || !tableHost.contains(current)) return false;
    const sort = saved.sort;
    for (const th of head.querySelectorAll<HTMLTableCellElement>("th[data-col]")) {
      const button = th.querySelector<HTMLButtonElement>(":scope > .ti-sort");
      if (!button) continue;
      button.querySelector(":scope > svg")?.remove();
      if (sort && sort.key === th.dataset.col) {
        th.setAttribute("aria-sort", sort.dir === "asc" ? "ascending" : "descending");
        button.append(icon(sort.dir === "asc" ? ArrowUp : ArrowDown));
      } else {
        th.removeAttribute("aria-sort");
      }
    }
    return true;
  }

  /** Só as linhas mudaram (dados, filtro, página): a tabela, o cabeçalho e as linhas iguais ficam. */
  function renderRows(): void {
    const body = current?.tBodies[0];
    if (!current || !body || !tableHost.contains(current)) return renderTable();
    const rows = buildBody(pageSlice(), visible());
    const same = rows.length === body.rows.length && rows.every((tr, i) => body.rows[i] === tr);
    if (!same) body.replaceChildren(...rows);
    paintToolbar();
  }

  function renderTable(): void {
    const cols = visible();
    const left = tableHost.scrollLeft;
    const top = tableHost.scrollTop;
    const slice = pageSlice();
    const sort = saved.sort;

    const head = el("tr");
    for (const col of cols) {
      if (col.pinned || col.header) {
        // Coluna fixa ou com cabeçalho próprio: sem ordenar, redimensionar nem arrastar
        const th = el("th", "dg-pinned", col.header ? col.header() : el("span", undefined, t(col.label)));
        th.dataset.col = col.key;
        head.append(th);
        continue;
      }
      const button = el("button", "ti-sort", el("span", undefined, t(col.label)));
      button.type = "button";
      button.dataset.sort = col.key;
      const th = el("th", col.numeric ? "num" : undefined, button);
      th.dataset.col = col.key;
      if (sort?.key === col.key) {
        th.setAttribute("aria-sort", sort.dir === "asc" ? "ascending" : "descending");
        button.append(icon(sort.dir === "asc" ? ArrowUp : ArrowDown));
      }
      button.addEventListener("click", () => grid.toggleSort(col.key));
      const handle = el("span", "col-resize");
      handle.setAttribute("role", "separator");
      handle.draggable = false;
      handle.addEventListener("mousedown", (e) => startResize(th, col.key, e));
      handle.addEventListener("click", (e) => e.stopPropagation());
      handle.addEventListener("dblclick", (e) => {
        e.stopPropagation();
        saved.widths = Object.fromEntries(Object.entries(saved.widths).filter(([k]) => k !== col.key));
        persist();
        renderTable();
      });
      th.append(handle);
      th.draggable = true;
      th.addEventListener("dragstart", (e) => {
        e.dataTransfer?.setData("text/plain", col.key);
        if (e.dataTransfer) e.dataTransfer.effectAllowed = "move";
      });
      th.addEventListener("dragover", (e) => e.preventDefault());
      th.addEventListener("drop", (e) => {
        e.preventDefault();
        const from = e.dataTransfer?.getData("text/plain");
        if (from) grid.moveColumn(from, col.key);
      });
      head.append(th);
    }

    rowCache = new Map();
    const rows = buildBody(slice, cols);

    const table = el("table", "ti-table dg-table col-tools row-selectable", el("thead", undefined, head), el("tbody", undefined, ...rows));
    table.tabIndex = 0;
    // Nome da tabela para o leitor de tela: o mesmo que vai no arquivo exportado
    const tableName = options.exportOrigin?.().table;
    if (tableName) table.setAttribute("aria-label", tableName);
    if (options.tableClass) table.classList.add(...options.tableClass.split(" "));
    for (const [name, value] of Object.entries(options.tableAttrs ?? {})) table.dataset[name] = value;
    const sizes = cols.map((c) => saved.widths[c.key] ?? 0);
    const fixed = sizes.some((w) => w > 0);
    table.classList.toggle("col-fixed", fixed);
    if (fixed) {
      const group = el("colgroup");
      for (const col of cols) {
        const node = el("col");
        node.dataset.col = col.key;
        const width = saved.widths[col.key];
        if (width) node.style.width = `${width}px`;
        group.append(node);
      }
      table.prepend(group);
      if (sizes.every((w) => w > 0)) table.style.minWidth = `${sizes.reduce((sum, w) => sum + w, 0)}px`;
    }
    table.addEventListener("click", (event) => {
      const target = event.target as Element;
      if (target.closest("button, a, input, select, textarea, label")) return;
      const tr = target.closest("tbody tr") as HTMLTableRowElement | null;
      if (tr?.dataset.key !== undefined) {
        grid.select(tr.dataset.key);
        announceSelected(table);
      }
    });
    table.addEventListener("keydown", (event) => {
      if (event.key === "Escape") {
        cellHint.hide();
        grid.select(null);
        announcer.announce(null);
        return;
      }
      if (event.key !== "ArrowDown" && event.key !== "ArrowUp") return;
      const shown = pageSlice();
      if (!shown.length) return;
      event.preventDefault();
      const keys = shown.map(options.rowKey);
      const index = selected === null ? -1 : keys.indexOf(selected);
      const move = event.key === "ArrowDown" ? 1 : -1;
      const target = keys[index < 0 ? 0 : Math.max(0, Math.min(keys.length - 1, index + move))];
      if (target !== undefined) grid.select(target);
      table.querySelector<HTMLElement>(`tr[data-key="${CSS.escape(target ?? "")}"]`)?.scrollIntoView?.({ block: "nearest" });
      hintSelected(table);
      announceSelected(table);
    });
    table.addEventListener("focusout", (event) => {
      if (!table.contains(event.relatedTarget as Node | null)) cellHint.hide();
    });
    tableHost.replaceChildren(table);
    current = table;
    tableHost.scrollLeft = left;
    tableHost.scrollTop = top;
    paintToolbar();
  }

  function selectedRow(): R | null {
    return selected === null ? null : (data.find((row) => options.rowKey(row) === selected) ?? null);
  }

  const redraw = (): void => {
    ordered = null;
    renderTable();
  };

  const grid: DataGrid<R> = {
    root,
    setRows(rows) {
      data = rows;
      ordered = null;
      if (selected !== null && !options.keepMissingSelection && !data.some((row) => options.rowKey(row) === selected)) {
        // a linha sumiu na nova leitura: a seleção acaba e a Inspeção limpa
        selected = null;
        withoutReveal(() => options.onSelect?.(null, null));
      }
      ordered = null;
      renderRows();
      // a leitura é nova: a Inspeção mostra os dados atuais do mesmo item, sem reabrir o painel
      // que a pessoa fechou
      const key = selected;
      if (key !== null) withoutReveal(() => options.onSelect?.(selectedRow(), key));
    },
    setFilter(next) {
      filter = next;
      page = 0;
      ordered = null;
      renderRows();
    },
    rows: () => sorted().slice(),
    visibleColumns: visible,
    exportData() {
      const columns = visible().filter((c) => !c.noExport);
      return {
        headers: columns.map((c) => t(c.label)),
        rows: sorted().map((row) => columns.map((c) => (c.exportValue ? c.exportValue(row) : c.value(row)))),
      };
    },
    async exportAs(format) {
      if (!options.exportOrigin) return null;
      const { headers, rows } = grid.exportData();
      return saveTable(format, options.exportOrigin(), headers, rows, options.exportClient);
    },
    sort: () => saved.sort,
    toggleSort(key) {
      const current = saved.sort;
      const column = byKey(key);
      if (!column || column.pinned) return;
      if (current?.key !== key) saved.sort = { key, dir: column.numeric ? "desc" : "asc" };
      else if (current.dir === (column.numeric ? "desc" : "asc")) saved.sort = { key, dir: column.numeric ? "asc" : "desc" };
      else saved.sort = null;
      page = 0;
      persist();
      ordered = null;
      // Só a ordem mudou. O cabeçalho troca a seta no lugar e as linhas já desenhadas são
      // reaproveitadas na nova ordem; refazer a tabela inteira com 500 linhas passava de 200 ms.
      if (!paintSortHeader()) return renderTable();
      renderRows();
    },
    moveColumn(key, beforeKey) {
      const keys = visible().map((c) => c.key);
      const from = keys.indexOf(key);
      const to = keys.indexOf(beforeKey);
      if (from < 0 || to < 0 || from === to) return;
      keys.splice(from, 1);
      keys.splice(to, 0, key);
      // as escondidas guardam a posição que já tinham, no fim
      saved.order = [...keys, ...saved.order.filter((k) => !keys.includes(k))];
      persist();
      renderTable();
    },
    setWidth(key, width) {
      if (!byKey(key)) return;
      saved.widths[key] = Math.max(MIN_COLUMN_WIDTH, Math.round(width));
      persist();
      renderTable();
    },
    setColumnHidden(key, hidden) {
      if (!byKey(key) || byKey(key)?.pinned) return;
      const rest = visible().filter((c) => c.key !== key && !c.pinned).length;
      if (hidden && rest === 0) return; // sempre sobra uma coluna
      saved.hidden = hidden ? [...new Set([...saved.hidden, key])] : saved.hidden.filter((k) => k !== key);
      persist();
      renderTable();
    },
    page: () => page,
    pageCount,
    setPage(value) {
      page = Math.max(0, Math.min(pageCount() - 1, Math.floor(value)));
      renderRows();
    },
    pageSize: () => saved.pageSize,
    setPageSize(size) {
      if (!(PAGE_SIZES as readonly number[]).includes(size)) return;
      saved.pageSize = size;
      page = 0;
      persist();
      renderRows();
    },
    selectedKey: () => selected,
    select(key) {
      selected = key;
      for (const tr of tableHost.querySelectorAll<HTMLTableRowElement>("tbody tr[data-key]")) {
        const on = key !== null && tr.dataset.key === key;
        tr.classList.toggle("row-selected", on);
        tr.setAttribute("aria-selected", String(on));
      }
      options.onSelect?.(selectedRow(), key);
    },
    reset() {
      saved = { ...defaults, hidden: [...defaults.hidden], order: [], widths: {} };
      page = 0;
      persist();
      redraw();
    },
  };

  resetButton.addEventListener("click", () => grid.reset());
  sizeSelect.addEventListener("change", () => grid.setPageSize(Number(sizeSelect.value)));
  prev.addEventListener("click", () => grid.setPage(page - 1));
  next.addEventListener("click", () => grid.setPage(page + 1));
  bind(root, () => redraw());
  return grid;
}
