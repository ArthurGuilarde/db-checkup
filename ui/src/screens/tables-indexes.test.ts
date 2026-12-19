import type { InspectionItem } from "../components/inspection";
import { afterEach, describe, expect, it, vi } from "vitest";
import type { ConnectionRecord } from "../bridge/commands";
import { setLanguage } from "../i18n";
import { diagnosticsResult, tablesIndexesResult } from "../test/fixtures";
import { expectOnlyLanguageTexts, fakeClient, type Handler } from "../test/helpers";
import { createTablesIndexesView, findingsByObject, formatBytes, matchesUsage } from "./tables-indexes";

afterEach(() => {
  setLanguage("pt");
  document.body.replaceChildren();
});

const record: ConnectionRecord = diagnosticsResult().connection;

function setup(handlers: Record<string, Handler>, askPassword = vi.fn()) {
  const { client, calls } = fakeClient(handlers);
  const view = createTablesIndexesView(client, {
    connectionId: () => 1,
    connection: () => record,
    askPassword,
  });
  document.body.append(view.root);
  return { view, calls, askPassword };
}

const ok = (change = {}) => () => ({ ok: true, result: tablesIndexesResult(change) });

function rows(view: { root: HTMLElement }): string[][] {
  return [...view.root.querySelectorAll(".ti-table tbody tr")].map((tr) =>
    [...tr.querySelectorAll("td")].map((td) => td.textContent ?? ""),
  );
}

function click(root: ParentNode, selector: string): void {
  const node = root.querySelector<HTMLElement>(selector);
  if (!node) throw new Error(`não achou ${selector}`);
  node.click();
}

