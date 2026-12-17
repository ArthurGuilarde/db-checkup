import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { columnTools, MIN_WIDTH } from "./column-tools";

function must<T>(value: T | null | undefined): T {
  if (value === null || value === undefined)
    throw new Error("elemento ausente");
  return value;
}

function makeTable(): HTMLTableElement {
  const table = document.createElement("table");
  table.innerHTML =
    "<thead><tr><th>Nome</th><th>Estado</th><th>Tempo</th></tr></thead>" +
    "<tbody><tr><td>a</td><td>idle</td><td>1</td></tr><tr><td>b</td><td>active</td><td>2</td></tr></tbody>";
  document.body.append(table);
  for (const th of table.querySelectorAll("th")) {
    th.getBoundingClientRect = () => ({ width: 100 }) as DOMRect;
  }
  return table;
}

const headers = (table: HTMLTableElement) =>
  [...(must(table.tHead).rows[0]?.cells ?? [])].map((c) => c.textContent);
const firstRow = (table: HTMLTableElement) =>
  [...(table.tBodies[0]?.rows[0]?.cells ?? [])].map((c) => c.textContent);

function drop(target: Element, from: number): void {
  const event = new Event("drop", { bubbles: true, cancelable: true });
  Object.assign(event, {
    dataTransfer: { getData: () => String(from), setData: () => undefined },
  });
  target.dispatchEvent(event);
}

beforeEach(() => window.localStorage.clear());
afterEach(() => document.body.replaceChildren());

describe("colunas das grades", () => {
  it("arrastar a borda muda a largura e a preferência volta na próxima montagem", () => {
    const tools = columnTools("teste");
    const table = makeTable();
    tools.apply(table);
    const handle = must(
      table.querySelectorAll<HTMLElement>("th .col-resize")[1],
    );
    handle.dispatchEvent(
      new MouseEvent("mousedown", {
        clientX: 100,
        bubbles: true,
        cancelable: true,
      }),
    );
    document.dispatchEvent(new MouseEvent("mousemove", { clientX: 160 }));
    document.dispatchEvent(new MouseEvent("mouseup"));
    const cols = [...table.querySelectorAll("col")].map((c) => c.style.width);
    expect(cols).toEqual(["100px", "160px", "100px"]);
    // outra montagem da mesma grade (nova leitura) mantém a largura
    document.body.replaceChildren();
    const again = makeTable();
    columnTools("teste").apply(again);
    expect(
      [...again.querySelectorAll("col")].map((c) => c.style.width),
    ).toEqual(["100px", "160px", "100px"]);
  });

  it("a largura nunca fica menor que o mínimo", () => {
    const table = makeTable();
    columnTools("min").apply(table);
    must(
      table.querySelectorAll<HTMLElement>("th .col-resize")[0],
    ).dispatchEvent(
      new MouseEvent("mousedown", {
        clientX: 100,
        bubbles: true,
        cancelable: true,
      }),
    );
    document.dispatchEvent(new MouseEvent("mousemove", { clientX: -500 }));
    document.dispatchEvent(new MouseEvent("mouseup"));
    expect(table.querySelector("col")?.style.width).toBe(`${MIN_WIDTH}px`);
  });

  it("arrastar o cabeçalho muda a ordem em cabeçalho e linhas, e fica lembrada", () => {
    const table = makeTable();
    columnTools("ordem").apply(table);
    drop(must(must(table.tHead).rows[0]?.cells[0]), 2); // Tempo vai para a primeira posição
    expect(headers(table)).toEqual(["Tempo", "Nome", "Estado"]);
    expect(firstRow(table)).toEqual(["1", "a", "idle"]);
    document.body.replaceChildren();
    const again = makeTable();
    columnTools("ordem").apply(again);
    expect(headers(again)).toEqual(["Tempo", "Nome", "Estado"]);
    expect(firstRow(again)).toEqual(["1", "a", "idle"]);
  });

  it("duplo clique na borda ajusta ao conteúdo", () => {
    const table = makeTable();
    columnTools("ajuste").apply(table);
    for (const cell of table.querySelectorAll<HTMLElement>("td:nth-child(2)")) {
      Object.defineProperty(cell, "scrollWidth", { value: 180 });
    }
    must(
      table.querySelectorAll<HTMLElement>("th .col-resize")[1],
    ).dispatchEvent(new MouseEvent("dblclick", { bubbles: true }));
    expect(table.querySelectorAll("col")[1]?.style.width).toBe("204px");
  });

  it("Restaurar colunas volta à ordem e às larguras originais", () => {
    const tools = columnTools("reset");
    const table = makeTable();
    tools.apply(table);
    drop(must(must(table.tHead).rows[0]?.cells[0]), 2);
    must(
      table.querySelectorAll<HTMLElement>("th .col-resize")[0],
    ).dispatchEvent(
      new MouseEvent("mousedown", {
        clientX: 0,
        bubbles: true,
        cancelable: true,
      }),
    );
    document.dispatchEvent(new MouseEvent("mousemove", { clientX: 40 }));
    document.dispatchEvent(new MouseEvent("mouseup"));
    tools.resetButton.click();
    expect(headers(table)).toEqual(["Nome", "Estado", "Tempo"]);
    expect(table.querySelector("col")).toBeNull();
    expect(window.localStorage.getItem("dbcheckup.ui.cols.reset")).toBe(
      '{"order":[],"widths":{}}',
    );
  });

  it("preferência estragada ou sem armazenamento não quebra a grade", () => {
    window.localStorage.setItem("dbcheckup.ui.cols.ruim", "{nao-json");
    const table = makeTable();
    columnTools("ruim").apply(table);
    expect(headers(table)).toEqual(["Nome", "Estado", "Tempo"]);
    vi.spyOn(Storage.prototype, "getItem").mockImplementation(() => {
      throw new Error("sem armazenamento");
    });
    const other = makeTable();
    columnTools("outra").apply(other);
    expect(headers(other)).toEqual(["Nome", "Estado", "Tempo"]);
    vi.restoreAllMocks();
  });
});
