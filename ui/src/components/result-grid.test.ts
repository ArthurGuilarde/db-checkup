import { afterEach, describe, expect, it, vi } from "vitest";
import type { StatementResult } from "../bridge/commands";
import { setLanguage } from "../i18n";
import { expectOnlyLanguageTexts } from "../test/helpers";
import { createResultGrid, toTsv } from "./result-grid";

function must<T>(value: T | null | undefined): T {
  if (value === null || value === undefined) throw new Error("elemento esperado não encontrado");
  return value;
}

const result: StatementResult = {
  sql: "SELECT",
  columns: ["id", "name"],
  rows: [
    [1, "a\tb"],
    [2, null],
  ],
  row_count: 2,
  truncated: false,
  duration_ms: 1,
  error: null,
};

afterEach(() => {
  setLanguage("pt");
  document.body.replaceChildren();
  vi.restoreAllMocks();
});

describe("grade de resultados", () => {
  it("TSV sem tabulação dentro da célula e NULL vazio", () => {
    expect(toTsv(result.columns, result.rows)).toBe("id\tname\n1\ta b\n2\t");
  });

  it("mostra número da linha, NULL e seleciona célula e linha", () => {
    const grid = createResultGrid(result);
    document.body.append(grid.root);
    expect(grid.root.querySelectorAll("tbody tr")).toHaveLength(2);
    expect(grid.root.querySelector(".sql-null")?.textContent).toBe("NULL");
    const copyCell = must(grid.root.querySelector<HTMLButtonElement>("[data-action=copy-cell]"));
    expect(copyCell.disabled).toBe(true);
    must(grid.root.querySelector<HTMLElement>("td[data-row='0'][data-col='1']")).click();
    expect(grid.selectionText()).toBe("a b");
    expect(copyCell.disabled).toBe(false);
    expect(grid.root.querySelectorAll(".is-selected")).toHaveLength(1);
    must(grid.root.querySelector<HTMLElement>("th[data-row='1']")).click();
    expect(grid.selectionText()).toBe("2\t");
    expect(copyCell.disabled).toBe(true);
    expect(grid.root.querySelectorAll(".is-selected")).toHaveLength(3);
    expectOnlyLanguageTexts(grid.root);
  });

  it("copia célula, linha e tudo pelos botões e pelo Ctrl+C", async () => {
    const writes: string[] = [];
    Object.defineProperty(navigator, "clipboard", {
      configurable: true,
      value: { writeText: (text: string) => (writes.push(text), Promise.resolve()) },
    });
    const grid = createResultGrid(result);
    document.body.append(grid.root);
    grid.select(0, 0);
    must(grid.root.querySelector<HTMLButtonElement>("[data-action=copy-cell]")).click();
    must(grid.root.querySelector<HTMLButtonElement>("[data-action=copy-row]")).click();
    must(grid.root.querySelector<HTMLButtonElement>("[data-action=copy-all]")).click();
    must(grid.root.querySelector<HTMLElement>(".sql-grid-wrap")).dispatchEvent(
      new KeyboardEvent("keydown", { key: "c", ctrlKey: true, bubbles: true }),
    );
    await new Promise((resolve) => setTimeout(resolve, 0));
    expect(writes).toEqual(["1", "1\ta b", "id\tname\n1\ta b\n2\t", "1"]);
  });
});