describe("tela de índices e tabelas", () => {
  it("lista as tabelas com tamanho, uso e qualidade, da maior para a menor", async () => {
    const { view, calls } = setup({ "inventory.tables_indexes": ok() });
    await view.refresh();
    expect(calls).toEqual([["inventory.tables_indexes", { id: 1 }]]);
    const table = rows(view);
    expect(table.map((r) => r[0])).toEqual(["public.orders", "public.customers", "public.audit_log"]);
    expect(table[0]?.[4]).toBe("3,7 MB");
    expect(table[2]?.[5]).toBe("24.000");
    // a tabela sem PK tem o achado; as outras aparecem como ok
    expect(table[2]?.[7]).toContain("Tabela sem chave primária");
    expect(table[0]?.[7]).toBe("ok");
    expect(view.root.querySelector(".ti-read-at")?.textContent).toMatch(/^Última leitura: 15\/12\/2026/);
    expect(view.root.textContent).toContain("Uso contado desde 2026-12-01");
  });

  it("ordena ao clicar no cabeçalho e inverte no segundo clique", async () => {
    const { view } = setup({ "inventory.tables_indexes": ok() });
    await view.refresh();
    click(view.root, '[data-sort="name"]');
    expect(rows(view).map((r) => r[0])).toEqual(["public.audit_log", "public.customers", "public.orders"]);
    expect(view.root.querySelector('th[aria-sort="ascending"] [data-sort="name"]')).not.toBeNull();
    click(view.root, '[data-sort="name"]');
    expect(rows(view).map((r) => r[0])).toEqual(["public.orders", "public.customers", "public.audit_log"]);
    click(view.root, '[data-sort="full_scan_rows"]');
    expect(rows(view)[0]?.[0]).toBe("public.audit_log");
    click(view.root, '[data-sort="quality"]');
    expect(rows(view)[0]?.[0]).toBe("public.audit_log");
  });

  it("índices: qualidade vem dos achados e o filtro mostra só os sem uso", async () => {
    const { view } = setup({ "inventory.tables_indexes": ok() });
    await view.refresh();
    click(view.root, '[data-kind="indexes"]');
    expect(view.root.querySelector('[data-kind="indexes"]')?.textContent).toBe("Índices (3)");
    let table = rows(view);
    expect(table.map((r) => r[0])).toEqual(["orders_pkey", "idx_orders_customer_dup", "idx_customers_created_at"]);
    expect(table[0]?.[3]).toBe("PRIMARY KEY");
    expect(table[1]?.[6]).toContain("Índice duplicado");
    const filter = view.root.querySelector<HTMLSelectElement>('select[name="filter"]');
    if (!filter) throw new Error("sem filtro");
    filter.value = "unused";
    filter.dispatchEvent(new Event("change"));
    table = rows(view);
    expect(table.map((r) => r[0])).toEqual(["idx_customers_created_at"]);
    filter.value = "duplicate_or_redundant";
    filter.dispatchEvent(new Event("change"));
    expect(rows(view).map((r) => r[0])).toEqual(["idx_orders_customer_dup"]);
  });

  it("busca filtra tabelas, índices e achados", async () => {
    const { view } = setup({ "inventory.tables_indexes": ok() });
    await view.refresh();
    const search = view.root.querySelector<HTMLInputElement>('input[name="search"]');
    if (!search) throw new Error("sem busca");
    search.value = "audit";
    search.dispatchEvent(new Event("input"));
    expect(rows(view).map((r) => r[0])).toEqual(["public.audit_log"]);
    expect(view.root.querySelectorAll(".ti-findings .finding")).toHaveLength(1);
    search.value = "nada-disso";
    search.dispatchEvent(new Event("input"));
    expect(view.root.querySelector(".ti-empty")?.textContent).toContain("Nada encontrado");
  });

  it("filtro de tabelas sem chave primária", async () => {
    const { view } = setup({ "inventory.tables_indexes": ok() });
    await view.refresh();
    const filter = view.root.querySelector<HTMLSelectElement>('select[name="filter"]');
    if (!filter) throw new Error("sem filtro");
    filter.value = "no_primary_key";
    filter.dispatchEvent(new Event("change"));
    expect(rows(view).map((r) => r[0])).toEqual(["public.audit_log"]);
  });

  it("achados aparecem com o componente de achado, do mais grave ao mais leve", async () => {
    const { view } = setup({ "inventory.tables_indexes": ok() });
    await view.refresh();
    const findings = view.root.querySelectorAll(".ti-findings .finding");
    expect(findings).toHaveLength(3);
    expect(view.root.querySelector(".ti-findings-title")?.textContent).toBe("Achados de índices e tabelas (3)");
  });

  it("Atualizar lê de novo e troca a data da última leitura", async () => {
    let n = 0;
    const { view, calls } = setup({
      "inventory.tables_indexes": () => ({
        ok: true,
        result: tablesIndexesResult({ read_at: n++ ? "2026-12-15T11:45:10+00:00" : "2026-12-15T10:30:00+00:00" }),
      }),
    });
    await view.refresh();
    const first = view.root.querySelector(".ti-read-at")?.textContent;
    click(view.root, '[data-action="refresh-inventory"]');
    await vi.waitFor(() => expect(view.root.querySelector(".ti-read-at")?.textContent).not.toBe(first));
    expect(calls).toHaveLength(2);
  });

  const need = <T>(value: T | undefined): T => {
    if (value === undefined) throw new Error("item esperado não existe");
    return value;
  };

  it("MySQL: mostra espaço livre e idade das estatísticas, com selo conforme os limites", async () => {
    const base = tablesIndexesResult();
    const result = tablesIndexesResult({
      inventory: {
        ...base.inventory,
        engine: "mysql",
        tables: [
          { ...need(base.inventory.tables[0]), name: "orders", free_bytes: 300 * 1_048_576, free_pct: 25, stats_updated_at: "2026-10-01T03:00:00", stats_age_days: 76 },
          { ...need(base.inventory.tables[1]), name: "audit_log", free_bytes: 1_048_576, free_pct: 2, stats_updated_at: "2026-12-14T03:00:00", stats_age_days: 2 },
          { ...need(base.inventory.tables[2]), name: "customers", free_bytes: 0, free_pct: 0, stats_updated_at: null, stats_age_days: null },
        ],
      },
      limits: { fragmentation_min_mb: 100, fragmentation_min_pct: 20, stale_stats_days: 30 },
    });
    const { view } = setup({ "inventory.tables_indexes": () => ({ ok: true, result }) });
    await view.refresh();
    const header = [...view.root.querySelectorAll(".ti-table thead th")].map((th) => th.textContent ?? "");
    expect(header.some((h) => h.includes("Espaço livre"))).toBe(true);
    expect(header.some((h) => h.includes("Estatísticas"))).toBe(true);
    const byName = Object.fromEntries(rows(view).map((r) => [r[0], r]));
    const orders = need(byName["public.orders"]).join("|");
    expect(orders).toContain("300 MB (25%)");
    expect(orders).toContain("Fragmentada");
    expect(orders).toContain("há 76 dias");
    expect(orders).toContain("Estatísticas antigas");
    const audit = need(byName["public.audit_log"]).join("|");
    expect(audit).not.toContain("Fragmentada");
    expect(audit).not.toContain("Estatísticas antigas");
    expect(need(byName["public.customers"]).join("|")).toContain("sem data");
    // o limite vem de Configurações: com 400 MB de mínimo a tabela deixa de ser fragmentada
    const strict = tablesIndexesResult({ inventory: result.inventory, limits: { ...result.limits, fragmentation_min_mb: 400 } });
    const second = setup({ "inventory.tables_indexes": () => ({ ok: true, result: strict }) });
    await second.view.refresh();
    expect(second.view.root.textContent).not.toContain("Fragmentada");
  });

  it("PostgreSQL 16+: coluna Último uso com selo e filtro de inativas", async () => {
    const base = tablesIndexesResult();
    const result = tablesIndexesResult({
      inventory: {
        ...base.inventory,
        usage_supported: true,
        stats_since: "2026-01-01",
        tables: [
          { ...need(base.inventory.tables[0]), name: "orders", last_used_at: "2026-12-14 09:30", last_used_days: 2, usage_status: "active" },
          { ...need(base.inventory.tables[1]), name: "audit_log", last_used_at: null, last_used_days: null, usage_status: "inactive" },
          { ...need(base.inventory.tables[2]), name: "customers", last_used_at: null, last_used_days: null, usage_status: "insufficient" },
        ],
      },
    });
    const { view } = setup({ "inventory.tables_indexes": () => ({ ok: true, result }) });
    await view.refresh();
    const header = [...view.root.querySelectorAll(".ti-table thead th")].map((th) => th.textContent ?? "");
    expect(header.some((h) => h.includes("Último uso"))).toBe(true);
    const byName = Object.fromEntries(rows(view).map((r) => [r[0], r.join("|")]));
    expect(need(byName["public.orders"])).toContain("2026-12-14 · há 2 dias");
    expect(need(byName["public.orders"])).toContain("ativa");
    expect(need(byName["public.audit_log"])).toContain("sem uso desde 2026-01-01");
    expect(need(byName["public.audit_log"])).toContain("inativa");
    expect(need(byName["public.customers"])).toContain("sem dados suficientes");
    const filter = view.root.querySelector<HTMLSelectElement>('select[name="filter"]');
    if (!filter) throw new Error("sem filtro");
    filter.value = "inactive";
    filter.dispatchEvent(new Event("change"));
    expect(rows(view).map((r) => r[0])).toEqual(["public.audit_log"]);
  });

  it("MySQL: explica por que faltam dados e mostra os dias observados", async () => {
    const base = tablesIndexesResult();
    const result = tablesIndexesResult({
      inventory: {
        ...base.inventory,
        engine: "mysql",
        usage_supported: true,
        usage_note: "building",
        usage_history_days: 3,
        tables: [
          { ...need(base.inventory.tables[0]), name: "orders", usage_status: "idle", last_used_at: "2026-12-10", last_used_days: 6 },
          { ...need(base.inventory.tables[1]), name: "audit_log", usage_status: "insufficient", usage_window_days: 3 },
        ],
      },
      limits: { inactivity_days: 60 },
    });
    const { view } = setup({ "inventory.tables_indexes": () => ({ ok: true, result }) });
    await view.refresh();
    const note = view.root.querySelector('[data-note="usage-building"]');
    expect(note?.textContent).toContain("Há 3 dias de leituras guardadas");
    expect(note?.textContent).toContain("60 dias");
    const byName = Object.fromEntries(rows(view).map((r) => [r[0], r.join("|")]));
    expect(need(byName["public.orders"])).toContain("há 6 dias");
    expect(need(byName["public.audit_log"])).toContain("sem dados suficientes");
  });

  it("MySQL sem permissão no uso avisa e não mostra a coluna", async () => {
    const base = tablesIndexesResult();
    const result = tablesIndexesResult({ inventory: { ...base.inventory, engine: "mysql", usage_note: "unavailable" } });
    const { view } = setup({ "inventory.tables_indexes": () => ({ ok: true, result }) });
    await view.refresh();
    expect(view.root.querySelector('[data-note="usage-unavailable"]')).not.toBeNull();
    const header = [...view.root.querySelectorAll(".ti-table thead th")].map((th) => th.textContent ?? "");
    expect(header.some((h) => h.includes("Último uso"))).toBe(false);
  });

  it("sem informação de uso (MySQL por enquanto, PostgreSQL antigo) não mostra a coluna nem o filtro", async () => {
    const { view } = setup({ "inventory.tables_indexes": ok() });
    await view.refresh();
    expect(view.root.textContent).not.toContain("Último uso");
    const values = [...view.root.querySelectorAll<HTMLOptionElement>('select[name="filter"] option')].map((o) => o.value);
    expect(values).not.toContain("inactive");
  });

  it("MySQL sem permissão nas estatísticas das tabelas avisa e segue", async () => {
    const base = tablesIndexesResult();
    const result = tablesIndexesResult({ inventory: { ...base.inventory, engine: "mysql", table_stats_available: false } });
    const { view } = setup({ "inventory.tables_indexes": () => ({ ok: true, result }) });
    await view.refresh();
    expect(view.root.querySelector('[data-note="table-stats"]')).not.toBeNull();
  });

  it("MySQL sem permissão avisa que falta o tamanho de cada índice", async () => {
    const result = tablesIndexesResult();
    result.inventory = { ...result.inventory, index_sizes_available: false, truncated: true };
    result.inventory.indexes = result.inventory.indexes.map((i) => ({ ...i, bytes: null }));
    const { view } = setup({ "inventory.tables_indexes": () => ({ ok: true, result }) });
    await view.refresh();
    expect(view.root.querySelector('[data-note="sizes"]')?.textContent).toContain("mysql.innodb_index_stats");
    expect(view.root.querySelector('[data-note="truncated"]')).not.toBeNull();
    click(view.root, '[data-kind="indexes"]');
    expect(rows(view)[0]?.[4]).toBe("—");
  });

  it("pede a senha quando não está no cofre e explica erros", async () => {
    const askPassword = vi.fn().mockResolvedValue("digitada");
    const { view, calls } = setup(
      {
        "inventory.tables_indexes": (p) =>
          (p as { password?: string }).password
            ? { ok: false, error: { code: "timeout", message: "x", details: { detail: "57014" } } }
            : { ok: false, error: { code: "password_required", message: "x" } },
      },
      askPassword,
    );
    expect(await view.refresh()).toBeNull();
    expect(calls.at(-1)).toEqual(["inventory.tables_indexes", { id: 1, password: "digitada" }]);
    expect(view.root.querySelector(".conn-status-error")?.textContent).toContain("não respondeu a tempo");
  });

  it("troca de idioma sem ler de novo e só mostra textos do idioma", async () => {
    const { view, calls } = setup({ "inventory.tables_indexes": ok() });
    await view.refresh();
    setLanguage("en");
    expect(view.root.querySelector('[data-kind="tables"]')?.textContent).toBe("Tables (3)");
    expect(rows(view)[0]?.[4]).toBe("3.7 MB");
    expect(rows(view)[2]?.[7]).toContain("Table without a primary key");
    expect(view.root.querySelector(".ti-read-at")?.textContent).toMatch(/^Last read: 12\/15\/26/);
    expect(calls).toHaveLength(1);
    expectOnlyLanguageTexts(view.root);
  });
});

