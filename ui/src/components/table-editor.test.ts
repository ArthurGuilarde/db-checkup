import { afterEach, describe, expect, it, vi } from "vitest";
import type { DesignPlan, DesignStatement, DesignRun, TableDesign } from "../bridge/commands";
import { setLanguage } from "../i18n";
import { diagnosticsResult } from "../test/fixtures";
import { expectOnlyLanguageTexts, fakeClient, type Handler } from "../test/helpers";
import { openTableEditor, type TableEditorOptions } from "./table-editor";
import { msgText } from "./table-editor-messages";
import { suggestedIndexName } from "./table-editor-model";

afterEach(() => {
  setLanguage("pt");
  document.body.replaceChildren();
  document.getElementById("toast-region")?.remove();
  vi.useRealTimers();
});

const column = (name: string, type: string, extra: Partial<TableDesign["columns"][number]> = {}): TableDesign["columns"][number] => ({
  name,
  type,
  nullable: false,
  default: null,
  comment: null,
  is_primary: false,
  is_foreign: false,
  referenced: false,
  generated: false,
  auto_increment: false,
  type_locked: null,
  locked: null,
  ...extra,
});

const design = (extra: Partial<TableDesign> = {}): TableDesign => ({
  engine: "postgresql",
  version: "16.16",
  schema: "public",
  table: "orders",
  rows_estimate: 48_000_000,
  bytes: 6_600_000_000,
  safe_mode: false,
  columns: [
    column("id", "bigint", { is_primary: true, type_locked: { code: "fk_column", params: { constraint: "fk_x" } } }),
    column("stock", "integer", { default: "0" }),
  ],
  indexes: [{ name: "orders_pkey", columns: ["id"], is_unique: true, is_primary: true }],
  type_suggestions: ["bigint", "integer"],
  blocked: null,
  ...extra,
});

const plan = (extra: Partial<DesignPlan> = {}): DesignPlan => ({
  statements: [
    { sql: "ALTER TABLE orders ALTER COLUMN stock TYPE bigint", kind: "alter", lock: "all", rewrite: "copy", subject: "stock", notes: [{ code: "rewrites_table", params: { bytes: 1024 } }] },
    { sql: "CREATE INDEX CONCURRENTLY i ON orders (stock)", kind: "index", lock: "none", rewrite: "none", subject: "i", notes: [{ code: "concurrent_index", params: {} }] },
  ],
  problems: [],
  warnings: [{ code: "similar_index", params: { index: "i", existing: "orders_pkey" } }],
  lossy: false,
  needs_name: true,
  ...extra,
});

const run = (extra: Partial<DesignRun> = {}): DesignRun => ({
  status: "ok",
  steps: [{ sql: "ALTER TABLE orders", result: "ALTER TABLE", duration_ms: 1500, error: null }],
  failed_index: null,
  leftover_index: null,
  msg: null,
  duration_ms: 1500,
  entry: {},
  ...extra,
});

const ok = (result: unknown) => () => ({ ok: true, result });
const sleep = (ms = 0) => new Promise((resolve) => setTimeout(resolve, ms));
/** Debounce de 300 ms mais a resposta. */
const planned = () => sleep(330);

async function setup(handlers: Record<string, Handler> = {}, options: Partial<TableEditorOptions> = {}) {
  const { client, calls } = fakeClient({
    "table.design_read": ok(design()),
    "table.design_plan": ok(plan()),
    "table.design_check": ok({ items: [{ level: "ok", msg: { code: "fits", params: { column: "stock" } } }], sessions: [] }),
    "table.design_run": ok(run()),
    ...handlers,
  });
  const editor = openTableEditor(client, {
    connection: { ...diagnosticsResult().connection, name: "Loja" },
    schema: "public",
    table: "orders",
    ...options,
  });
  await sleep();
  return { editor, calls };
}

const $ = <T extends Element = HTMLElement>(selector: string) => document.querySelector(selector) as T;
const button = (action: string) => $<HTMLButtonElement>(`[data-action="${action}"]`);
function type(node: HTMLInputElement | HTMLSelectElement, value: string, event = "input"): void {
  node.value = value;
  node.dispatchEvent(new Event(event, { bubbles: true }));
}
const typeInput = (name: string) => $<HTMLInputElement>(`tr[data-column="${name}"] [name="type"]`);
const plans = (calls: [string, unknown][]) => calls.filter(([c]) => c === "table.design_plan");

