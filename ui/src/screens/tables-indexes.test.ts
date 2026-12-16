import { afterEach, describe, expect, it, vi } from "vitest";
import type { ConnectionRecord } from "../bridge/commands";
import { setLanguage } from "../i18n";
import { diagnosticsResult, tablesIndexesResult } from "../test/fixtures";
import { expectOnlyLanguageTexts, fakeClient, type Handler } from "../test/helpers";
import { createTablesIndexesView, findingsByObject, formatBytes } from "./tables-indexes";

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

  it("ANALYZE e VACUUM em cada tabela do PostgreSQL, e não no MySQL", async () => {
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