describe("apoio", () => {
  it("formata tamanhos", () => {
    expect(formatBytes(512)).toBe("512 B");
    expect(formatBytes(221184)).toBe("216 kB");
    expect(formatBytes(1536)).toBe("1,5 kB");
    expect(formatBytes(null)).toBe("—");
  });

  it("liga achados a índices e tabelas pelas colunas da regra", () => {
    const map = findingsByObject(tablesIndexesResult().findings);
    expect([...map.indexes.keys()].map((k) => k.split("\u0000").join("."))).toEqual([
      "public.orders.idx_orders_customer_dup",
      "public.customers.idx_customers_created_at",
    ]);
    expect([...map.tables.keys()].map((k) => k.split("\u0000").join("."))).toEqual(["public.audit_log"]);
  });
});

describe("intervenções em índices e tabelas", () => {
  const flush = () => new Promise((resolve) => setTimeout(resolve, 0));
  const unsafe = { ...record, safe_mode: false };

  function previewOf(intervention: string, sql: string) {
    const texts = { pt: "Apagar o índice", en: "Drop the index" };
    return {
      ok: true,
      result: {
        connection: unsafe,
        intervention: { id: intervention, engine: "postgresql", title: texts, description: texts, effect: texts, sql_template: sql, params: [], docs: [], session_param: null },
        sql,
        safe_mode: false,
        blocked: false,
      },
    };
  }

  it("Apagar índice só no duplicado ou redundante e nunca na chave primária", async () => {
    const { view } = setup({ "inventory.tables_indexes": ok() });
    await view.refresh();
    click(view.root, '[data-kind="indexes"]');
    const drops = [...view.root.querySelectorAll<HTMLElement>('[data-action="drop-index"]')].map((b) => b.dataset.index);
    // idx_customers_created_at só tem achado de "sem uso": sem a ação
    expect(drops).toEqual(["idx_orders_customer_dup"]);
  });

  it("o diálogo mostra o comando para recriar, avisa que não se desfaz e relê depois de apagar", async () => {
    const sql = 'DROP INDEX CONCURRENTLY "public"."idx_orders_customer_dup"';
    const { view, calls } = setup({
      "inventory.tables_indexes": ok(),
      "interventions.preview": () => previewOf("postgresql.indexes.drop", sql),
      "interventions.run": () => ({ ok: true, result: { status: "ok", result: "ok", entry: {}, steps: [], duration_ms: 1 } }),
    });
    await view.refresh();
    click(view.root, '[data-kind="indexes"]');
    click(view.root, '[data-action="drop-index"]');
    await flush();
    expect(calls.at(-1)).toEqual([
      "interventions.preview",
      { id: 1, intervention: "postgresql.indexes.drop", params: { schema: "public", index: "idx_orders_customer_dup" } },
    ]);
    const dialog = document.querySelector<HTMLElement>(".dialog");
    expect(dialog?.querySelector(".intervention-recreate")?.textContent).toBe(
      "CREATE INDEX idx_orders_customer_dup ON public.orders USING btree (customer_id);",
    );
    expect(dialog?.querySelector('[data-action="copy-recreate"]')).not.toBeNull();
    expect(dialog?.textContent).toContain("Apagar não se desfaz pelo app");
    click(document, '.dialog [data-action="confirm"]');
    await flush();
    await flush();
    expect(calls.map(([c]) => c).slice(-2)).toEqual(["interventions.run", "inventory.tables_indexes"]);
  });

  it("ANALYZE e VACUUM em cada tabela do PostgreSQL; no MySQL, ANALYZE TABLE e OPTIMIZE e nada de VACUUM", async () => {
    const { view, calls } = setup({
      "inventory.tables_indexes": ok(),
      "interventions.preview": () => previewOf("postgresql.tables.vacuum", 'VACUUM (ANALYZE) "public"."orders"'),
    });
    await view.refresh();
    const tables = [...view.root.querySelectorAll<HTMLElement>('[data-action="vacuum-table"]')].map((b) => b.dataset.table);
    expect(tables).toContain("public.orders");
    expect(view.root.querySelectorAll('[data-action="analyze-table"]').length).toBe(tables.length);
    click(view.root, '[data-action="vacuum-table"][data-table="public.orders"]');
    await flush();
    expect(calls.at(-1)).toEqual([
      "interventions.preview",
      { id: 1, intervention: "postgresql.tables.vacuum", params: { schema: "public", table: "orders" } },
    ]);

    const mysql = tablesIndexesResult();
    mysql.inventory = { ...mysql.inventory, engine: "mysql" };
    const other = setup({ "inventory.tables_indexes": () => ({ ok: true, result: mysql }) });
    await other.view.refresh();
    expect(other.view.root.querySelector('[data-action="vacuum-table"]')).toBeNull();
    expect(other.view.root.querySelector('[data-action="optimize-table"]')).not.toBeNull();
    expect(other.view.root.querySelector('[data-action="analyze-table"]')).not.toBeNull();
  });

  it("MySQL: OPTIMIZE mostra o tamanho e o aviso de custo, em destaque quando a tabela é grande", async () => {
    const base = tablesIndexesResult();
    const mysql = tablesIndexesResult({
      inventory: { ...base.inventory, engine: "mysql" },
      limits: { large_table_mb: 3 },
    });
    const { view, calls } = setup({
      "inventory.tables_indexes": () => ({ ok: true, result: mysql }),
      "interventions.preview": () => previewOf("mysql.tables.optimize", "OPTIMIZE TABLE `public`.`orders`"),
    });
    await view.refresh();
    // orders tem 3,7 MB (acima de 3 MB); customers tem 1,2 MB
    click(view.root, '[data-action="optimize-table"][data-table="public.orders"]');
    await flush();
    expect(calls.at(-1)).toEqual([
      "interventions.preview",
      { id: 1, intervention: "mysql.tables.optimize", params: { schema: "public", table: "orders" } },
    ]);
    const dialog = document.querySelector(".dialog");
    expect(dialog?.textContent).toContain("Tamanho da tabela: 3,7 MB");
    expect(dialog?.querySelector('[data-cost="big"]')).not.toBeNull();
    expect(dialog?.textContent).toContain("ATENÇÃO, tabela grande");
    click(document, '.dialog [data-action="cancel"]');
    await flush();
    click(view.root, '[data-action="optimize-table"][data-table="public.customers"]');
    await flush();
    expect(document.querySelector('.dialog [data-cost="normal"]')).not.toBeNull();
  });

  it("focusTable mostra só os índices da tabela, com aviso para limpar", async () => {
    const { view } = setup({ "inventory.tables_indexes": ok() });
    await view.refresh();
    view.focusTable("public", "orders");
    const names = [...view.root.querySelectorAll(".ti-table tbody tr td:first-child")].map((td) => td.textContent);
    expect(names).toHaveLength(2);
    expect(names.join(" ")).toContain("orders_pkey");
    expect(names.join(" ")).not.toContain("idx_customers_created_at");
    const chip = view.root.querySelector<HTMLElement>(".ti-focus");
    expect(chip?.hidden).toBe(false);
    expect(chip?.textContent).toContain("public.orders");
    // os achados da lista também ficam só os da tabela
    expect(view.root.querySelector(".ti-findings")?.textContent).not.toContain("idx_customers_created_at");
    click(view.root, '[data-action="clear-focus"]');
    expect(view.root.querySelector<HTMLElement>(".ti-focus")?.hidden).toBe(true);
    expect(view.root.querySelectorAll(".ti-table tbody tr")).toHaveLength(3);
  });
});

