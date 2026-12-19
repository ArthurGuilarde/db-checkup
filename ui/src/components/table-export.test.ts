import { readdirSync, readFileSync, statSync } from "node:fs";
import { join } from "node:path";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import type { StatementResult } from "../bridge/commands";
import { setLanguage } from "../i18n";
import { fakeClient } from "../test/helpers";
import { createDataGrid, type GridColumn } from "./data-grid";
import { createResultGrid } from "./result-grid";
import { configureTableExport, createDomTableExport, diagnosticsModule, exportFilename, originLines } from "./table-export";

interface Row {
  id: number;
  name: string;
  secret: string;
}

const columns: GridColumn<Row>[] = [
  { key: "id", label: "clients.col.pid", numeric: true, value: (r) => r.id },
  { key: "name", label: "clients.col.user", value: (r) => r.name },
  { key: "secret", label: "clients.col.actions", value: () => "x", noExport: true },
];
const rows: Row[] = [
  { id: 1, name: "bravo", secret: "" },
  { id: 2, name: "alfa", secret: "" },
  { id: 3, name: "charlie", secret: "" },
];

type SaveParams = { filename: string; format: string; headers: string[]; rows: unknown[][]; origin: string[][]; sheet: string };

function saver() {
  return fakeClient({ "report.save_table": () => ({ ok: true, result: { path: "/tmp/x.csv", cancelled: false } }) } as never);
}

const saves = (calls: [string, unknown][]): SaveParams[] => calls.filter(([c]) => c === "report.save_table").map(([, p]) => p as SaveParams);
const press = (root: ParentNode, selector: string): void => {
  const node = root.querySelector<HTMLElement>(selector);
  if (!node) throw new Error(`sem ${selector}`);
  node.click();
};

beforeEach(() => window.localStorage.clear());
afterEach(() => {
  setLanguage("pt");
  configureTableExport({ activeConnection: () => null });
  document.body.replaceChildren();
});

/** Arquivos .ts do app (sem os testes), para conferir que nenhuma grade ficou sem Exportar. */
function sourceFiles(dir: string): string[] {
  return readdirSync(dir).flatMap((name) => {
    const path = join(dir, name);
    if (statSync(path).isDirectory()) return sourceFiles(path);
    return name.endsWith(".ts") && !name.endsWith(".test.ts") ? [path] : [];
  });
}