describe("editor de tabela", () => {
  it("abas Colunas e Índices, tipo com sugestões, linha mudada com o valor anterior e contagem", async () => {
    await setup({}, { column: "stock" });
    expect(document.activeElement).toBe(typeInput("stock"));
    expect(typeInput("stock").getAttribute("list")).toBeTruthy();
    expect($("datalist").querySelectorAll("option")).toHaveLength(2);
    expect(typeInput("id").disabled).toBe(true);
    expect($('tr[data-column="id"]').textContent).toContain("fk_x");
    type(typeInput("stock"), "bigint");
    const row = $('tr[data-column="stock"]');
    expect(row.hasAttribute("data-changed")).toBe(true);
    expect(row.textContent).toContain("antes: integer");
    expect($('[data-tab="columns"] .te-badge').textContent).toBe("1");
    expect($(".te-count").textContent).toBe("1 alteração ainda não gravada");
    expect($(".te-head").textContent).toContain("PostgreSQL 16.16");
    expect($(".te-head").textContent).toContain("48 milhões");
  });

  it("pede o plano com espera de 300 ms, manda só o que mudou e bloqueia o botão até chegar", async () => {
    const { calls } = await setup();
    const verify = button("verify-design");
    expect(verify.disabled).toBe(true);
    type(typeInput("stock"), "big");
    type(typeInput("stock"), "bigint");
    type($<HTMLInputElement>('tr[data-column="stock"] [name="default"]'), "", "input");
    expect(plans(calls)).toHaveLength(0);
    expect(verify.disabled).toBe(true);
    await planned();
    expect(plans(calls)).toHaveLength(1);
    expect((plans(calls)[0]?.[1] as { changes: unknown }).changes).toEqual({
      columns: [{ name: "stock", type: "bigint", default: null }],
      indexes: [],
      lock_wait_s: 5,
    });
    expect(verify.disabled).toBe(false);
    expect($(".te-sql").textContent).toContain("-- 1. muda stock");
    expect($(".te-cards").textContent).toContain("Trava tudo");
    expect($(".te-cards").textContent).toContain("Não trava");
    expect($(".te-cards").textContent).toContain("Índices parecidos");
    type(typeInput("stock"), "text");
    expect(verify.disabled).toBe(true);
  });

  it("resposta de plano antiga é descartada", async () => {
    const waiting: ((value: unknown) => void)[] = [];
    await setup({ "table.design_plan": () => new Promise((resolve) => waiting.push(resolve)) });
    type(typeInput("stock"), "bigint");
    await planned();
    type(typeInput("stock"), "numeric");
    await planned();
    waiting[1]?.({ ok: true, result: plan({ statements: [{ ...(plan().statements[0] as DesignStatement), sql: "NOVO" }] }) });
    waiting[0]?.({ ok: true, result: plan({ statements: [{ ...(plan().statements[0] as DesignStatement), sql: "VELHO" }] }) });
    await sleep();
    expect($(".te-sql").textContent).toBe("NOVO;");
  });

  it("problema mostra o motivo, marca a coluna e não deixa executar", async () => {
    await setup({ "table.design_plan": ok(plan({ statements: [], problems: [{ code: "invalid_type", params: { column: "stock" } }] })) });
    type(typeInput("stock"), "abc");
    await planned();
    expect($(".te-cards").textContent).toContain("O tipo de stock não é válido.");
    expect($('tr[data-column="stock"]').hasAttribute("data-problem")).toBe(true);
    expect(button("verify-design").disabled).toBe(true);
  });

  it("índice com várias colunas em ordem, nome sugerido até editar, único e CONCURRENTLY", async () => {
    const { calls } = await setup({}, { newIndex: true });
    expect($('[data-tab="indexes"]').getAttribute("aria-selected")).toBe("true");
    const add = () => $<HTMLSelectElement>('[name="add-column"]');
    const name = () => $<HTMLInputElement>('[name="index-name"]');
    expect($(".te-count").textContent).toBe("Nenhuma alteração ainda");
    type(add(), "stock", "change");
    type(add(), "id", "change");
    expect(name().value).toBe("idx_orders_stock_id");
    button("column-down").click();
    expect(name().value).toBe("idx_orders_id_stock");
    type($<HTMLSelectElement>('.te-chip:nth-child(2) [name="direction"]'), "desc", "change");
    await planned();
    expect((plans(calls).at(-1)?.[1] as { changes: unknown }).changes).toMatchObject({
      indexes: [{ name: "idx_orders_id_stock", columns: [{ name: "id", desc: false }, { name: "stock", desc: true }], unique: false, concurrently: true }],
    });
    type(name(), "meu_idx");
    button("column-remove").click();
    expect(name().value).toBe("meu_idx");
    button("new-index").click();
    expect(document.querySelectorAll(".te-index")).toHaveLength(2);
    expect($('[name="concurrently"]')).not.toBeNull();
  });

  it("nome sugerido é cortado a 63 caracteres; MySQL não tem CONCURRENTLY", async () => {
    expect(suggestedIndexName("t".repeat(50), ["c".repeat(50)])).toHaveLength(63);
    await setup({ "table.design_read": ok(design({ engine: "mysql" })) }, { newIndex: true });
    expect($('[name="concurrently"]')).toBeNull();
  });

  it("abrir no Editor SQL leva os comandos do plano", async () => {
    const openSql = vi.fn();
    await setup({}, { openSql });
    type(typeInput("stock"), "bigint");
    await planned();
    button("open-sql").click();
    expect(openSql).toHaveBeenCalledWith(expect.stringContaining("ALTER TABLE orders ALTER COLUMN stock TYPE bigint;"));
    expect($(".te-editor")).toBeNull();
  });

  it("fechar com mudanças pede confirmação (botão e Esc); sem mudanças fecha direto", async () => {
    await setup();
    type(typeInput("stock"), "bigint");
    $(".te-modal").dispatchEvent(new KeyboardEvent("keydown", { key: "Escape", bubbles: true, cancelable: true }));
    await sleep();
    expect(document.body.textContent).toContain("Descartar as mudanças?");
    button("cancel").click();
    await sleep();
    expect($(".te-editor")).not.toBeNull();
    button("discard-design").click();
    await sleep();
    button("confirm").click();
    await sleep();
    expect($(".te-editor")).toBeNull();
    await setup();
    button("discard-design").click();
    expect($(".te-editor")).toBeNull();
  });

  it("com o modo seguro ligado, explica como desligar e não verifica", async () => {
    const { calls } = await setup({ "table.design_read": ok(design({ safe_mode: true })) });
    expect($(".te-safe-note").textContent).toContain("Modo seguro ligado");
    type(typeInput("stock"), "bigint");
    await planned();
    button("verify-design").click();
    await sleep();
    expect(document.body.textContent).toContain("vá em Conexões e clique em Desligar");
    expect(calls.some(([c]) => c === "table.design_check")).toBe(false);
  });

  async function toCheck(handlers: Record<string, Handler> = {}, options: Partial<TableEditorOptions> = {}) {
    const state = await setup(handlers, options);
    type(typeInput("stock"), "bigint");
    await planned();
    button("verify-design").click();
    await sleep();
    return state;
  }

  it("avisa que a tabela do outro lado da chave estrangeira também trava", async () => {
    const statements = plan().statements.map((s, i) => (i === 0 ? { ...s, notes: [{ code: "locks_related", params: { tables: "public.customers" } }] } : s));
    await toCheck({
      "table.design_plan": ok(plan({ statements })),
      "table.design_check": ok({ items: [{ level: "warn", msg: { code: "open_transactions_related", params: { tables: "public.customers", count: 1, seconds: 60 } } }], sessions: [] }),
    });
    const text = $(".te-check").textContent ?? "";
    expect(text).toContain("Por causa da chave estrangeira, public.customers também trava.");
    expect(text).toContain("usando public.customers há 1 min");
    button("check-back").click();
  });

  it("a verificação mostra itens e sessões e pede o nome da tabela", async () => {
    await toCheck({
      "table.design_check": ok({
        items: [{ level: "warn", msg: { code: "open_transactions", params: { count: 1, seconds: 720 } } }],
        sessions: [{ pid: 7571647, user: "etl_ic", seconds: 720 }],
      }),
    });
    const text = $(".te-check").textContent ?? "";
    expect(text).toContain("Executar em Loja?");
    expect(text).toContain("há 12 min");
    expect(text).toContain("Sessão 7571647, usuário etl_ic");
    expect(text).toContain("Leituras e gravações em orders param até terminar");
    const execute = button("run-design");
    expect(execute.disabled).toBe(true);
    type($<HTMLInputElement>('[name="typed_name"]'), "order");
    expect(execute.disabled).toBe(true);
    type($<HTMLInputElement>('[name="typed_name"]'), "orders");
    expect(execute.disabled).toBe(false);
    button("check-back").click();
    await sleep();
    expect($(".te-check")).toBeNull();
    expect($(".te-editor")).not.toBeNull();
  });

  it("item de erro impede executar mesmo com o nome certo", async () => {
    await toCheck({ "table.design_check": ok({ items: [{ level: "error", msg: { code: "does_not_fit", params: { column: "stock", count: 3 } } }], sessions: [] }) });
    type($<HTMLInputElement>('[name="typed_name"]'), "orders");
    expect(button("run-design").disabled).toBe(true);
    expect($(".te-check").textContent).toContain("Impede executar:");
  });

  async function confirmRun() {
    type($<HTMLInputElement>('[name="typed_name"]'), "orders");
    button("run-design").click();
    await sleep();
  }

  it("executa com os comandos mostrados, mostra o relatório e avisa para reler", async () => {
    const onChanged = vi.fn();
    const { calls } = await toCheck(
      {
        "table.design_run": ok(
          run({ status: "error", failed_index: 0, leftover_index: { name: "i", drop_sql: "DROP INDEX i;" }, msg: { code: "lock_timeout", params: { seconds: 5 } }, steps: [{ sql: "A", result: "", duration_ms: 5000, error: "lock timeout" }] }),
        ),
      },
      { onChanged },
    );
    await confirmRun();
    expect(calls.find(([c]) => c === "table.design_run")?.[1]).toMatchObject({
      confirmed: true,
      typed_name: "orders",
      statements: plan().statements.map((s) => s.sql),
    });
    expect(onChanged).toHaveBeenCalledOnce();
    const report = $(".te-report").textContent ?? "";
    expect(report).toContain("A tabela ficou ocupada por mais de 5 s");
    expect(report).toContain("Não rodaram");
    expect(report).toContain("DROP INDEX i;");
    expect($(".te-editor")).toBeNull();
  });

  it("a janela de andamento tem Minimizar e Parar, que cancela pelo run_id", async () => {
    let finish: (value: unknown) => void = () => {};
    const { calls } = await toCheck({
      "table.design_run": () => new Promise((resolve) => (finish = resolve)),
      "commands.cancel": ok({ sent: 1 }),
    });
    await confirmRun();
    expect(button("hide-execution")).not.toBeNull();
    button("stop-execution").click();
    expect(button("stop-execution").disabled).toBe(true);
    await sleep();
    expect(calls.some(([c]) => c === "commands.cancel")).toBe(true);
    finish({ ok: true, result: run({ status: "cancelled", msg: { code: "stopped", params: {} } }) });
    await sleep();
    expect(document.body.textContent).toContain("A alteração de public.orders foi parada");
  });

  it("erro antes de rodar (plan_changed) não relê e permite voltar ao editor", async () => {
    const onChanged = vi.fn();
    await toCheck({ "table.design_run": () => ({ ok: false, error: { code: "plan_changed", message: "x" } }) }, { onChanged });
    await confirmRun();
    expect(document.body.textContent).toContain("Nada foi executado");
    expect(onChanged).not.toHaveBeenCalled();
    button("confirm").click();
    await sleep();
    expect(typeInput("stock").value).toBe("bigint");
  });

  it("sem conexão ligada, oferece conectar e lê de novo", async () => {
    let connected = false;
    await setup(
      { "table.design_read": () => (connected ? { ok: true, result: design() } : { ok: false, error: { code: "not_connected", message: "x" } }) },
      { connect: () => Promise.resolve((connected = true)) },
    );
    button("editor-connect").click();
    await sleep();
    expect(typeInput("stock")).not.toBeNull();
  });

  it("só textos do idioma escolhido e todos os códigos do contrato têm tradução", async () => {
    await setup({}, { newIndex: true });
    type($<HTMLSelectElement>('[name="add-column"]'), "stock", "change");
    await planned();
    expectOnlyLanguageTexts($(".te-editor"));
    const codes = "fk_column view_column generated_column primary_nullable partitioned_table invalid_type invalid_default default_required_not_null index_exists index_no_columns index_unknown_column index_name_invalid index_text_needs_length unknown_column not_innodb copies_table rewrites_table rebuilds_table scans_table metadata_only online_index blocking_index concurrent_index rebuilds_indexes analyze_after uses_cast locks_related open_transactions_related lossy_round lossy_cut may_not_fit similar_index replaces_index not_strict fits does_not_fit would_round has_nulls no_nulls not_checked duplicates no_duplicates fk_free open_transactions no_open_transactions sessions_unknown lock_timeout invalid_index_left stopped".split(" ");
    for (const language of ["pt", "en"] as const) {
      setLanguage(language);
      for (const code of codes) expect(msgText({ code, params: {} }), code).not.toContain(`(${language === "pt" ? "código" : "code"} `);
      // 0 s não é tempo estourado: o texto diz outro motivo
      expect(msgText({ code: "not_checked", params: { column: "stock", seconds: 10 } })).toContain("10 s");
      expect(msgText({ code: "not_checked", params: { column: "stock", seconds: 0 } })).not.toContain("0 s");
      expect(msgText({ code: "novo_codigo", params: {} })).toContain("novo_codigo");
    }
  });
});
