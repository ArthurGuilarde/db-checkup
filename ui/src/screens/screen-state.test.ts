import { afterEach, describe, expect, it, vi } from "vitest";
import type { ConnectionRecord } from "../bridge/commands";
import { createLayout } from "../components/layout";
import { createScreenCache } from "../components/screen-cache";
import { setLanguage } from "../i18n";
import { diagnosticsResult, schemaResult, tablesIndexesResult } from "../test/fixtures";
import { fakeClient, type Handler } from "../test/helpers";
import { createDiagnosticsScreen } from "./diagnostics";
import { createErDiagramScreen } from "./er-diagram";
import { createSqlEditorScreen } from "./sql-editor";

afterEach(() => {
  setLanguage("pt");
  document.body.replaceChildren();
});

const tick = () => new Promise((resolve) => setTimeout(resolve, 0));
const base: ConnectionRecord = diagnosticsResult().connection;
const records: ConnectionRecord[] = [base, { ...base, id: 2, name: "Conn 2" }];

describe("Cache de estado por conexão", () => {
  it("O cache é só memória e descarta conexões que sumiram", () => {
    const cache = createScreenCache<string>();
    cache.set(1, "a");
    cache.set(2, "b");
    cache.keepOnly([2]);
    expect(cache.has(1)).toBe(false);
    expect(cache.get(2)).toBe("b");
    cache.clear();
    expect(cache.has(2)).toBe(false);
  });
});

describe("Diagnóstico", () => {
  function setup() {
    const layout = createLayout();
    document.body.append(layout.root);
    const { client, calls } = fakeClient({
      "inventory.tables_indexes": () => ({ ok: true, result: tablesIndexesResult() }),
      "access.list": () => ({ ok: true, result: {} }),
    } as Record<string, Handler>);
    const screen = createDiagnosticsScreen(layout, client, () => records, { askPassword: vi.fn() });
    return { layout, screen, calls };
  }
  const reads = (calls: [string, unknown][]) => calls.filter(([c]) => c === "inventory.tables_indexes");

  it("Ir e voltar mantém a aba aberta e o resultado, sem nova leitura", async () => {
    const { layout, screen, calls } = setup();
    screen.show(1);
    await vi.waitFor(() => expect(layout.main.querySelector(".ti-table")).not.toBeNull());
    layout.main.querySelector<HTMLElement>('[data-tab="overview"]')?.click();
    const card = layout.main.querySelector(".diag-card");
    // sai para outra tela e volta
    layout.main.replaceChildren(document.createElement("p"));
    screen.show(1);
    expect(layout.main.querySelector(".diag-card")).toBe(card);
    expect(layout.main.querySelector('[data-tab="overview"]')?.getAttribute("aria-selected")).toBe("true");
    layout.main.querySelector<HTMLElement>('[data-tab="tables-indexes"]')?.click();
    expect(layout.main.querySelector(".ti-table")).not.toBeNull();
    expect(reads(calls)).toHaveLength(1);
  });

  it("Cada conexão tem o seu estado; trocar e voltar não perde o da primeira", async () => {
    const { layout, screen, calls } = setup();
    screen.show(1, "tables-indexes");
    await vi.waitFor(() => expect(layout.main.querySelector(".ti-table")).not.toBeNull());
    const first = layout.main.querySelector(".diag-card");
    screen.show(2, "tables-indexes");
    await vi.waitFor(() => expect(layout.main.querySelector(".ti-table")).not.toBeNull());
    expect(layout.main.querySelector(".diag-card")).not.toBe(first);
    expect((layout.main.querySelector(".diag-card") as HTMLElement).dataset.connection).toBe("2");
    screen.show(1);
    expect(layout.main.querySelector(".diag-card")).toBe(first);
    expect(reads(calls)).toHaveLength(2);
  });

  it("A hora da última leitura continua à vista ao voltar", async () => {
    const { layout, screen } = setup();
    screen.show(1);
    await vi.waitFor(() => expect(layout.main.querySelector(".ti-read-at")?.textContent).toMatch(/\d/));
    const text = layout.main.querySelector(".ti-read-at")?.textContent;
    screen.show(1);
    expect(layout.main.querySelector(".ti-read-at")?.textContent).toBe(text);
  });
});