describe("clicar na linha abre a Inspeção", () => {
  it("tabela e índice mostram os detalhes e só os achados do item", async () => {
    const { client } = fakeClient({ "inventory.tables_indexes": ok() });
    const inspect = vi.fn<(build: (() => InspectionItem) | null) => void>();
    const view = createTablesIndexesView(client, { connectionId: () => 1, connection: () => record, askPassword: vi.fn(), inspect });
    document.body.append(view.root);
    await view.refresh();
    const row = view.root.querySelector<HTMLElement>('.ti-table[data-kind="tables"] tbody tr');
    row?.querySelector<HTMLElement>("td")?.click();
    const item = inspect.mock.calls.at(-1)?.[0]?.();
    expect(item?.kind).toBe("table");
    expect(item?.title).toMatch(/^public\./);
    expect(item?.fields.length).toBeGreaterThan(2);
    document.body.replaceChildren();
  });
});

describe("fim da rolagem longa", () => {
  it("a lista completa de achados fica recolhida sob a grade e a coluna Problemas mostra a contagem", async () => {
    const { view } = setup({ "inventory.tables_indexes": ok() });
    await view.refresh();
    const details = view.root.querySelector<HTMLDetailsElement>(".ti-findings-details");
    expect(details).not.toBeNull();
    expect(details?.open).toBe(false);
    expect(details?.querySelector(".ti-findings-title")?.textContent).toMatch(/^Achados/);
    const header = [...view.root.querySelectorAll('.ti-table[data-kind="tables"] th')].map((th) => th.textContent);
    expect(header).toContain("Problemas");
    const counts = [...view.root.querySelectorAll('.ti-table[data-kind="tables"] .ti-quality-count')].map((n) => n.textContent);
    expect(counts.length).toBeGreaterThan(0);
    expect(counts.every((c) => /^\d+$/.test(c ?? ""))).toBe(true);
  });
});

