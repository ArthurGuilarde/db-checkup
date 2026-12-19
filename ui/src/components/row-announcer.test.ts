import { afterEach, describe, expect, it } from "vitest";
import { setLanguage } from "../i18n";
import { createDataGrid } from "./data-grid";
import { el } from "./dom";
import { rowSelection } from "./row-select";

afterEach(() => {
  document.body.replaceChildren();
  setLanguage("pt");
});

type Row = { pid: number; user: string };
const rows: Row[] = [
  { pid: 4512, user: "app" },
  { pid: 77, user: "report" },
  { pid: 9, user: "etl" },
];

function grid() {
  const g = createDataGrid<Row>({
    id: "ann",
    columns: [
      { key: "pid", label: "clients.col.pid", numeric: true, value: (r) => r.pid },
      { key: "user", label: "clients.col.user", value: (r) => r.user },
    ],
    rowKey: (r) => String(r.pid),
    defaultSort: { key: "pid", dir: "desc" },
    exportOrigin: () => ({ module: "Diagnóstico › Sessões", table: "Sessões conectadas" }),
  });
  document.body.append(g.root);
  g.setRows(rows);
  const table = g.root.querySelector("table") as HTMLTableElement;
  const status = g.root.querySelector('[role="status"]') as HTMLElement;
  return { g, table, status };
}
const key = (node: Element, name: string): void => {
  node.dispatchEvent(new KeyboardEvent("keydown", { key: name, bubbles: true }));
};

describe("Seleção de linha anunciada", () => {
  it("Uma região role=status escondida da vista diz a linha escolhida, a posição e o primeiro valor", () => {
    const { table, status } = grid();
    expect(status.classList.contains("sr-only")).toBe(true);
    expect(status.hidden).toBe(false);
    expect(status.textContent).toBe("");
    key(table, "ArrowDown");
    expect(status.textContent).toBe("Linha 1 de 3: 4512");
    key(table, "ArrowDown");
    expect(status.textContent).toBe("Linha 2 de 3: 77");
    (table.querySelector('tr[data-key="9"] td:nth-child(2)') as HTMLElement).click();
    expect(status.textContent).toBe("Linha 3 de 3: 9");
    key(table, "Escape");
    expect(status.textContent).toBe("");
  });

  it("A releitura dos dados e a seleção feita pela tela não anunciam", () => {
    const { g, status } = grid();
    g.select("77");
    expect(status.textContent).toBe("");
    g.setRows([...rows, { pid: 5, user: "x" }]);
    expect(status.textContent).toBe("");
  });

  it("A tabela tem nome (o mesmo da exportação)", () => {
    const { table } = grid();
    expect(table.getAttribute("aria-label")).toBe("Sessões conectadas");
  });

  it("Em inglês, e a troca de idioma refaz o anúncio", () => {
    const { table, status } = grid();
    key(table, "ArrowDown");
    setLanguage("en");
    expect(status.textContent).toBe("Row 1 of 3: 4512");
  });

  it("As tabelas montadas à mão (rowSelection) também anunciam", () => {
    const tbody = el("tbody", undefined, ...["a", "b"].map((k) => {
      const tr = el("tr", undefined, el("td", undefined, `item ${k}`));
      tr.dataset.k = k;
      return tr;
    }));
    const table = el("table", undefined, tbody);
    document.body.append(el("div", undefined, table));
    const selection = rowSelection((r) => r.dataset.k, () => {});
    selection.attach(table);
    key(table, "ArrowDown");
    const status = table.nextElementSibling as HTMLElement;
    expect(status.getAttribute("role")).toBe("status");
    expect(status.textContent).toBe("Linha 1 de 2: item a");
  });
});