describe("Diagrama ER", () => {
  function setup() {
    const { client, calls } = fakeClient({
      "schema.read": () => ({ ok: true, result: schemaResult() }),
      "inventory.tables_indexes": () => ({ ok: true, result: tablesIndexesResult() }),
      "schema.names": () => ({
        ok: true,
        result: {
          connection: base,
          read_at: "2026-12-17T10:00:00+00:00",
          names: { engine: "postgresql", database: "shop", truncated: false, schemas: [{ name: "public", tables: ["customers", "orders"] }] },
        },
      }),
      // O diagrama só lê o que está marcado, ao clicar em Atualizar
      "er.get_selection": () => ({ ok: true, result: { id: 1, tables: ["public.orders"] } }),
      "er.save_selection": (p) => ({ ok: true, result: p as { id: number; tables: string[] } }),
      "er.get_positions": (p) => ({ ok: true, result: { id: (p as { id: number }).id, positions: {} } }),
      "er.save_positions": (p) => ({ ok: true, result: p as never }),
    } as Record<string, Handler>);
    const layout = createLayout();
    document.body.append(layout.root);
    const screen = createErDiagramScreen(layout, client, { connections: () => records, isOpen: () => true, saveDelayMs: 0 });
    return { layout, screen, calls };
  }
  const reads = (calls: [string, unknown][]) => calls.filter(([c]) => c === "schema.read");

  it("Voltar ao diagrama mostra o mesmo desenho e a mesma seleção, sem ler o banco", async () => {
    const { layout, screen, calls } = setup();
    screen.show(1);
    await tick();
    await tick();
    await screen.refresh();
    expect(reads(calls)).toHaveLength(1);
    const canvas = screen.canvas();
    screen.selectTable("public.orders");
    layout.main.replaceChildren(document.createElement("p"));
    screen.show(1);
    await tick();
    expect(reads(calls)).toHaveLength(1);
    expect(screen.canvas()).toBe(canvas);
    expect(layout.main.querySelectorAll(".er-card").length).toBeGreaterThan(0);
    expect(screen.inspector()).not.toBeNull();
  });

  it("Trocar de conexão lê a nova; voltar à primeira não lê de novo", async () => {
    const { screen, calls } = setup();
    screen.show(1);
    await tick();
    await tick();
    await screen.refresh();
    screen.show(2);
    await tick();
    await tick();
    await screen.refresh();
    expect(reads(calls)).toHaveLength(2);
    screen.show(1);
    await tick();
    expect(reads(calls)).toHaveLength(2);
  });

  it("Atualizar lê de novo só quando o usuário pede", async () => {
    const { layout, screen, calls } = setup();
    screen.show(1);
    await tick();
    await tick();
    await screen.refresh();
    screen.show(1);
    layout.main.querySelector<HTMLElement>('[data-action="er-refresh"]')?.click();
    await tick();
    await tick();
    expect(reads(calls)).toHaveLength(2);
  });
});

describe("Editor SQL", () => {
  it("O texto e o resultado voltam como estavam, sem reler o texto salvo", async () => {
    const { client, calls } = fakeClient({
      "editor.get_text": () => ({ ok: true, result: { id: 1, text: "select 1" } }),
      "editor.save_text": () => ({ ok: true, result: {} }),
      "editor.settings": () => ({ ok: true, result: { max_rows: 100, choices: [100] } }),
    } as Record<string, Handler>);
    const layout = createLayout();
    document.body.append(layout.root);
    const screen = createSqlEditorScreen(layout, client, {
      connections: () => records,
      isOpen: () => true,
      connect: async () => true,
      saveDelayMs: 0,
    });
    screen.show(1);
    await tick();
    await tick();
    screen.code()?.setText("select 42");
    const code = screen.code();
    layout.main.querySelector(".sql-output")?.append("resultado");
    layout.main.replaceChildren(document.createElement("p"));
    screen.show(1);
    await tick();
    expect(screen.code()).toBe(code);
    expect(layout.main.querySelector(".sql-output")?.textContent).toContain("resultado");
    expect(calls.filter(([c]) => c === "editor.get_text")).toHaveLength(1);
  });
});
