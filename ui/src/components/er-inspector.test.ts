import { afterEach, describe, expect, it, vi } from "vitest";
import type { SchemaTable } from "../bridge/commands";
import { setLanguage } from "../i18n";
import { schemaResult, tablesIndexesResult } from "../test/fixtures";
import { expectOnlyLanguageTexts } from "../test/helpers";
import { createErInspector, INSPECTOR_TABS } from "./er-inspector";

afterEach(() => {
  setLanguage("pt");
  document.body.replaceChildren();
  document.getElementById("toast-region")?.remove();
  vi.useRealTimers();
});

const tick = () => new Promise((resolve) => setTimeout(resolve, 0));
const { tables, relations } = schemaResult().schema;

function must<T>(value: T | undefined): T {
  if (value === undefined) throw new Error("valor esperado");
  return value;
}

const orders: SchemaTable = {
  ...must(tables[1]),
  indexes: [
    { name: "orders_pkey", columns: "id", is_primary: true, is_unique: true, definition: "CREATE UNIQUE INDEX orders_pkey ON public.orders (id);" },
    { name: "idx_orders_customer_dup", columns: "customer_id", is_primary: false, is_unique: false, definition: "CREATE INDEX idx_orders_customer_dup ON public.orders (customer_id);" },
  ],
  ddl: 'CREATE TABLE "public"."orders" (\n    "id" bigint NOT NULL\n);',
};

function setup(options = {}) {
  const inspector = createErInspector(options);
  document.body.append(inspector.root);
  inspector.show(orders, relations);
  return inspector;
}

const tab = (inspector: ReturnType<typeof setup>, name: string) =>
  (inspector.root.querySelector(`[data-tab="${name}"]`) as HTMLElement).click();

