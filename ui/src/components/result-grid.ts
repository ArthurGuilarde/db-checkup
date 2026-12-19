/** Grade de resultados do editor SQL: rolagem, seleção de célula/linha e copiar.
 * Com `enableEditing` vira uma grade editável: células, NULL, linhas novas e apagadas. */
import { Ban, Copy, Plus, Save, Trash2, Undo2 } from "lucide";
import type { BridgeClient } from "../bridge/client";
import type { EditChanges, EditInfo, EditValue, StatementResult } from "../bridge/commands";
import { bind, bindText, t, type MessageKey } from "../i18n";
import { el } from "./dom";
import { copyText } from "./finding";
import { icon } from "./icons";
import { createExportMenu, saveTable, type ExportCell, type ExportOrigin } from "./table-export";
import { showToast } from "./toast";
import { techName } from "./tech";

type Cell = StatementResult["rows"][number][number];

/** Células com mais texto que isto vieram cortadas do banco: não dá para editar. */
const MAX_EDITABLE_CHARS = 9_999;

/** Texto de uma célula como aparece na grade e no que é copiado. */
export function cellText(value: Cell): string {
  if (value === null) return "NULL";
  return String(value);
}

/** Uma célula para TSV: tabulação e quebra de linha viram espaço para não quebrar a grade colada. */
function tsvCell(value: Cell): string {
  return value === null ? "" : String(value).replace(/[\t\r\n]+/g, " ");
}

export function toTsv(columns: string[], rows: Cell[][], withHeader = true): string {
  const lines = rows.map((row) => row.map(tsvCell).join("\t"));
  return (withHeader ? [columns.join("\t"), ...lines] : lines).join("\n");
}

export interface GridEditing {
  info: EditInfo;
  /** Ctrl+S ou o botão Salvar, com as mudanças pendentes. */
  onSave: (changes: EditChanges) => void | Promise<void>;
}

export interface ResultGrid {
  root: HTMLElement;
  /** Texto do que está selecionado (célula ou linha), ou null. */
  selectionText(): string | null;
  select(row: number, column: number | null): void;
  /** Liga a edição (só quando a tabela é única e tem chave). */
  enableEditing(editing: GridEditing): void;
  /** Mudanças pendentes, ou null quando não há. */
  changes(): EditChanges | null;
  /** Quantas mudanças (células, linhas novas e apagadas) estão pendentes. */
  pendingCount(): number;
  /** Descarta as mudanças pendentes. */
  discard(): void;
  /** Muda o valor de uma célula (como se tivesse digitado); `null` = NULL. */
  setCell(row: number, column: number, value: string | null): void;
  addRow(): void;
  /** Marca a linha como apagada (ou tira uma linha nova). */
  deleteRow(row: number): void;
}

type NewRow = (string | null | undefined)[];

export interface ResultGridOptions {
  /** De onde vem o resultado: liga Exportar (CSV ou xlsx) com a origem no arquivo. */
  exportOrigin?(): ExportOrigin;
  exportClient?: BridgeClient;
}

