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

/** o diagrama abre em branco (só a árvore); o esquema é lido ao clicar em Atualizar. */
async function load(screen: { show(id?: number): void; refresh(): Promise<unknown> }, id?: number): Promise<void> {
  screen.show(id);
  await tick();
  await tick();
  await screen.refresh();
}
const base: ConnectionRecord = diagnosticsResult().connection;
const records = [base, { ...base, id: 2, name: "Conn 2", engine: "mysql" as const }];

/** Python de mentira sem senha no cofre: só lê se a senha vier na chamada. */
const needsPassword: Partial<Record<string, Handler>> = {
  "schema.read": (p) =>
    (p as { password?: string }).password
      ? { ok: true, result: schemaResult() }
      : { ok: false, error: { code: "password_required", message: "x" } },
};

function setup(opts: { openIndexes?: (id: number, schema: string, table: string) => void; open?: boolean; handlers?: Partial<Record<string, Handler>>; password?: string | null } = {}) {
  const saved = new Map<number, Record<string, [number, number]>>([[1, { "public.orders": [700, 80] }]]);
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
    "er.get_selection": () => ({ ok: true, result: { id: 1, tables: ["public.orders"] } }),
    "er.save_selection": (p) => ({ ok: true, result: p as { id: number; tables: string[] } }),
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

  it("O cabeçalho segue as outras telas, com título à esquerda e ações à direita", () => {
    const { layout, screen } = setup();
    screen.show(1);
    const bar = layout.main.querySelector(".er-toolbar") as HTMLElement;
    const kids = [...bar.children].map((c) => c.className.split(" ")[0] || (c as HTMLElement).dataset.action);
    expect(kids[0]).toBe("conn-detail-header");
    expect((bar.lastElementChild as HTMLElement).dataset.action).toBe("er-refresh");
    expect(bar.querySelector(".btn-small")).toBeNull();
  });

  it("com a conexão ligada, lê o esquema sem pedir senha e desenha as tabelas", async () => {
    const { layout, screen, calls, askPassword } = setup();
    await load(screen, 1);
    expect(askPassword).not.toHaveBeenCalled();
    // A marcação lembrada da conexão (public.orders) vira o filtro da leitura
    expect(calls.find(([c]) => c === "schema.read")?.[1]).toEqual({ id: 1, tables: ["public.orders"] });
    expect(layout.main.querySelectorAll(".er-card")).toHaveLength(4);
    // posição guardada da conexão
    expect(screen.canvas()?.positions()["public.orders"]).toEqual([700, 80]);
    expect(layout.main.querySelector(".er-summary")?.textContent).toContain("4 tabelas, 2 relações");
    expect(layout.main.querySelector(".er-hint")?.hasAttribute("hidden")).toBe(true);
  });

  const setLineage = (root: ParentNode, name: string, value: string) => {
    const select = root.querySelector(`[name="${name}"]`) as HTMLSelectElement;
    select.value = value;
    select.dispatchEvent(new Event("change"));
  };
  const cardNames = (root: ParentNode) => [...root.querySelectorAll(".er-card .er-card-name")].map((n) => n.textContent).sort();
  const badges = (root: ParentNode) =>
    [...root.querySelectorAll(".er-card")].map((c) => `${c.querySelector(".er-card-name")?.textContent}:${c.querySelector(".er-card-badge")?.textContent}`).sort();

  it("Saltos sempre à vista; escolher a tabela já mostra as alcançadas com a distância; Desligado volta ao completo", async () => {
    const { layout, screen } = setup();
    await load(screen, 1);
    const bar = layout.main.querySelector(".er-lineage") as HTMLElement;
    expect(bar.hidden).toBe(false);
    expect(bar.querySelector(".er-lineage-summary")?.textContent).toContain("Escolha os Saltos");
    setLineage(bar, "er-lineage-depth", "2");
    expect(bar.querySelector(".er-lineage-summary")?.textContent).toContain("Clique numa tabela");
    // sem a consulta de vizinhos (Python antigo), segue pelas tabelas já lidas
    screen.selectTable("public.order_items");
    await tick();
    await tick();
    expect(cardNames(layout.main)).toHaveLength(3);
    expect(badges(layout.main)).toContain("order_items:0");
    setLineage(bar, "er-lineage-depth", "1");
    setLineage(bar, "er-lineage-direction", "references");
    await tick();
    await tick();
    expect(badges(layout.main).every((b) => /:[01]$/.test(b))).toBe(true);
    expect(cardNames(layout.main)).not.toContain("audit_log");
    expect(bar.querySelector(".er-lineage-summary")?.textContent).toContain("até 1 saltos de public.order_items");
    setLineage(bar, "er-lineage-depth", "0");
    expect(cardNames(layout.main)).toHaveLength(4);
    expect(layout.main.querySelector(".er-card-badge")).toBeNull();
  });

  it("A linhagem anda salto a salto pelas FKs (consulta leve) e lê só as tabelas alcançadas, sem o esquema inteiro", async () => {
    const full = schemaResult();
    const pick = (keys: string[]) => ({
      ...full,
      schema: {
        ...full.schema,
        tables: full.schema.tables.filter((tb) => keys.includes(`${tb.schema}.${tb.name}`)),
        relations: full.schema.relations.filter(
          (r) => keys.includes(`${r.child_schema}.${r.child_table}`) && keys.includes(`${r.parent_schema}.${r.parent_table}`),
        ),
      },
    });
    const edges = full.schema.relations.map((r) => ({
      name: r.name,
      child_schema: r.child_schema,
      child_table: r.child_table,
      parent_schema: r.parent_schema,
      parent_table: r.parent_table,
    }));
    const { layout, screen, calls } = setup({
      handlers: {
        "er.get_selection": () => ({ ok: true, result: { id: 1, tables: ["public.order_items"] } }),
        "schema.names": () => ({
          ok: true,
          result: { connection: base, read_at: "x", names: { engine: "postgresql", database: "shop", truncated: false, schemas: [{ name: "public", tables: full.schema.tables.map((tb) => tb.name) }] } },
        }),
        "schema.read": (p) => ({ ok: true, result: pick((p as { tables: string[] }).tables) }),
        "schema.neighbors": (p) => {
          const asked = (p as { tables: string[] }).tables;
          const touches = edges.filter((e) => asked.includes(`${e.child_schema}.${e.child_table}`) || asked.includes(`${e.parent_schema}.${e.parent_table}`));
          return { ok: true, result: { connection: base, read_at: "x", edges: touches } };
        },
      },
    });
    await load(screen, 1);
    expect(cardNames(layout.main)).toEqual(["order_items"]);
    const bar = layout.main.querySelector(".er-lineage") as HTMLElement;
    // uma tabela só no diagrama: ligar os Saltos já parte dela, sem Atualizar
    setLineage(bar, "er-lineage-depth", "2");
    for (let i = 0; i < 6; i += 1) await tick();
    expect(cardNames(layout.main)).toContain("orders");
    expect(badges(layout.main)).toContain("order_items:0");
    const hops = calls.filter(([c]) => c === "schema.neighbors").map(([, p]) => (p as { tables: string[] }).tables);
    expect(hops[0]).toEqual(["public.order_items"]);
    expect(hops.length).toBeLessThanOrEqual(2);
    // nunca lê o esquema inteiro
    expect(calls.filter(([c, p]) => c === "schema.read" && !(p as { tables?: string[] }).tables)).toHaveLength(0);
    // clicar numa vizinha mostra as relações dela no painel, vindas da linhagem
    screen.selectTable("public.orders");
    expect(screen.inspector()?.root.textContent).toContain("orders");
    expect(bar.querySelector('[data-action="er-lineage-start"]')?.textContent).toBe("Partir de public.orders");
  });

  it("Atualizar mantém os Saltos e refaz a linhagem da mesma tabela", async () => {
    const { layout, screen } = setup();
    await load(screen, 1);
    const bar = layout.main.querySelector(".er-lineage") as HTMLElement;
    setLineage(bar, "er-lineage-depth", "1");
    screen.selectTable("public.order_items");
    await tick();
    await tick();
    const before = cardNames(layout.main);
    await screen.refresh();
    await tick();
    await tick();
    expect((bar.querySelector('[name="er-lineage-depth"]') as HTMLSelectElement).value).toBe("1");
    expect(cardNames(layout.main)).toEqual(before);
    expect(badges(layout.main)).toContain("order_items:0");
  });

  it("Sem FK declarada, a linhagem diz isso em vez de só mostrar 0 relações", async () => {
    const { layout, screen } = setup({
      handlers: { "schema.neighbors": () => ({ ok: true, result: { connection: base, read_at: "x", edges: [] } }) },
    });
    await load(screen, 1);
    const bar = layout.main.querySelector(".er-lineage") as HTMLElement;
    setLineage(bar, "er-lineage-depth", "2");
    screen.selectTable("public.audit_log");
    await tick();
    await tick();
    expect(bar.querySelector(".er-lineage-summary")?.textContent).toContain("nenhuma chave estrangeira declarada");
  });

  it("A árvore lê só os nomes, mostra a marcação lembrada e grava ao marcar", async () => {
    const { layout, screen, calls } = setup();
    await load(screen, 1);
    expect(calls.find(([c]) => c === "schema.names")?.[1]).toEqual({ id: 1 });
    expect(calls.find(([c]) => c === "er.get_selection")?.[1]).toEqual({ id: 1 });
    const tree = layout.main.querySelector(".er-side-column .table-tree") as HTMLElement;
    expect(tree.querySelector(".table-tree-count")?.textContent).toBe("1 de 2 tabelas marcadas");
    (tree.querySelector('[data-node="s:public"]') as HTMLElement).click();
    (tree.querySelector('input[data-key="public.customers"]') as HTMLInputElement).click();
    await tick();
    expect(calls.filter(([c]) => c === "er.save_selection").at(-1)?.[1]).toEqual({
      id: 1,
      tables: ["public.customers", "public.orders"],
    });
  });

  it("Conexão salva com senha no cofre carrega o esquema sem pedir senha, mesmo sem estar ligada", async () => {
    const { layout, screen, calls, askPassword } = setup({ open: false });
    await load(screen, 1);
    expect(askPassword).not.toHaveBeenCalled();
    expect(calls.filter(([c]) => c === "schema.read").map(([, p]) => p)).toEqual([{ id: 1, tables: ["public.orders"] }]);
    expect(layout.main.querySelectorAll(".er-card")).toHaveLength(4);
  });

  it("sem senha no cofre (password_required), pede a senha e lê com ela", async () => {
    const { layout, screen, calls, askPassword } = setup({ open: false, handlers: needsPassword });
    await load(screen, 1);
    expect(askPassword).toHaveBeenCalledOnce();
    expect(calls.filter(([c]) => c === "schema.read").map(([, p]) => p)).toEqual([
      { id: 1, tables: ["public.orders"] },
      { id: 1, tables: ["public.orders"], password: "segredo" },
    ]);
    expect(layout.main.querySelectorAll(".er-card")).toHaveLength(4);
  });

  it("cancelar a senha não lê nada", async () => {
    const { layout, screen, calls } = setup({ open: false, password: null, handlers: needsPassword });
    await load(screen, 1);
    expect(calls.filter(([c]) => c === "schema.read")).toHaveLength(1);
    expect(layout.main.querySelectorAll(".er-card")).toHaveLength(0);
  });

  it("mostra o erro do banco sem derrubar a tela", async () => {
    const { layout, screen } = setup({
      handlers: { "schema.read": () => ({ ok: false, error: { code: "timeout", message: "demorou", details: { detail: "57014" } } }) },
    });
    await load(screen, 1);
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
    await load(one.screen, 1);
    expect(one.layout.main.querySelector(".er-hint")?.textContent).toContain("não tem tabelas");

    const cut = schemaResult();
    cut.schema.truncated = true;
    cut.schema.total_tables = 2040;
    cut.schema.omitted = 40;
    document.body.replaceChildren();
    const two = setup({ handlers: { "schema.read": () => ({ ok: true, result: cut }) } });
    await load(two.screen, 1);
    expect(two.layout.main.querySelector(".rules-warning")?.textContent).toContain("40 ficaram de fora");
  });

  it("guarda as posições depois de arrastar um cartão, por conexão", async () => {
    const { layout, screen, saved } = setup();
    await load(screen, 1);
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
    await load(screen, 1);
    (layout.main.querySelector('[data-action="er-reset-layout"]') as HTMLElement).click();
    await tick();
    await tick();
    expect(saved.get(1)?.["public.orders"]).not.toEqual([700, 80]);
  });

  it("trocar de conexão limpa o diagrama da anterior", async () => {
    const { layout, screen } = setup({ open: false });
    await load(screen, 1);
    expect(layout.main.querySelectorAll(".er-card")).toHaveLength(4);
    layout.active.set(2);
    expect(layout.main.querySelectorAll(".er-card")).toHaveLength(0);
    expect(screen.result()).toBeNull();
  });

  it("usa só os textos do idioma escolhido", async () => {
    const { layout, screen } = setup();
    await load(screen, 1);
    expectOnlyLanguageTexts(layout.main);
    setLanguage("en");
    expect(layout.main.querySelector(".er-summary")?.textContent).toContain("4 tables, 2 relations");
  });

  it("a barra lateral lista as tabelas, a busca esmaece o resto no canvas e clicar centraliza", async () => {
    const { layout, screen } = setup();
    await load(screen, 1);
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
    await load(screen, 1);
    const card = layout.main.querySelector('.er-card[data-key="public.orders"]') as HTMLElement;
    card.dispatchEvent(new MouseEvent("pointerdown", { bubbles: true }));
    card.dispatchEvent(new MouseEvent("pointerup", { bubbles: true }));
    expect(layout.main.querySelector('.er-side-item[aria-current="true"]')?.getAttribute("data-key")).toBe("public.orders");
  });

  it("clicar numa tabela abre o painel de inspeção; clicar no fundo volta à mensagem padrão", async () => {
    const { layout, screen } = setup();
    layout.setPanelOpen(false);
    await load(screen, 1);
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
    await load(screen, 1);
    (layout.main.querySelector('.er-side-item[data-key="public.customers"]') as HTMLElement).click();
    expect(layout.panel.querySelector(".er-insp-title")?.textContent).toBe("public.customers");
    (layout.sidebar.querySelector('[data-nav="sql-editor"]') as HTMLElement).click();
    expect(layout.panel.textContent).toContain("Selecione um item");
  });

  it("a aba Índices lê o uso uma vez e reusa a senha digitada; o botão abre a tela de índices", async () => {
    const openIndexes = vi.fn();
    const { layout, screen, calls } = setup({ open: false, openIndexes, handlers: needsPassword });
    await load(screen, 1);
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
    await load(screen, 1);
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
    await load(screen, 1);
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

  it("Abre em branco, sem ler o esquema: só os nomes da árvore, a marcação lembrada e a mensagem", async () => {
    const { layout, screen, calls } = setup();
    screen.show(1);
    await tick();
    await tick();
    expect(calls.some(([c]) => c === "schema.read")).toBe(false);
    expect(calls.find(([c]) => c === "schema.names")?.[1]).toEqual({ id: 1 });
    const blank = layout.main.querySelector<HTMLElement>(".er-blank");
    expect(blank?.hidden).toBe(false);
    expect(blank?.textContent).toBe("Marque na árvore à esquerda o que deseja ver e clique em Atualizar.");
    expect(layout.main.querySelectorAll(".er-card")).toHaveLength(0);
    // a árvore fica à vista (não recolhida) e a lista das tabelas do diagrama só vem depois da leitura
    expect(layout.main.querySelector(".er-side-column details")).toBeNull();
    expect(layout.main.querySelector<HTMLElement>(".er-side")?.hidden).toBe(true);
    expect(layout.main.querySelector(".table-tree-count")?.textContent).toBe("1 de 2 tabelas marcadas");
  });

  it("Atualizar lê só as marcadas; sem nada marcado não lê o banco e segue em branco", async () => {
    const none = setup({ handlers: { "er.get_selection": () => ({ ok: true, result: { id: 1, tables: [] } }) } });
    await load(none.screen, 1);
    expect(none.calls.some(([c]) => c === "schema.read")).toBe(false);
    expect(none.layout.main.querySelector<HTMLElement>(".er-blank")?.hidden).toBe(false);
    expect(none.screen.result()).toBeNull();

    document.body.replaceChildren();
    const some = setup();
    await load(some.screen, 1);
    expect(some.calls.find(([c]) => c === "schema.read")?.[1]).toEqual({ id: 1, tables: ["public.orders"] });
    expect(some.layout.main.querySelector(".er-summary")?.textContent).toContain("só as 4 tabelas marcadas");
    expect(some.layout.main.querySelector<HTMLElement>(".er-blank")?.hidden).toBe(true);
    expect(some.layout.main.querySelector<HTMLElement>(".er-side")?.hidden).toBe(false);
  });

  it("Vale o que está marcado na árvore na hora do Atualizar", async () => {
    const { layout, screen, calls } = setup();
    screen.show(1);
    await tick();
    await tick();
    const tree = layout.main.querySelector(".er-side-column .table-tree") as HTMLElement;
    (tree.querySelector('[data-node="s:public"]') as HTMLElement).click();
    (tree.querySelector('input[data-key="public.customers"]') as HTMLInputElement).click();
    (layout.main.querySelector('[data-action="er-refresh"]') as HTMLElement).click();
    await tick();
    await tick();
    await tick();
    expect(calls.find(([c]) => c === "schema.read")?.[1]).toEqual({ id: 1, tables: ["public.customers", "public.orders"] });
  });

  it("A caixa geral marca todas as tabelas e o Atualizar lê todas", async () => {
    const { layout, screen, calls } = setup({ handlers: { "er.get_selection": () => ({ ok: true, result: { id: 1, tables: [] } }) } });
    screen.show(1);
    await tick();
    await tick();
    const all = layout.main.querySelector<HTMLInputElement>('input[name="table-tree-all"]') as HTMLInputElement;
    expect(all.checked).toBe(false);
    all.click();
    expect(layout.main.querySelector(".table-tree-count")?.textContent).toBe("2 de 2 tabelas marcadas");
    await screen.refresh();
    expect(calls.find(([c]) => c === "schema.read")?.[1]).toEqual({ id: 1, tables: ["public.customers", "public.orders"] });
    expect(layout.main.querySelector(".er-summary")?.textContent).not.toContain("marcadas");
  });

  it("Marcação de tabela que não existe mais no banco é ignorada (não lê nada)", async () => {
    const { calls, screen } = setup({
      handlers: { "er.get_selection": () => ({ ok: true, result: { id: 1, tables: ["public.sumiu"] } }) },
    });
    await load(screen, 1);
    expect(calls.some(([c]) => c === "schema.read")).toBe(false);
  });

  it("Durante a leitura mostra o carregamento padrão com a etapa e some ao terminar", async () => {
    let release: (value: unknown) => void = () => undefined;
    const slow = new Promise((resolve) => (release = resolve));
    const { layout, screen } = setup({ handlers: { "schema.read": () => slow } });
    screen.show(1);
    await tick();
    await tick();
    void screen.refresh();
    await tick();
    await tick();
    const area = layout.main.querySelector(".loading-area") as HTMLElement;
    expect(area.dataset.state).toBe("loading");
    expect(area.querySelector(".loading-step")?.textContent).toBe("Lendo as colunas e as chaves estrangeiras");
    // a barra de cima segue usável: só a área do diagrama é coberta
    expect(layout.main.querySelector(".er-toolbar")?.closest(".loading-area")).toBeNull();
    release({ ok: true, result: schemaResult() });
    await tick();
    await tick();
    expect(area.dataset.state).toBe("idle");
    expect(layout.main.querySelectorAll(".er-card")).toHaveLength(4);
  });

  it("Erro na leitura aparece na área com Tentar de novo, que lê de novo", async () => {
    let fail = true;
    const { layout, screen, calls } = setup({
      handlers: { "schema.read": () => (fail ? Promise.reject(new Error("caiu")) : { ok: true, result: schemaResult() }) },
    });
    await load(screen, 1);
    const area = layout.main.querySelector(".loading-area") as HTMLElement;
    expect(area.dataset.state).toBe("error");
    fail = false;
    (area.querySelector('[data-action="retry-loading"]') as HTMLElement).click();
    await tick();
    await tick();
    expect(area.dataset.state).toBe("idle");
    expect(calls.filter(([c]) => c === "schema.read")).toHaveLength(2);
  });

  it("Esquema acima do limite avisa quantas tabelas ficaram de fora e sugere a árvore", async () => {
    const big = schemaResult();
    big.schema.truncated = true;
    big.schema.total_tables = 2500;
    big.schema.omitted = 500;
    const { layout, screen } = setup({ handlers: { "schema.read": () => ({ ok: true, result: big }) } });
    await load(screen, 1);
    const warning = layout.main.querySelector(".rules-warning")?.textContent ?? "";
    expect(warning).toContain("2.500 tabelas");
    expect(warning).toContain("500 ficaram de fora");
    expect(warning).toContain("Marque na árvore");
  });
});

describe("depois de alterar a tabela", () => {
  it("relê só a tabela e mantém posição, zoom e seleção", async () => {
    const fresh = schemaResult();
    const orders = fresh.schema.tables.find((tb) => tb.name === "orders");
    const first = orders?.columns[0];
    if (first) first.type = "numeric(30)";
    // lida sozinha, a tabela vem sem a marca de chave estrangeira
    for (const column of orders?.columns ?? []) column.is_foreign = false;
    let altered = false;
    const { screen, calls } = setup({
      handlers: {
        "schema.read": () => ({ ok: true, result: altered ? fresh : schemaResult() }),
        "table.design_read": () => ({
          ok: true,
          result: {
            engine: "postgresql", version: "16", schema: "public", table: "orders", rows_estimate: null, bytes: null, safe_mode: false,
            columns: [{ name: "id", type: "bigint", nullable: false, default: null, comment: null, is_primary: true, is_foreign: false, referenced: false, generated: false, auto_increment: false, type_locked: null, locked: null }],
            indexes: [], type_suggestions: [], blocked: null,
          },
        }),
        "table.design_plan": () => ({ ok: true, result: { statements: [{ sql: "ALTER", kind: "alter", lock: "none", rewrite: "none", subject: "id", notes: [] }], problems: [], warnings: [], lossy: false, needs_name: false } }),
        "table.design_check": () => ({ ok: true, result: { items: [], sessions: [] } }),
        "table.design_run": () => {
          altered = true;
          return { ok: true, result: { status: "ok", steps: [], failed_index: null, leftover_index: null, msg: null, duration_ms: 1, entry: {} } };
        },
      },
    });
    await load(screen, 1);
    screen.selectTable("public.orders");
    const canvas = screen.canvas() as NonNullable<ReturnType<typeof screen.canvas>>;
    canvas.setView({ x: 33, y: 44, k: 0.7 });
    const position = canvas.positions()["public.orders"];
    (screen.inspector()?.root.querySelector('[data-action="edit-column"]') as HTMLElement).click();
    await tick();
    const input = document.querySelector('.te-table [name="type"]') as HTMLInputElement;
    input.value = "numeric(30)";
    input.dispatchEvent(new Event("input"));
    await new Promise((resolve) => setTimeout(resolve, 330));
    (document.querySelector('[data-action="verify-design"]') as HTMLElement).click();
    await tick();
    (document.querySelector('[data-action="run-design"]') as HTMLElement).click();
    for (let i = 0; i < 4; i += 1) await tick();
    expect(calls.filter(([c]) => c === "schema.read").at(-1)?.[1]).toEqual({ id: 1, tables: ["public.orders"] });
    expect(canvas.view()).toEqual({ x: 33, y: 44, k: 0.7 });
    expect(canvas.positions()["public.orders"]).toEqual(position);
    expect(canvas.selected()).toBe("public.orders");
    expect(screen.inspector()?.root.textContent).toContain("numeric(30)");
    expect(screen.inspector()?.root.querySelector('.er-insp-flag[data-kind="fk"]')?.textContent).toBe("FK");
  });
});