describe("painel de inspeção da tabela", () => {
  it("fica escondido sem tabela e mostra o nome ao escolher uma", () => {
    const inspector = createErInspector();
    expect(inspector.root.hidden).toBe(true);
    inspector.show(orders, relations);
    expect(inspector.root.hidden).toBe(false);
    expect(inspector.root.querySelector(".er-insp-title")?.textContent).toBe("public.orders");
    inspector.clear();
    expect(inspector.root.hidden).toBe(true);
  });

  it("tem as abas Colunas, Relações, Índices e DDL, nos dois idiomas", () => {
    const inspector = setup();
    const labels = () => [...inspector.root.querySelectorAll(".er-insp-tab")].map((b) => b.textContent);
    expect(INSPECTOR_TABS).toEqual(["columns", "relations", "indexes", "ddl"]);
    expect(labels()).toEqual(["Colunas", "Relações", "Índices", "DDL"]);
    setLanguage("en");
    expect(labels()).toEqual(["Columns", "Relations", "Indexes", "DDL"]);
  });

  it("Colunas: nome, tipo, chave e se aceita nulo", () => {
    const inspector = setup();
    expect(inspector.tab()).toBe("columns");
    const rows = [...inspector.root.querySelectorAll(".er-insp-col")].map((r) => r.textContent);
    expect(rows[0]).toContain("id");
    expect(rows[0]).toContain("PK");
    expect(rows[0]).toContain("bigint");
    expect(rows[1]).toContain("FK");
    expect(rows[1]).toContain("obrigatória");
    expect(rows[2]).toContain("aceita nulo");
  });

  it("Relações: para quem aponta e quem aponta para ela, com cardinalidade, e leva à tabela", () => {
    const onSelectTable = vi.fn();
    const inspector = setup({ onSelectTable });
    tab(inspector, "relations");
    const sections = [...inspector.root.querySelectorAll(".er-insp-section")];
    expect(sections[0]?.textContent).toContain("public.customers");
    expect(sections[0]?.textContent).toContain("customer_id → id");
    expect(sections[0]?.textContent).toContain("Muitos para um");
    expect(sections[1]?.textContent).toContain("public.order_items");
    expect(sections[1]?.textContent).toContain("ON DELETE CASCADE");
    (inspector.root.querySelector('.er-insp-link[data-key="public.customers"]') as HTMLElement).click();
    expect(onSelectTable).toHaveBeenCalledWith("public.customers");
  });

  it("Relações sem nada diz isso", () => {
    const inspector = createErInspector();
    document.body.append(inspector.root);
    inspector.show(must(tables[3]), relations);
    tab(inspector, "relations");
    expect(inspector.root.textContent).toContain("Não tem chave estrangeira.");
    expect(inspector.root.textContent).toContain("Nenhuma tabela aponta para ela.");
  });

  it("DDL: mostra o comando e copia com um clique, com aviso de copiado", async () => {
    const copy = vi.fn(() => Promise.resolve(true));
    const inspector = setup({ copy });
    tab(inspector, "ddl");
    expect(inspector.root.querySelector(".er-insp-ddl")?.textContent).toBe(orders.ddl);
    (inspector.root.querySelector('[data-action="copy-ddl"]') as HTMLElement).click();
    await tick();
    expect(copy).toHaveBeenCalledWith(orders.ddl);
    expect(document.querySelector(".toast-success")?.textContent).toContain("DDL copiado");
    expect(inspector.root.querySelector('[data-action="copy-ddl"]')?.textContent).toBe("Copiado");
  });

  it("DDL: avisa quando não dá para copiar", async () => {
    const inspector = setup({ copy: () => Promise.resolve(false) });
    tab(inspector, "ddl");
    (inspector.root.querySelector('[data-action="copy-ddl"]') as HTMLElement).click();
    await tick();
    expect(document.querySelector(".toast-error")?.textContent).toContain("Não foi possível copiar");
  });

  it("Índices: peso, uso e qualidade vindos do inventário, e botão para a tela de índices", async () => {
    const openIndexes = vi.fn();
    const inspector = setup({ loadUsage: () => Promise.resolve(tablesIndexesResult()), openIndexes });
    tab(inspector, "indexes");
    expect(inspector.root.textContent).toContain("Lendo uso, peso e qualidade");
    await tick();
    const rows = [...inspector.root.querySelectorAll(".er-insp-index")];
    expect(rows).toHaveLength(2);
    expect(rows[0]?.textContent).toContain("orders_pkey");
    expect(rows[0]?.textContent).toContain("456 kB");
    expect(rows[0]?.textContent).toContain("23 linhas lidas");
    expect(rows[0]?.textContent).toContain("ok");
    expect(rows[1]?.textContent).toContain("idx_orders_customer_dup");
    expect(rows[1]?.textContent).toContain("Índice duplicado");
    (inspector.root.querySelector('[data-action="open-indexes"]') as HTMLElement).click();
    expect(openIndexes).toHaveBeenCalledWith("public", "orders");
  });

  it("Índices: sem leitura do uso, mostra só a estrutura e avisa", async () => {
    const inspector = setup({ loadUsage: () => Promise.resolve(null) });
    tab(inspector, "indexes");
    await tick();
    expect(inspector.root.querySelector(".rules-warning")?.textContent).toContain("Não foi possível ler o uso");
    const rows = [...inspector.root.querySelectorAll(".er-insp-index")];
    expect(rows.map((r) => r.querySelector(".er-insp-col-main")?.textContent)).toEqual(["orders_pkeyPK", "idx_orders_customer_dup"]);
  });

  it("uma leitura lenta de outra tabela não pinta por cima", async () => {
    let finish: (value: ReturnType<typeof tablesIndexesResult>) => void = () => undefined;
    const slow = new Promise<ReturnType<typeof tablesIndexesResult>>((resolve) => (finish = resolve));
    const inspector = setup({ loadUsage: () => slow });
    tab(inspector, "indexes");
    inspector.show(must(tables[0]), relations);
    finish(tablesIndexesResult());
    await tick();
    expect(inspector.root.querySelector(".er-insp-title")?.textContent).toBe("public.customers");
    expect(inspector.root.textContent).not.toContain("orders_pkey");
  });

  it("tabela sem índices diz isso", async () => {
    const inspector = createErInspector({ loadUsage: () => Promise.resolve(tablesIndexesResult()) });
    document.body.append(inspector.root);
    inspector.show(must(tables[3]), relations);
    tab(inspector, "indexes");
    await tick();
    expect(inspector.root.textContent).toContain("Esta tabela não tem índices.");
  });

  it("usa só os textos do idioma escolhido em todas as abas", async () => {
    const inspector = setup({ loadUsage: () => Promise.resolve(tablesIndexesResult()) });
    for (const name of INSPECTOR_TABS) {
      tab(inspector, name);
      await tick();
      expectOnlyLanguageTexts(inspector.root);
    }
    setLanguage("en");
    tab(inspector, "indexes");
    await tick();
    expect(inspector.root.textContent).toContain("rows read");
  });
});