describe("edição na grade", () => {
  const info = {
    editable: true,
    reason: "",
    schema: "public",
    table: "t",
    key: ["id"],
    columns: [
      { name: "id", type: "integer", readonly: false, nullable: false },
      { name: "name", type: "text", readonly: false, nullable: true },
    ],
  };

  function editable(onSave = vi.fn()) {
    const grid = createResultGrid(result);
    document.body.append(grid.root);
    grid.enableEditing({ info, onSave });
    return { grid, onSave };
  }

  it("sem edição ligada não mostra botões nem muda células", () => {
    const grid = createResultGrid(result);
    expect(grid.root.querySelector("[data-action=save-edits]")).toBeNull();
    expect(grid.changes()).toBeNull();
  });

  it("editar uma célula marca a mudança com a chave original; voltar ao valor antigo desfaz", () => {
    const { grid } = editable();
    grid.setCell(1, 1, "novo");
    expect(grid.root.querySelector("td[data-row='1'][data-col='1']")?.textContent).toBe("novo");
    expect(grid.root.querySelector(".sql-cell-edited")).not.toBeNull();
    expect(grid.changes()).toEqual({ updates: [{ key: { id: 2 }, set: { name: "novo" } }], inserts: [], deletes: [] });
    expect(grid.pendingCount()).toBe(1);
    grid.discard();
    grid.setCell(0, 1, null);
    expect(grid.changes()?.updates[0]).toEqual({ key: { id: 1 }, set: { name: null } });
    grid.discard();
    expect(grid.changes()).toBeNull();
    expect(grid.root.querySelector("td[data-row='1'][data-col='1']")?.textContent).toBe("NULL");
    // digitar o mesmo valor que já estava não é mudança
    grid.setCell(0, 0, "1");
    expect(grid.changes()).toBeNull();
  });

  it("duplo clique abre o campo, Enter confirma e Esc cancela", () => {
    const { grid } = editable();
    const cell = must(grid.root.querySelector<HTMLElement>("td[data-row='0'][data-col='1']"));
    cell.dispatchEvent(new MouseEvent("dblclick", { bubbles: true }));
    const input = must(cell.querySelector<HTMLInputElement>("input"));
    expect(input.value).toBe("a\tb");
    input.value = "zzz";
    input.dispatchEvent(new KeyboardEvent("keydown", { key: "Escape", bubbles: true }));
    expect(cell.textContent).toBe("a\tb");
    expect(grid.changes()).toBeNull();
    cell.dispatchEvent(new MouseEvent("dblclick", { bubbles: true }));
    const again = must(cell.querySelector<HTMLInputElement>("input"));
    again.value = "zzz";
    again.dispatchEvent(new KeyboardEvent("keydown", { key: "Enter", bubbles: true }));
    expect(grid.changes()?.updates).toEqual([{ key: { id: 1 }, set: { name: "zzz" } }]);
  });

  it("O Enter que confirma a composição de um IME não fecha a célula nem abre a edição", () => {
    const { grid } = editable();
    const cell = must(grid.root.querySelector<HTMLElement>("td[data-row='0'][data-col='1']"));
    cell.dispatchEvent(new MouseEvent("dblclick", { bubbles: true }));
    const input = must(cell.querySelector<HTMLInputElement>("input"));
    input.value = "日本";
    input.dispatchEvent(new KeyboardEvent("keydown", { key: "Enter", isComposing: true, bubbles: true }));
    expect(cell.querySelector("input")).toBe(input);
    expect(grid.changes()).toBeNull();
    input.dispatchEvent(new KeyboardEvent("keydown", { key: "Enter", bubbles: true }));
    expect(grid.changes()?.updates).toEqual([{ key: { id: 1 }, set: { name: "日本" } }]);
  });

  it("adiciona linha (só células preenchidas) e apaga linhas, com desfazer", () => {
    const { grid } = editable();
    grid.addRow();
    expect(grid.root.querySelectorAll("tbody tr")).toHaveLength(3);
    expect(grid.root.querySelector(".sql-row-new")).not.toBeNull();
    grid.setCell(2, 0, "9");
    grid.deleteRow(0);
    expect(grid.root.querySelector(".sql-row-deleted")).not.toBeNull();
    expect(grid.changes()).toEqual({
      updates: [],
      inserts: [{ values: { id: "9" } }],
      deletes: [{ key: { id: 1 } }],
    });
    grid.deleteRow(2);
    expect(grid.root.querySelectorAll("tbody tr")).toHaveLength(2);
    grid.deleteRow(0);
    expect(grid.changes()).toBeNull();
  });

  it("uma linha apagada não leva as edições dela; coluna binária não edita", () => {
    const binary = { ...info, columns: [...info.columns.slice(0, 1), { name: "name", type: "bytea", readonly: true, nullable: true }] };
    const grid = createResultGrid(result);
    document.body.append(grid.root);
    grid.enableEditing({ info: binary, onSave: vi.fn() });
    grid.setCell(0, 1, "x");
    expect(grid.changes()).toBeNull();
    const { grid: other } = editable();
    other.setCell(0, 1, "x");
    other.deleteRow(0);
    expect(other.changes()).toEqual({ updates: [], inserts: [], deletes: [{ key: { id: 1 } }] });
  });

  it("Ctrl+S e o botão Salvar entregam as mudanças", () => {
    const { grid, onSave } = editable();
    const wrap = must(grid.root.querySelector<HTMLElement>(".sql-grid-wrap"));
    wrap.dispatchEvent(new KeyboardEvent("keydown", { key: "s", ctrlKey: true, bubbles: true }));
    expect(onSave).not.toHaveBeenCalled();
    grid.setCell(0, 1, "x");
    wrap.dispatchEvent(new KeyboardEvent("keydown", { key: "s", ctrlKey: true, bubbles: true }));
    expect(onSave).toHaveBeenCalledOnce();
    must(grid.root.querySelector<HTMLButtonElement>("[data-action=save-edits]")).click();
    expect(onSave).toHaveBeenCalledTimes(2);
    expectOnlyLanguageTexts(grid.root);
  });
});