describe("Grade única", () => {
  it("Tabelas e índices usam a grade única", async () => {
    const { view } = setup({ "inventory.tables_indexes": ok() });
    await view.refresh();
    expect(view.root.querySelector('[data-grid="inventory-tables"] .dg-toolbar')).not.toBeNull();
    // ordenar, mover, redimensionar, escolher colunas e paginar: tudo do componente único
    expect(view.root.querySelector('[data-grid="inventory-tables"] [data-action="choose-columns"]')).not.toBeNull();
    expect(view.root.querySelector('[data-grid="inventory-tables"] [data-action="page-size"]')).not.toBeNull();
    click(view.root, '[data-kind="indexes"]');
    expect(view.root.querySelector('[data-grid="inventory-indexes"] .dg-toolbar')).not.toBeNull();
    // ordenar, mover, redimensionar, escolher colunas e paginar: tudo do componente único
    expect(view.root.querySelector('[data-grid="inventory-indexes"] [data-action="choose-columns"]')).not.toBeNull();
    expect(view.root.querySelector('[data-grid="inventory-indexes"] [data-action="page-size"]')).not.toBeNull();
  });

  describe("Filtro por selo de uso e exportação", () => {
    const need = <T>(value: T | undefined): T => {
      if (value === undefined) throw new Error("faltou");
      return value;
    };
    const base = tablesIndexesResult();
    const withUsage = tablesIndexesResult({
      inventory: {
        ...base.inventory,
        usage_supported: true,
        tables: [
          { ...need(base.inventory.tables[0]), name: "orders", last_used_at: "2026-12-14 09:30", last_used_days: 2, usage_status: "active" },
          { ...need(base.inventory.tables[1]), name: "audit_log", usage_status: "inactive" },
          { ...need(base.inventory.tables[2]), name: "customers", last_used_at: "2026-12-01", last_used_days: 15, usage_status: "idle" },
        ],
      },
    });
    const handlers = (): Record<string, Handler> => ({
      "inventory.tables_indexes": () => ({ ok: true, result: withUsage }),
      "report.save_table": () => ({ ok: true, result: { path: "/tmp/x.csv", cancelled: false } }),
    });
    const pick = (view: { root: HTMLElement }, name: string, value: string): void => {
      const select = view.root.querySelector<HTMLSelectElement>(`select[name="${name}"]`);
      if (!select) throw new Error(`sem ${name}`);
      select.value = value;
      select.dispatchEvent(new Event("change"));
    };

    it("Só ativas, não ativas (parada + inativa), parada e inativa", async () => {
      const { view } = setup(handlers());
      await view.refresh();
      pick(view, "usage-filter", "active");
      expect(rows(view).map((r) => r[0])).toEqual(["public.orders"]);
      pick(view, "usage-filter", "not_active");
      expect(rows(view).map((r) => r[0]).sort()).toEqual(["public.audit_log", "public.customers"]);
      pick(view, "usage-filter", "idle");
      expect(rows(view).map((r) => r[0])).toEqual(["public.customers"]);
      pick(view, "usage-filter", "inactive");
      expect(rows(view).map((r) => r[0])).toEqual(["public.audit_log"]);
      pick(view, "usage-filter", "all");
      expect(rows(view)).toHaveLength(3);
    });

    it("A regra do filtro e o filtro por texto combinam", async () => {
      expect(matchesUsage("not_active", "idle")).toBe(true);
      expect(matchesUsage("not_active", "active")).toBe(false);
      expect(matchesUsage("not_active", "insufficient")).toBe(false);
      const { view } = setup(handlers());
      await view.refresh();
      pick(view, "usage-filter", "not_active");
      const search = view.root.querySelector<HTMLInputElement>('input[name="search"]');
      if (!search) throw new Error("sem busca");
      search.value = "audit";
      search.dispatchEvent(new Event("input"));
      expect(rows(view).map((r) => r[0])).toEqual(["public.audit_log"]);
    });

    it("Exporta as linhas filtradas, nas colunas visíveis, com nome com conexão, filtro e data", async () => {
      const { view, calls } = setup(handlers());
      await view.refresh();
      pick(view, "usage-filter", "not_active");
      click(view.root, '[data-action="export-csv"]');
      await vi.waitFor(() => expect(calls.some((c) => c[0] === "report.save_table")).toBe(true));
      const call = calls.find((c) => c[0] === "report.save_table");
      const params = call?.[1] as { filename: string; format: string; headers: string[]; rows: unknown[][] };
      expect(params.format).toBe("csv");
      expect(params.headers[0]).toBe("Tabela");
      expect(params.headers).not.toContain("Ações");
      expect(params.rows.map((r) => r[0]).sort()).toEqual(["public.audit_log", "public.customers"]);
      expect(params.rows.every((r) => r.length === params.headers.length)).toBe(true);
      expect(params.filename).toMatch(new RegExp(`_tabelas_not-active_\\d{4}-\\d{2}-\\d{2}$`));
      expect(params.filename.startsWith(record.name.toLowerCase().replace(/[^a-z0-9]+/g, "-").replace(/^-|-$/g, ""))).toBe(true);
      click(view.root, '[data-action="export-xlsx"]');
      await vi.waitFor(() => expect(calls.filter((c) => c[0] === "report.save_table")).toHaveLength(2));
      expect((calls.filter((c) => c[0] === "report.save_table")[1]?.[1] as { format: string }).format).toBe("xlsx");
    });
  });
});
