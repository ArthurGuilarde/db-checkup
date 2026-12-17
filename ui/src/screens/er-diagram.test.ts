import { afterEach, describe, expect, it, vi } from "vitest";
import type { ConnectionRecord } from "../bridge/commands";
import { createLayout } from "../components/layout";
import { setLanguage } from "../i18n";
import { bigSchema, diagnosticsResult, schemaResult, tablesIndexesResult } from "../test/fixtures";
import { expectOnlyLanguageTexts, fakeClient, type Handler } from "../test/helpers";
import { createErDiagramScreen } from "./er-diagram";

afterEach(() => {
  setLanguage("pt");
  document.body.replaceChildren();
});

const tick = () => new Promise((resolve) => setTimeout(resolve, 0));
const base: ConnectionRecord = diagnosticsResult().connection;
const records = [base, { ...base, id: 2, name: "Conn 2", engine: "mysql" as const }];

function setup(opts: { openIndexes?: (id: number, schema: string, table: string) => void; open?: boolean; handlers?: Partial<Record<string, Handler>>; password?: string | null } = {}) {
  const saved = new Map<number, Record<string, [number, number]>>([[1, { "public.orders": [700, 80] }]]);
  const { client, calls } = fakeClient({
    "schema.read": () => ({ ok: true, result: schemaResult() }),
    "inventory.tables_indexes": () => ({ ok: true, result: tablesIndexesResult() }),
    "er.get_positions": (p) => ({ ok: true, result: { id: (p as { id: number }).id, positions: saved.get((p as { id: number }).id) ?? {} } }),
    "er.save_positions": (p) => {
      const { id, positions } = p as { id: number; positions: Record<string, [number, number]> };
      saved.set(id, positions);
      return { ok: true, result: { id, positions } };
    },
    ...(opts.handlers as Record<string, Handler> | undefined),
  });
  const layout = createLayout();
  document.body.append(layout.root);
  const askPassword = vi.fn(() => Promise.resolve(opts.password === undefined ? "segredo" : opts.password));
  const screen = createErDiagramScreen(layout, client, {
    connections: () => records,
    isOpen: () => opts.open ?? true,
    askPassword,
    saveDelayMs: 0,
    ...(opts.openIndexes ? { openIndexes: opts.openIndexes } : {}),
  });
  return { layout, screen, calls, saved, askPassword };
}