export function createResultGrid(result: StatementResult, options: ResultGridOptions = {}): ResultGrid {
  let selected: { row: number; column: number | null } | null = null;
  const body = el("tbody");
  let cells: HTMLElement[][] = [];
  let rowHeads: HTMLElement[] = [];
  const original = result.rows.length;

  // estado da edição
  let editing: GridEditing | null = null;
  const edits = new Map<string, string | null>();
  const deleted = new Set<number>();
  let added: NewRow[] = [];
  const keyOf = (r: number, c: number): string => `${r}:${c}`;

  function valueAt(r: number, c: number): string | null | undefined | number | boolean {
    if (r < original) {
      const k = keyOf(r, c);
      return edits.has(k) ? (edits.get(k) ?? null) : (result.rows[r]?.[c] ?? null);
    }
    return added[r - original]?.[c];
  }

  function paintCell(r: number, c: number): void {
    const td = cells[r]?.[c];
    if (!td) return;
    const value = valueAt(r, c);
    const isNew = r >= original;
    td.className = "";
    if (value === null) td.classList.add("sql-null");
    if (value === undefined) td.classList.add("sql-default");
    if (r < original && edits.has(keyOf(r, c))) td.classList.add("sql-cell-edited");
    if (isNew && value !== undefined) td.classList.add("sql-cell-edited");
    if (selected && selected.row === r && (selected.column === null || selected.column === c)) {
      td.classList.add("is-selected");
    }
    const text = value === undefined ? "" : cellText(value);
    td.textContent = text;
    td.title = text.slice(0, 500);
  }

  function paintRow(r: number): void {
    const tr = cells[r]?.[0]?.parentElement;
    if (tr) {
      tr.classList.toggle("sql-row-deleted", deleted.has(r));
      tr.classList.toggle("sql-row-new", r >= original);
    }
    for (let c = 0; c < result.columns.length; c++) paintCell(r, c);
  }

  function renderBody(): void {
    cells = [];
    rowHeads = [];
    const total = original + added.length;
    const trs: HTMLElement[] = [];
    for (let r = 0; r < total; r++) {
      const head = el("th", "sql-rownum", r < original ? String(r + 1) : "+");
      head.scope = "row";
      head.dataset.row = String(r);
      rowHeads.push(head);
      const tds = result.columns.map((_, c) => {
        const td = el("td");
        td.dataset.row = String(r);
        td.dataset.col = String(c);
        return td;
      });
      cells.push(tds);
      trs.push(el("tr", undefined, head, ...tds));
    }
    body.replaceChildren(...trs);
    for (let r = 0; r < total; r++) paintRow(r);
  }

  const head = el(
    "tr",
    undefined,
    bindText(el("th", "sql-rownum"), "sqlEditor.rowNumber"),
    ...result.columns.map((c) => el("th", undefined, techName(c))),
  );
  const table = el("table", "ti-table sql-grid", el("thead", undefined, head), body);
  const wrap = el("div", "ti-table-wrap sql-grid-wrap", table);
  wrap.tabIndex = 0;

  const rowAt = (r: number): Cell[] => result.columns.map((_, c) => (valueAt(r, c) ?? null) as Cell);

  const copyCell = button("sqlEditor.copyCell", "copy-cell", () => {
    if (selected?.column !== null && selected) return tsvCell(rowAt(selected.row)[selected.column] ?? null);
    return null;
  });
  const copyRow = button("sqlEditor.copyRow", "copy-row", () => (selected ? toTsv(result.columns, [rowAt(selected.row)], false) : null));
  const copyAll = button("sqlEditor.copyAll", "copy-all", () => toTsv(result.columns, result.rows));

  // botões da edição, só entram em `enableEditing`
  const tools = el("div", "sql-grid-tools", bindText(el("span", "muted sql-grid-hint"), "sqlEditor.gridHint"), copyCell, copyRow, copyAll);
  // Exporta o resultado como veio do banco (sem as edições ainda não salvas)
  const exportOrigin = options.exportOrigin;
  if (exportOrigin) {
    tools.append(
      createExportMenu((format) => {
        void saveTable(format, exportOrigin(), [...result.columns], result.rows.map((row) => row.map((v) => v as ExportCell)), options.exportClient);
      }),
    );
  }
  const editTools: HTMLButtonElement[] = [];
  const pending = el("span", "sql-pending");

  function refresh(): void {
    for (const td of wrap.querySelectorAll(".is-selected")) td.classList.remove("is-selected");
    copyCell.disabled = !selected || selected.column === null;
    copyRow.disabled = !selected;
    if (editing) {
      for (const b of editTools) {
        if (b.dataset.action === "delete-row") b.disabled = !selected;
        if (b.dataset.action === "set-null") b.disabled = !selected || selected.column === null;
        if (b.dataset.action === "undo-edits" || b.dataset.action === "save-edits") b.disabled = grid.pendingCount() === 0;
      }
      pending.textContent = grid.pendingCount() ? t("sqlEditor.edit.pending", { count: String(grid.pendingCount()) }) : "";
    }
    if (!selected) return;
    const row = cells[selected.row] ?? [];
    if (selected.column === null) {
      rowHeads[selected.row]?.classList.add("is-selected");
      for (const td of row) td.classList.add("is-selected");
    } else row[selected.column]?.classList.add("is-selected");
  }

  function lockedReason(r: number, c: number): boolean {
    const column = editing?.info.columns.find((x) => x.name === result.columns[c]);
    if (!editing || !column || column.readonly) return true;
    if (deleted.has(r)) return true;
    const raw = r < original ? result.rows[r]?.[c] : null;
    return typeof raw === "string" && raw.length > MAX_EDITABLE_CHARS;
  }

  function setValue(r: number, c: number, value: string | null): void {
    if (r < original) {
      const raw = result.rows[r]?.[c] ?? null;
      const same = value === null ? raw === null : raw !== null && String(raw) === value;
      if (same) edits.delete(keyOf(r, c));
      else edits.set(keyOf(r, c), value);
    } else {
      const row = added[r - original];
      if (row) row[c] = value;
    }
    paintCell(r, c);
    refresh();
  }

  function beginEdit(r: number, c: number): void {
    const td = cells[r]?.[c];
    if (!editing || !td) return;
    if (lockedReason(r, c)) {
      showToast(t("sqlEditor.edit.locked"), { kind: "info", durationMs: 2000 });
      return;
    }
    const current = valueAt(r, c);
    const input = el("input", "sql-cell-input");
    input.type = "text";
    input.value = current === null || current === undefined ? "" : String(current);
    input.dataset.editing = "true";
    td.replaceChildren(input);
    td.classList.add("is-editing");
    input.focus();
    input.select();
    let done = false;
    const finish = (commit: boolean): void => {
      if (done) return;
      done = true;
      td.classList.remove("is-editing");
      if (commit) setValue(r, c, input.value);
      else paintCell(r, c);
      wrap.focus();
    };
    input.addEventListener("keydown", (event) => {
      event.stopPropagation();
      // Durante a composição de um IME (japonês, chinês…), o Enter confirma o texto, não a célula
      if (event.isComposing) return;
      if (event.key === "Enter") {
        event.preventDefault();
        finish(true);
      } else if (event.key === "Escape") {
        event.preventDefault();
        finish(false);
      } else if ((event.ctrlKey || event.metaKey) && event.key.toLowerCase() === "s") {
        event.preventDefault();
        finish(true);
        void save();
      }
    });
    input.addEventListener("blur", () => finish(true));
  }

  async function save(): Promise<void> {
    const changes = grid.changes();
    if (!editing || !changes) return;
    await editing.onSave(changes);
  }

  const grid: ResultGrid = {
    root: el("div", "sql-grid-block", tools, wrap),
    selectionText() {
      if (!selected) return null;
      if (selected.row >= original + added.length) return null;
      const row = rowAt(selected.row);
      return selected.column === null ? toTsv(result.columns, [row], false) : tsvCell(row[selected.column] ?? null);
    },
    select(row, column) {
      selected = { row, column };
      refresh();
    },
    enableEditing(next) {
      editing = next;
      grid.root.classList.add("is-editable");
      const make = (label: MessageKey, action: string, iconNode: typeof Plus, run: () => void, primary = false): HTMLButtonElement => {
        const b = el("button", primary ? "btn btn-small btn-primary" : "btn btn-small", icon(iconNode), bind(el("span"), (span) => (span.textContent = t(label))));
        b.type = "button";
        b.dataset.action = action;
        b.addEventListener("click", run);
        editTools.push(b);
        return b;
      };
      const saveButton = make("sqlEditor.edit.save", "save-edits", Save, () => void saveNow(), true);
      tools.append(
        el("span", "sql-tools-sep"),
        make("sqlEditor.edit.addRow", "add-row", Plus, () => grid.addRow()),
        make("sqlEditor.edit.deleteRow", "delete-row", Trash2, () => selected && grid.deleteRow(selected.row)),
        make("sqlEditor.edit.setNull", "set-null", Ban, () => {
          if (selected && selected.column !== null) grid.setCell(selected.row, selected.column, null);
        }),
        make("sqlEditor.edit.undo", "undo-edits", Undo2, () => grid.discard()),
        saveButton,
        pending,
      );
      refresh();
    },
    changes() {
      if (!editing) return null;
      const key = editing.info.key;
      const keyIndexes = key.map((name) => result.columns.indexOf(name));
      const keyOfRow = (r: number): Record<string, EditValue> =>
        Object.fromEntries(key.map((name, i) => [name, (result.rows[r]?.[keyIndexes[i] ?? -1] ?? null) as EditValue]));
      const out: EditChanges = { updates: [], inserts: [], deletes: [] };
      for (const r of [...deleted].sort((a, b) => a - b)) out.deletes.push({ key: keyOfRow(r) });
      const byRow = new Map<number, Record<string, EditValue>>();
      for (const [k, value] of edits) {
        const [rs, cs] = k.split(":");
        const r = Number(rs);
        if (deleted.has(r)) continue;
        const set = byRow.get(r) ?? {};
        set[result.columns[Number(cs)] ?? ""] = value;
        byRow.set(r, set);
      }
      for (const [r, set] of [...byRow].sort((a, b) => a[0] - b[0])) out.updates.push({ key: keyOfRow(r), set });
      for (const row of added) {
        const values: Record<string, EditValue> = {};
        row.forEach((value, c) => {
          if (value !== undefined) values[result.columns[c] ?? ""] = value;
        });
        out.inserts.push({ values });
      }
      return out.updates.length || out.inserts.length || out.deletes.length ? out : null;
    },
    pendingCount() {
      return deleted.size + added.length + new Set([...edits.keys()].map((k) => k.split(":")[0])).size;
    },
    discard() {
      edits.clear();
      deleted.clear();
      added = [];
      renderBody();
      if (selected && selected.row >= original) selected = null;
      refresh();
    },
    setCell(row, column, value) {
      if (!editing || lockedReason(row, column)) {
        if (editing) showToast(t("sqlEditor.edit.locked"), { kind: "info", durationMs: 2000 });
        return;
      }
      setValue(row, column, value);
    },
    addRow() {
      if (!editing) return;
      added.push(result.columns.map(() => undefined));
      renderBody();
      selected = { row: original + added.length - 1, column: 0 };
      refresh();
      wrap.scrollTop = wrap.scrollHeight;
    },
    deleteRow(row) {
      if (!editing) return;
      if (row >= original) {
        added.splice(row - original, 1);
        selected = null;
        renderBody();
      } else {
        if (deleted.has(row)) deleted.delete(row);
        else deleted.add(row);
        paintRow(row);
      }
      refresh();
    },
  };

  async function saveNow(): Promise<void> {
    await save();
  }

  table.addEventListener("click", (event) => {
    const target = (event.target as HTMLElement).closest<HTMLElement>("td[data-row], th[data-row]");
    if (!target || target.querySelector("input")) return;
    const row = Number(target.dataset.row);
    grid.select(row, target.dataset.col === undefined ? null : Number(target.dataset.col));
    wrap.focus();
  });
  table.addEventListener("dblclick", (event) => {
    const target = (event.target as HTMLElement).closest<HTMLElement>("td[data-row][data-col]");
    if (target) beginEdit(Number(target.dataset.row), Number(target.dataset.col));
  });
  wrap.addEventListener("keydown", (event) => {
    const mod = event.ctrlKey || event.metaKey;
    if (mod && event.key.toLowerCase() === "c") {
      const text = grid.selectionText();
      if (text === null) return;
      event.preventDefault();
      void copyAndTell(text);
      return;
    }
    if (!editing) return;
    if (mod && event.key.toLowerCase() === "s") {
      event.preventDefault();
      void saveNow();
    } else if ((event.key === "Enter" || event.key === "F2") && !event.isComposing && selected && selected.column !== null) {
      event.preventDefault();
      beginEdit(selected.row, selected.column);
    } else if (event.key === "Delete" && selected && selected.column === null) {
      event.preventDefault();
      grid.deleteRow(selected.row);
    }
  });

  renderBody();
  refresh();
  return grid;
}

async function copyAndTell(text: string): Promise<void> {
  const ok = await copyText(text);
  showToast(t(ok ? "sqlEditor.copied" : "sqlEditor.copyFailed"), { kind: ok ? "success" : "error", durationMs: 1500 });
}

function button(label: "sqlEditor.copyCell" | "sqlEditor.copyRow" | "sqlEditor.copyAll", action: string, text: () => string | null): HTMLButtonElement {
  const node = el("button", "btn btn-small", icon(Copy), bind(el("span"), (span) => (span.textContent = t(label))));
  node.type = "button";
  node.dataset.action = action;
  node.addEventListener("click", () => {
    const value = text();
    if (value !== null) void copyAndTell(value);
  });
  return node;
}