describe("Exportar CSV em todas as grades, com a origem", () => {
  it("Toda grade do app (createDataGrid e createResultGrid) informa a origem e oferece Exportar", () => {
    const root = join(__dirname, "..");
    const missing: string[] = [];
    for (const file of sourceFiles(root)) {
      const text = readFileSync(file, "utf8");
      for (const call of ["createDataGrid<", "createResultGrid("]) {
        let at = text.indexOf(call);
        while (at >= 0) {
          // a chamada vai até o fechamento das opções; 1500 caracteres cobrem as maiores
          const chunk = text.slice(at, at + 1500);
          const isDefinition = text.slice(Math.max(0, at - 16), at).includes("function ");
          const isType = text.slice(Math.max(0, at - 16), at).includes("typeof ");
          if (!isDefinition && !isType && !chunk.includes("exportOrigin")) missing.push(`${file.slice(root.length)}:${text.slice(0, at).split("\n").length}`);
          at = text.indexOf(call, at + call.length);
        }
      }
    }
    expect(missing).toEqual([]);
  });

  it("Exportar CSV grava as linhas filtradas, na ordem e com as colunas visíveis, de todas as páginas", async () => {
    const { client, calls } = saver();
    configureTableExport({ activeConnection: () => "Produção PG" });
    const grid = createDataGrid<Row>({
      id: "x",
      columns,
      rowKey: (r) => String(r.id),
      defaultSort: { key: "name", dir: "asc" },
      exportOrigin: () => ({ module: diagnosticsModule("clients"), table: "Sessões conectadas" }),
      exportClient: client,
    });
    grid.setRows(rows);
    grid.setFilter((r) => r.id !== 3);
    grid.setPageSize(25);
    document.body.append(grid.root);
    expect(grid.root.querySelector<HTMLElement>(".dg-export")?.hidden).toBe(false);
    press(grid.root, '[data-action="export-grid"]');
    expect(grid.root.querySelector<HTMLElement>(".dg-export-menu")?.dataset.popoverOpen).toBe("true");
    press(grid.root, '[data-action="export-csv"]');
    await vi.waitFor(() => expect(saves(calls)).toHaveLength(1));
    const save = saves(calls)[0];
    expect(save?.format).toBe("csv");
    expect(save?.headers).toEqual(["Sessão", "Usuário"]);
    expect(save?.rows).toEqual([
      [2, "alfa"],
      [1, "bravo"],
    ]);
    expect(grid.root.querySelector<HTMLElement>(".dg-export-menu")?.dataset.popoverOpen).toBeUndefined();
  });

  it("O arquivo diz de onde saiu (módulo, tabela, conexão) no topo e no nome", async () => {
    const { client, calls } = saver();
    configureTableExport({ activeConnection: () => "Produção PG" });
    const grid = createDataGrid<Row>({
      id: "y",
      columns,
      rowKey: (r) => String(r.id),
      exportOrigin: () => ({ module: diagnosticsModule("clients"), table: "Sessões conectadas" }),
      exportClient: client,
    });
    grid.setRows(rows);
    press(grid.root, '[data-action="export-xlsx"]');
    await vi.waitFor(() => expect(saves(calls)).toHaveLength(1));
    const save = saves(calls)[0];
    expect(save?.format).toBe("xlsx");
    expect(save?.sheet).toBe("Sessões conectadas");
    const origin = Object.fromEntries(save?.origin.map(([k, v]) => [k, v]) ?? []);
    expect(origin).toMatchObject({ "Exportado de": "DB-Checkup", Módulo: "Diagnóstico › Sessões", Tabela: "Sessões conectadas", Conexão: "Produção PG", Linhas: "3" });
    expect(origin["Exportado em"]).toBeTruthy();
    expect(save?.filename).toMatch(/^producao-pg_diagnostico-sessoes_sessoes-conectadas_\d{4}-\d{2}-\d{2}$/);
  });

  it("Filtros e detalhes entram na origem; filtro com slug entra no nome", () => {
    const now = new Date("2026-12-18T10:00:00Z");
    const origin = {
      module: "Diagnóstico › Inventário",
      table: "Tabelas",
      connection: "Loja",
      filters: [{ label: "Selo de uso: Só ativas", slug: "active" }],
      details: [{ label: "SQL", value: "select 1" }],
    };
    expect(exportFilename(origin, now)).toBe("loja_diagnostico-inventario_tabelas_active_2026-12-18");
    const lines = originLines(origin, 7, now);
    expect(lines).toContainEqual(["Filtros", "Selo de uso: Só ativas"]);
    expect(lines).toContainEqual(["SQL", "select 1"]);
    expect(lines).toContainEqual(["Linhas", "7"]);
  });

  it("Textos e origem em inglês quando o app está em inglês", () => {
    setLanguage("en");
    const lines = originLines({ module: diagnosticsModule("locks"), table: "Blocking sessions", connection: null }, 1);
    expect(lines[0]).toEqual(["Exported from", "DB-Checkup"]);
    expect(lines[1]).toEqual(["Module", "Diagnostics › Locks"]);
    const grid = createDataGrid<Row>({ id: "z", columns, rowKey: (r) => String(r.id), exportOrigin: () => ({ module: "m", table: "t" }) });
    expect(grid.root.querySelector('[data-action="export-grid"]')?.textContent).toBe("Export");
  });

  it("grade sem origem não mostra Exportar", () => {
    const grid = createDataGrid<Row>({ id: "w", columns, rowKey: (r) => String(r.id) });
    expect(grid.root.querySelector<HTMLElement>(".dg-export")?.hidden).toBe(true);
  });

  it("O resultado do Editor SQL exporta colunas e linhas como vieram do banco", async () => {
    const { client, calls } = saver();
    const result: StatementResult = { sql: "select id, nome from t", columns: ["id", "nome"], rows: [[1, "a"], [2, null]], row_count: 2, truncated: false, duration_ms: 1 } as StatementResult;
    const grid = createResultGrid(result, {
      exportOrigin: () => ({ module: "Editor SQL", table: "Resultado da consulta", connection: "Loja", details: [{ label: "SQL", value: result.sql }] }),
      exportClient: client,
    });
    press(grid.root, '[data-action="export-csv"]');
    await vi.waitFor(() => expect(saves(calls)).toHaveLength(1));
    const save = saves(calls)[0];
    expect(save?.headers).toEqual(["id", "nome"]);
    expect(save?.rows).toEqual([
      [1, "a"],
      [2, null],
    ]);
    expect(save?.origin).toContainEqual(["SQL", "select id, nome from t"]);
    expect(save?.filename).toMatch(/^loja_editor-sql_resultado-da-consulta_/);
  });

  it("Tabela montada à mão (histórico de clientes) exporta o texto das células", async () => {
    const { client, calls } = saver();
    const table = document.createElement("table");
    table.innerHTML = "<thead><tr><th>Hora</th><th>Sessões</th></tr></thead><tbody><tr><td>10:00</td><td> 3 </td></tr><tr><td>10:15</td><td></td></tr></tbody>";
    const menu = createDomTableExport(table, () => ({ module: "Diagnóstico › Clientes", table: "Histórico" }), client);
    press(menu, '[data-action="export-csv"]');
    await vi.waitFor(() => expect(saves(calls)).toHaveLength(1));
    expect(saves(calls)[0]?.headers).toEqual(["Hora", "Sessões"]);
    expect(saves(calls)[0]?.rows).toEqual([
      ["10:00", "3"],
      ["10:15", null],
    ]);
  });
});