describe("tela do diagrama ER", () => {
  it("sem conexões, explica o que fazer", () => {
    const { layout, screen } = setup();
    const empty = createErDiagramScreen(layout, fakeClient({}).client, { connections: () => [], isOpen: () => false });
    empty.show();
    expect(layout.main.textContent).toContain("Cadastre uma conexão");
    expect(screen.canvas()).toBeNull();
  });

  it("com a conexão ligada, lê o esquema sem pedir senha e desenha as tabelas", async () => {
    const { layout, screen, calls, askPassword } = setup();
    screen.show(1);
    await tick();
    await tick();
    expect(askPassword).not.toHaveBeenCalled();
    expect(calls.find(([c]) => c === "schema.read")?.[1]).toEqual({ id: 1 });
    expect(layout.main.querySelectorAll(".er-card")).toHaveLength(4);
    // posição guardada da conexão
    expect(screen.canvas()?.positions()["public.orders"]).toEqual([700, 80]);
    expect(layout.main.querySelector(".er-summary")?.textContent).toContain("4 tabelas, 2 relações");
    expect(layout.main.querySelector(".er-hint")?.hasAttribute("hidden")).toBe(true);
  });

  it("sem conexão ligada, espera o clique em Atualizar e pede a senha", async () => {
    const { layout, screen, calls, askPassword } = setup({ open: false });
    screen.show(1);
    await tick();
    expect(calls.find(([c]) => c === "schema.read")).toBeUndefined();
    expect(layout.main.querySelector(".er-hint")?.textContent).toContain("clique em Atualizar");
    (layout.main.querySelector('[data-action="er-refresh"]') as HTMLElement).click();
    await tick();
    await tick();
    expect(askPassword).toHaveBeenCalledOnce();
    expect(calls.find(([c]) => c === "schema.read")?.[1]).toEqual({ id: 1, password: "segredo" });
    expect(layout.main.querySelectorAll(".er-card")).toHaveLength(4);
  });

  it("cancelar a senha não lê nada", async () => {
    const { layout, screen, calls } = setup({ open: false, password: null });
    screen.show(1);
    (layout.main.querySelector('[data-action="er-refresh"]') as HTMLElement).click();
    await tick();
    expect(calls.find(([c]) => c === "schema.read")).toBeUndefined();
  });

  it("mostra o erro do banco sem derrubar a tela", async () => {
    const { layout, screen } = setup({
      handlers: { "schema.read": () => ({ ok: false, error: { code: "timeout", message: "demorou", details: { detail: "57014" } } }) },
    });
    screen.show(1);
    await tick();
    await tick();
    const status = layout.main.querySelector<HTMLElement>(".conn-status-error");
    expect(status?.hidden).toBe(false);
    expect(status?.textContent).toContain("57014");
    expect(layout.main.querySelectorAll(".er-card")).toHaveLength(0);
  });

  it("avisa quando o banco não tem tabelas e quando o diagrama foi cortado", async () => {
    const empty = schemaResult();
    empty.schema.tables = [];
    empty.schema.relations = [];
    const one = setup({ handlers: { "schema.read": () => ({ ok: true, result: empty }) } });
    one.screen.show(1);
    await tick();
    await tick();
    expect(one.layout.main.querySelector(".er-hint")?.textContent).toContain("não tem tabelas");

    const cut = schemaResult();
    cut.schema.truncated = true;
    document.body.replaceChildren();
    const two = setup({ handlers: { "schema.read": () => ({ ok: true, result: cut }) } });
    two.screen.show(1);
    await tick();
    await tick();
    expect(two.layout.main.querySelector(".rules-warning")?.textContent).toContain("só as primeiras 4");
  });

  it("guarda as posições depois de arrastar um cartão, por conexão", async () => {
    const { layout, screen, saved } = setup();
    screen.show(1);
    await tick();
    await tick();
    const header = layout.main.querySelector('.er-card[data-key="public.customers"] .er-card-header') as HTMLElement;
    const fire = (type: string, x: number, y: number) =>
      header.dispatchEvent(new MouseEvent(type, { bubbles: true, clientX: x, clientY: y }));
    const k = screen.canvas()?.view().k ?? 1;
    fire("pointerdown", 0, 0);
    fire("pointermove", 50, 50);
    fire("pointerup", 50, 50);
    await tick();
    await tick();
    expect(saved.get(1)?.["public.customers"]).toEqual([50 / k, 50 / k]);
    expect(saved.has(2)).toBe(false);
  });

  it("Reorganizar volta ao layout automático e guarda", async () => {
    const { layout, screen, saved } = setup();
    screen.show(1);
    await tick();
    await tick();
    (layout.main.querySelector('[data-action="er-reset-layout"]') as HTMLElement).click();
    await tick();
    await tick();
    expect(saved.get(1)?.["public.orders"]).not.toEqual([700, 80]);
  });

  it("trocar de conexão limpa o diagrama da anterior", async () => {
    const { layout, screen } = setup({ open: false });
    screen.show(1);
    (layout.main.querySelector('[data-action="er-refresh"]') as HTMLElement).click();
    await tick();
    await tick();
    expect(layout.main.querySelectorAll(".er-card")).toHaveLength(4);
    layout.active.set(2);
    expect(layout.main.querySelectorAll(".er-card")).toHaveLength(0);
    expect(screen.result()).toBeNull();
  });

  it("usa só os textos do idioma escolhido", async () => {
    const { layout, screen } = setup();
    screen.show(1);
    await tick();
    await tick();
    expectOnlyLanguageTexts(layout.main);
    setLanguage("en");
    expect(layout.main.querySelector(".er-summary")?.textContent).toContain("4 tables, 2 relations");
  });

  it("a barra lateral lista as tabelas, a busca esmaece o resto no canvas e clicar centraliza", async () => {
    const { layout, screen } = setup();
    screen.show(1);
    await tick();
    await tick();
    const items = [...layout.main.querySelectorAll(".er-side-item .er-side-name")].map((n) => n.textContent);
    expect(items).toEqual(["customers", "orders", "order_items", "audit_log"]);
    const input = layout.main.querySelector(".er-side input") as HTMLInputElement;
    input.value = "audit";
    input.dispatchEvent(new Event("input"));
    expect(layout.main.querySelector('.er-card[data-key="public.audit_log"]')?.classList.contains("search-hit")).toBe(true);
    expect(layout.main.querySelector('.er-card[data-key="public.orders"]')?.classList.contains("dimmed")).toBe(true);
    input.value = "";
    input.dispatchEvent(new Event("input"));
    const before = screen.canvas()?.view();
    (layout.main.querySelector('.er-side-item[data-key="public.audit_log"]') as HTMLElement).click();
    expect(screen.canvas()?.selected()).toBe("public.audit_log");
    expect(screen.canvas()?.view()).not.toEqual(before);
    expect(layout.main.querySelector('.er-side-item[aria-current="true"]')?.getAttribute("data-key")).toBe("public.audit_log");
  });

  it("clicar num cartão marca a tabela na lista", async () => {
    const { layout, screen } = setup();
    screen.show(1);
    await tick();
    await tick();
    const card = layout.main.querySelector('.er-card[data-key="public.orders"]') as HTMLElement;
    card.dispatchEvent(new MouseEvent("pointerdown", { bubbles: true }));
    card.dispatchEvent(new MouseEvent("pointerup", { bubbles: true }));
    expect(layout.main.querySelector('.er-side-item[aria-current="true"]')?.getAttribute("data-key")).toBe("public.orders");
  });

  it("clicar numa tabela abre o painel de inspeção; clicar no fundo volta à mensagem padrão", async () => {
    const { layout, screen } = setup();
    layout.setPanelOpen(false);
    screen.show(1);
    await tick();
    await tick();
    expect(layout.panel.textContent).toContain("Selecione um item");
    const card = layout.main.querySelector('.er-card[data-key="public.orders"]') as HTMLElement;
    card.dispatchEvent(new MouseEvent("pointerdown", { bubbles: true }));
    card.dispatchEvent(new MouseEvent("pointerup", { bubbles: true }));
    expect(layout.isPanelOpen()).toBe(true);
    expect(layout.panel.querySelector(".er-insp-title")?.textContent).toBe("public.orders");
    expect(layout.panel.textContent).not.toContain("Selecione um item");
    const viewport = layout.main.querySelector(".er-viewport") as HTMLElement;
    viewport.dispatchEvent(new MouseEvent("pointerdown", { bubbles: true, clientX: 900, clientY: 900 }));
    viewport.dispatchEvent(new MouseEvent("pointerup", { bubbles: true, clientX: 900, clientY: 900 }));
    expect(layout.panel.textContent).toContain("Selecione um item");
  });

  it("escolher na lista lateral também mostra a tabela no painel e trocar de tela limpa o painel", async () => {
    const { layout, screen } = setup();
    screen.show(1);
    await tick();
    await tick();
    (layout.main.querySelector('.er-side-item[data-key="public.customers"]') as HTMLElement).click();
    expect(layout.panel.querySelector(".er-insp-title")?.textContent).toBe("public.customers");
    (layout.sidebar.querySelector('[data-nav="sql-editor"]') as HTMLElement).click();
    expect(layout.panel.textContent).toContain("Selecione um item");
  });

  it("a aba Índices lê o uso uma vez e reusa a senha digitada; o botão abre a tela de índices", async () => {
    const openIndexes = vi.fn();
    const { layout, screen, calls } = setup({ open: false, openIndexes });
    screen.show(1);
    (layout.main.querySelector('[data-action="er-refresh"]') as HTMLElement).click();
    await tick();
    await tick();
    screen.selectTable("public.orders");
    const inspector = screen.inspector();
    (inspector?.root.querySelector('[data-tab="indexes"]') as HTMLElement).click();
    await tick();
    expect(layout.panel.textContent).toContain("idx_orders_customer_dup");
    const usageCalls = calls.filter(([c]) => c === "inventory.tables_indexes");
    expect(usageCalls).toHaveLength(1);
    expect(usageCalls[0]?.[1]).toEqual({ id: 1, password: "segredo" });
    // outra tabela e de volta: não lê de novo
    screen.selectTable("public.customers");
    (inspector?.root.querySelector('[data-tab="indexes"]') as HTMLElement).click();
    await tick();
    expect(calls.filter(([c]) => c === "inventory.tables_indexes")).toHaveLength(1);
    (layout.panel.querySelector('[data-action="open-indexes"]') as HTMLElement).click();
    expect(openIndexes).toHaveBeenCalledWith(1, "public", "customers");
  });

  it("banco grande abre só com a vizinhança e avisa o que está oculto", async () => {
    const big = bigSchema();
    const result = schemaResult();
    result.schema = { ...result.schema, ...big };
    const { layout, screen } = setup({ handlers: { "schema.read": () => ({ ok: true, result }) } });
    screen.show(1);
    await tick();
    await tick();
    // t0 é a mais ligada: a vizinhança dela são todas; escolha de uma folha reduz
    screen.selectTable("public.t5", { focus: true });
    expect(layout.main.querySelectorAll(".er-card")).toHaveLength(2);
    const bar = layout.main.querySelector(".er-scope") as HTMLElement;
    expect(bar.hidden).toBe(false);
    expect(bar.textContent).toContain("mostrando 2 de 300");
    (layout.main.querySelector('[data-action="er-scope-toggle"]') as HTMLElement).click();
    expect(layout.main.querySelectorAll(".er-card")).toHaveLength(300);
    expect(layout.main.querySelector(".er-scope")?.textContent).toContain("todas as 300");
  });

  it("banco pequeno não mostra o aviso de escopo", async () => {
    const { layout, screen } = setup();
    screen.show(1);
    await tick();
    await tick();
    expect((layout.main.querySelector(".er-scope") as HTMLElement).hidden).toBe(true);
  });
});

describe("conexão ativa global no diagrama", () => {
  it("abre na ativa e segue a troca feita na barra lateral", async () => {
    window.localStorage.clear();
    const { layout, screen } = setup();
    const records = [...layout.main.querySelectorAll("option")];
    expect(records).toHaveLength(0);
    layout.active.describe([{ id: 1, name: "A", engine: "postgresql", server_version: "17", safe_mode: true } as never, { id: 2, name: "B", engine: "mysql", server_version: "8", safe_mode: true } as never]);
    layout.setActiveNav("er-diagram");
    layout.active.set(2);
    screen.show();
    const shown = (): string | undefined => layout.main.querySelector<HTMLElement>("[data-connection]")?.dataset.connection;
    expect(shown()).toBe("2");
    layout.active.set(1);
    expect(shown()).toBe("1");
  });
});
