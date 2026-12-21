import { afterEach, describe, expect, it, vi } from "vitest";
import type {
  CompareResult,
  HeavyQueriesResult,
  HeavyQuery,
  SnapshotInfo,
} from "../bridge/commands";
import type { InspectionItem } from "../components/inspection";
import { setLanguage } from "../i18n";
import { diagnosticsResult } from "../test/fixtures";
import {
  expectOnlyLanguageTexts,
  fakeClient,
  type Handler,
} from "../test/helpers";
import {
  clampLimit,
  createQueriesView,
  formatMs,
  summarizeSql,
} from "./queries";

const record = diagnosticsResult().connection;

function must<T>(value: T | null | undefined): T {
  if (value === null || value === undefined)
    throw new Error("elemento não encontrado");
  return value;
}

function query(
  change: Partial<HeavyQuery> & Pick<HeavyQuery, "rank" | "key">,
): HeavyQuery {
  return {
    schema: "shop",
    user: "app",
    sql: "SELECT * FROM orders o JOIN customers c ON c.id = o.cid WHERE o.id = $1",
    sample_sql: null,
    calls: 10,
    total_ms: 5000,
    mean_ms: 500,
    max_ms: 900,
    rows: 40,
    rows_read: 9000,
    no_index_calls: null,
    tables: [
      { schema: "", name: "orders" },
      { schema: "", name: "customers" },
    ],
    truncated: false,
    first_seen: null,
    last_seen: null,
    hint: null,
    ...change,
  };
}

function result(change: Partial<HeavyQueriesResult> = {}): HeavyQueriesResult {
  return {
    engine: "postgresql",
    available: true,
    reason: null,
    howto: null,
    intervention: null,
    since: "2026-12-06T12:00:00+00:00",
    until: "2026-12-16T12:00:00+00:00",
    sort: "total_time",
    limit: 20,
    table: null,
    schema: null,
    schemas: ["shop"],
    include_system: false,
    accumulated: true,
    rows_read_kind: "blocks",
    candidates: 5,
    matched: 2,
    hidden: 0,
    queries: [
      query({ rank: 1, key: "a" }),
      query({
        rank: 2,
        key: "b",
        sql: "UPDATE stock SET q = 1",
        calls: 90000,
        total_ms: 1800,
      }),
    ],
    ...change,
  };
}

function setup(handlers: Record<string, Handler>) {
  const { client, calls: all } = fakeClient({
    "queries.snapshots": () => ({ ok: true, result: [] }),
    ...handlers,
  });
  const calls = all;
  const inspected: (InspectionItem | null)[] = [];
  const view = createQueriesView(client, {
    connectionId: () => 1,
    connection: () => record,
    askPassword: vi.fn(),
    inspect: (build) => inspected.push(build ? build() : null),
  });
  document.body.append(view.root);
  return { view, calls, inspected };
}

afterEach(() => {
  setLanguage("pt");
  document.body.replaceChildren();
});

/** As chamadas da aba sem a leitura local dos snapshots. */
const own = (calls: [string, unknown][]): [string, unknown][] =>
  calls.filter((c) => c[0] !== "queries.snapshots");

describe("aba Consultas", () => {
  it("formata tempos e resume o SQL", () => {
    expect(formatMs(0.5)).toBe("0.50 ms");
    expect(formatMs(850)).toBe("850 ms");
    expect(formatMs(1200)).toBe("1.2 s");
    expect(formatMs(185_000)).toBe("3 min 5 s");
    expect(summarizeSql("SELECT   a\n FROM t", 50)).toBe("SELECT a FROM t");
    expect(summarizeSql("x".repeat(200), 20)).toHaveLength(20);
    expect(clampLimit(0)).toBe(1);
    expect(clampLimit(9999)).toBe(200);
    expect(clampLimit(Number.NaN)).toBe(20);
  });

  it("pede o top 20 por tempo total e mostra a grade e o aviso de acumulado", async () => {
    const { view, calls } = setup({
      "queries.top": () => ({ ok: true, result: result() }),
    });
    await view.refresh();
    expect(own(calls)[0]).toEqual([
      "queries.top",
      expect.objectContaining({
        id: 1,
        sort: "total_time",
        limit: 20,
        table: null,
        include_system: false,
      }),
    ]);
    const rows = view.root.querySelectorAll(".queries-table tbody tr");
    expect(rows).toHaveLength(2);
    expect(rows[0]?.textContent).toContain("SELECT * FROM orders");
    expect(rows[0]?.textContent).toContain("5.0 s");
    expect(
      view.root.querySelector("[data-accumulated]")?.textContent,
    ).toContain("Não é histórico por horário");
  });

  it("ordenação, quantidade e tabela voltam ao servidor", async () => {
    const { view, calls } = setup({
      "queries.top": () => ({ ok: true, result: result() }),
    });
    await view.refresh();
    const sort = must(
      view.root.querySelector<HTMLSelectElement>("[name=queries-sort]"),
    );
    sort.value = "calls";
    sort.dispatchEvent(new Event("change"));
    const limit = must(
      view.root.querySelector<HTMLInputElement>("[name=queries-limit]"),
    );
    limit.value = "500";
    const table = must(
      view.root.querySelector<HTMLInputElement>("[name=queries-table]"),
    );
    table.value = " shop.orders ";
    table.dispatchEvent(new Event("change"));
    await vi.waitFor(() => expect(own(calls).length).toBeGreaterThanOrEqual(3));
    const last = must(own(calls).at(-1))[1] as Record<string, unknown>;
    expect(last).toMatchObject({
      sort: "calls",
      limit: 200,
      table: "shop.orders",
    });
  });

  it("clicar numa linha mostra o SQL completo na Inspeção; MySQL avisa que o exemplo tem valores", async () => {
    const mysql = result({
      engine: "mysql",
      rows_read_kind: "rows_examined",
      queries: [
        query({
          rank: 1,
          key: "m",
          user: null,
          sample_sql: "SELECT * FROM orders WHERE id = 7",
          sql: "SELECT * FROM `orders` WHERE `id` = ?",
        }),
      ],
    });
    const { view, inspected } = setup({
      "queries.top": () => ({ ok: true, result: mysql }),
    });
    await view.refresh();
    must(
      view.root.querySelector<HTMLElement>(".queries-table tbody tr"),
    ).click();
    const shown = must(inspected.at(-1));
    expect(shown.query?.sql).toBe("SELECT * FROM `orders` WHERE `id` = ?");
    expect(shown.title).toBe("Consulta #1");
    const sample = shown.fields.find((f) => f.label === "Exemplo com valores");
    expect((sample?.value as HTMLElement).textContent).toContain(
      "dados de clientes",
    );
    expect(
      view.root.querySelector(".queries-table thead")?.textContent,
    ).not.toContain("Usuário");
  });

  it("filtro por tabela diz que é aproximado e o vazio diz quantas leu", async () => {
    const { view } = setup({
      "queries.top": () => ({
        ok: true,
        result: result({ table: "nada", queries: [], matched: 0 }),
      }),
    });
    await view.refresh();
    expect(view.root.textContent).toContain("aproximado");
    expect(view.root.querySelector(".diag-empty")?.textContent).toContain("5");
  });

  it("sem a fonte mostra o motivo e o botão da intervenção, e recarrega depois", async () => {
    const off = result({
      available: false,
      reason: "pgss_missing",
      intervention: "postgresql.pgss.create_extension",
      queries: [],
    });
    const { view, calls } = setup({
      "queries.top": () => ({ ok: true, result: off }),
      "interventions.preview": () => ({
        ok: false,
        error: { code: "intervention_not_found", message: "x" },
      }),
    });
    await view.refresh();
    expect(
      view.root.querySelector("[data-reason=pgss_missing]"),
    ).not.toBeNull();
    expect(view.root.querySelector(".queries-table")).toBeNull();
    must(
      view.root.querySelector<HTMLElement>("[data-action=turn-on-queries]"),
    ).click();
    await vi.waitFor(() =>
      expect(calls.some((c) => c[0] === "interventions.preview")).toBe(true),
    );
    expect(
      must(calls.find((c) => c[0] === "interventions.preview"))[1],
    ).toMatchObject({ intervention: "postgresql.pgss.create_extension" });
  });

  it("reinício necessário só explica, sem botão", async () => {
    const off = result({
      available: false,
      reason: "pgss_needs_restart",
      howto: "shared_preload_libraries = 'pg_stat_statements'",
      queries: [],
    });
    const { view } = setup({
      "queries.top": () => ({ ok: true, result: off }),
    });
    await view.refresh();
    expect(view.root.querySelector("[data-action=turn-on-queries]")).toBeNull();
    expect(view.root.textContent).toContain("shared_preload_libraries");
  });

  it("textos em PT e em EN", async () => {
    const { view } = setup({
      "queries.top": () => ({ ok: true, result: result() }),
    });
    await view.refresh();
    expectOnlyLanguageTexts(view.root);
  });

  const snaps: SnapshotInfo[] = [
    {
      id: 2,
      taken_at: "2026-12-16T11:00:00+00:00",
      stats_since: null,
      items: 40,
    },
    {
      id: 1,
      taken_at: "2026-12-15T11:00:00+00:00",
      stats_since: null,
      items: 38,
    },
  ];

  function compareResult(change: Partial<CompareResult> = {}): CompareResult {
    return {
      engine: "postgresql",
      available: true,
      reason: null,
      period_from: "2026-12-15T11:00:00+00:00",
      period_to: "2026-12-16T12:00:00+00:00",
      to_now: true,
      incomplete: false,
      sort: "total_time",
      limit: 20,
      table: null,
      schema: null,
      schemas: ["shop"],
      matched: 1,
      queries: [
        query({ rank: 1, key: "a", calls: 4, total_ms: 4000, mean_ms: 1000 }),
      ],
      ...change,
    };
  }

  function select(
    view: { root: HTMLElement },
    name: string,
  ): HTMLSelectElement {
    return must(view.root.querySelector<HTMLSelectElement>(`[name=${name}]`));
  }

  it("modo comparar pede a diferença entre o snapshot e agora e avisa que não é acumulado", async () => {
    const { view, calls } = setup({
      "queries.top": () => ({ ok: true, result: result() }),
      "queries.snapshots": () => ({ ok: true, result: snaps }),
      "queries.compare": () => ({ ok: true, result: compareResult() }),
    });
    await view.refresh();
    const mode = select(view, "queries-mode");
    mode.value = "compare";
    mode.dispatchEvent(new Event("change"));
    await vi.waitFor(() =>
      expect(calls.some((c) => c[0] === "queries.compare")).toBe(true),
    );
    expect(
      must(calls.find((c) => c[0] === "queries.compare"))[1],
    ).toMatchObject({ id: 1, from_id: 2, to_id: null, sort: "total_time" });
    await vi.waitFor(() =>
      expect(
        view.root.querySelector("[data-accumulated=false]"),
      ).not.toBeNull(),
    );
    expect(view.root.textContent).toContain("Diferença entre");
    expect(view.root.querySelector("[data-incomplete]")).toBeNull();
    expect(view.root.querySelectorAll(".queries-table tbody tr")).toHaveLength(
      1,
    );
  });

  it("reset no meio do período mostra o aviso de incompleto", async () => {
    const { view } = setup({
      "queries.top": () => ({ ok: true, result: result() }),
      "queries.snapshots": () => ({ ok: true, result: snaps }),
      "queries.compare": () => ({
        ok: true,
        result: compareResult({ incomplete: true }),
      }),
    });
    await view.refresh();
    const mode = select(view, "queries-mode");
    mode.value = "compare";
    mode.dispatchEvent(new Event("change"));
    await vi.waitFor(() =>
      expect(view.root.querySelector("[data-incomplete]")).not.toBeNull(),
    );
  });

  it("sem snapshots o modo comparar explica o que fazer", async () => {
    const { view, calls } = setup({
      "queries.top": () => ({ ok: true, result: result() }),
    });
    await view.refresh();
    const mode = select(view, "queries-mode");
    mode.value = "compare";
    mode.dispatchEvent(new Event("change"));
    await vi.waitFor(() =>
      expect(view.root.textContent).toContain("Ainda não há snapshots"),
    );
    expect(calls.some((c) => c[0] === "queries.compare")).toBe(false);
  });

  it("Guardar snapshot chama a ponte e relê a lista", async () => {
    let saved = false;
    const { view, calls } = setup({
      "queries.top": () => ({ ok: true, result: result() }),
      "queries.snapshots": () => ({ ok: true, result: saved ? snaps : [] }),
      "queries.snapshot": () => {
        saved = true;
        return { ok: true, result: snaps[0] };
      },
    });
    await view.refresh();
    must(
      view.root.querySelector<HTMLElement>("[data-action=save-snapshot]"),
    ).click();
    await vi.waitFor(() =>
      expect(calls.filter((c) => c[0] === "queries.snapshots")).toHaveLength(2),
    );
    expect(calls.some((c) => c[0] === "queries.snapshot")).toBe(true);
    expect(select(view, "queries-from").options).toHaveLength(2);
  });

  it("Apagar snapshot pede confirmação e só então chama a ponte", async () => {
    const { view, calls } = setup({
      "queries.top": () => ({ ok: true, result: result() }),
      "queries.snapshots": () => ({ ok: true, result: snaps }),
      "queries.compare": () => ({ ok: true, result: compareResult() }),
      "queries.snapshot_delete": () => ({ ok: true, result: true }),
    });
    await view.refresh();
    const mode = select(view, "queries-mode");
    mode.value = "compare";
    mode.dispatchEvent(new Event("change"));
    await vi.waitFor(() =>
      expect(
        view.root.querySelector("[data-accumulated=false]"),
      ).not.toBeNull(),
    );
    must(
      view.root.querySelector<HTMLElement>("[data-action=delete-snapshot]"),
    ).click();
    const confirm = await vi.waitFor(() =>
      must(document.querySelector<HTMLElement>("[data-action=confirm]")),
    );
    expect(calls.some((c) => c[0] === "queries.snapshot_delete")).toBe(false);
    confirm.click();
    await vi.waitFor(() =>
      expect(calls.some((c) => c[0] === "queries.snapshot_delete")).toBe(true),
    );
    expect(
      must(calls.find((c) => c[0] === "queries.snapshot_delete"))[1],
    ).toEqual({ id: 1, snapshot_id: 2 });
  });
});

describe("Aba Consultas clara", () => {
  const commit = query({
    rank: 1,
    key: "c",
    sql: "COMMIT",
    calls: 3_000_000,
    total_ms: 900_000,
    hint: {
      id: "commit",
      title: { pt: "COMMIT / END", en: "COMMIT / END" },
      meaning: {
        pt: "Fecha uma transação: muitos COMMITs costumam ser muitas transações pequenas.",
        en: "Closes a transaction: many COMMITs usually mean many small transactions.",
      },
    },
  });

  it("A grade de Consultas é a da grade única (ordenar, colunas, paginar) e o ranking segue na ordem do servidor", async () => {
    const { view } = setup({ "queries.top": () => ({ ok: true, result: result() }) });
    await view.refresh();
    const root = view.root;
    expect(root.querySelector('[data-grid="queries"] [data-action="choose-columns"]')).not.toBeNull();
    expect(root.querySelector('[data-grid="queries"] [data-action="page-size"]')).not.toBeNull();
    const ranks = () => [...root.querySelectorAll("tbody tr td:first-child")].map((td) => td.textContent);
    expect(ranks()).toEqual(["1", "2"]);
    root.querySelector<HTMLElement>('[data-sort="calls"]')?.click();
    expect(ranks()).toEqual(["2", "1"]); // mais execuções primeiro
  });

  it("Ordenação, modo e filtros têm nome legível e rótulo visível, em PT e EN, já na primeira vez", async () => {
    const { view } = setup({ "queries.top": () => ({ ok: true, result: result() }) });
    const texts = (name: string) =>
      [...(view.root.querySelector<HTMLSelectElement>(`select[name="${name}"]`)?.options ?? [])].map((o) => o.textContent);
    expect(texts("queries-sort")).toEqual(["Tempo total", "Tempo médio", "Execuções", "Linhas lidas"]);
    expect(texts("queries-mode")).toEqual(["Acumulado", "Comparar dois momentos"]);
    const captions = [...view.root.querySelectorAll(".queries-field-label")].map((n) => n.textContent);
    // inclui o seletor Banco / schema, também com rótulo visível
    expect(captions).toEqual(["Ordenar por", "Quantas consultas mostrar", "Banco / schema", "Modo", "De (snapshot inicial)", "Até (snapshot final)"]);
    setLanguage("en");
    expect(texts("queries-sort")).toEqual(["Total time", "Mean time", "Executions", "Rows read"]);
    // nenhuma opção mostra o id cru (total_time, compare...)
    for (const option of view.root.querySelectorAll("select option")) {
      const raw = (option as HTMLOptionElement).value;
      if (raw !== "") expect(option.textContent).not.toBe(raw);
    }
    const first = view.root.querySelector<HTMLSelectElement>('select[name="queries-to"]')?.options[0];
    expect(first?.textContent).toBe("Now");
  });

  it("A linha de COMMIT mostra a dica do pacote e a Inspeção explica o que significa", async () => {
    const { view, inspected } = setup({
      "queries.top": () => ({ ok: true, result: result({ queries: [commit, query({ rank: 2, key: "b" })] }) }),
    });
    await view.refresh();
    const chips = view.root.querySelectorAll<HTMLElement>(".queries-hint");
    expect(chips).toHaveLength(1); // só quem tem padrão conhecido
    expect(chips[0]?.textContent).toBe("COMMIT / END");
    expect(chips[0]?.title).toContain("muitas transações pequenas");
    view.root.querySelector<HTMLElement>('tr[data-key="c"] td:nth-child(3)')?.click();
    const item = inspected.at(-1);
    expect(item?.fields[0]?.label).toBe("O que isso significa");
    expect((item?.fields[0]?.value as HTMLElement).textContent).toContain("transações pequenas");
    setLanguage("en");
    expect(view.root.querySelector<HTMLElement>(".queries-hint")?.title).toContain("many small transactions");
  });

  it("Explica o que é cada linha, sem texto de outro idioma", async () => {
    const { view } = setup({ "queries.top": () => ({ ok: true, result: result() }) });
    await view.refresh();
    expect(view.root.querySelector(".queries-rows-meaning")?.textContent).toContain("Cada linha é um tipo de consulta");
    expectOnlyLanguageTexts(view.root);
  });
});


describe("filtro por banco/schema inteiro", () => {
  const options = (view: { root: HTMLElement }) =>
    [...must(view.root.querySelector<HTMLSelectElement>("[name=queries-schema]")).options].map(
      (o) => [o.value, o.textContent],
    );

  it("o seletor começa em Todos e lista os bancos/schemas da leitura", async () => {
    const { view, calls } = setup({
      "queries.top": () => ({
        ok: true,
        result: result({ engine: "mysql", schemas: ["ic_ferramentas", "sql_devnegocios"] }),
      }),
    });
    expect(options(view)).toEqual([["", "Todos"]]);
    await view.refresh();
    expect(own(calls)[0]?.[1]).toMatchObject({ schema: null });
    expect(options(view)).toEqual([
      ["", "Todos"],
      ["ic_ferramentas", "ic_ferramentas"],
      ["sql_devnegocios", "sql_devnegocios"],
    ]);
    setLanguage("en");
    expect(options(view)[0]).toEqual(["", "All"]);
  });

  it("escolher um schema relê só dele, junto com o filtro de tabela, e explica o filtro", async () => {
    const { view, calls } = setup({
      "queries.top": (params) => ({
        ok: true,
        result: result({
          engine: "mysql",
          schemas: ["ic_ferramentas", "sql_devnegocios"],
          schema: ((params as Record<string, unknown>).schema as string | null) ?? null,
        }),
      }),
    });
    await view.refresh();
    const schema = must(view.root.querySelector<HTMLSelectElement>("[name=queries-schema]"));
    schema.value = "sql_devnegocios";
    schema.dispatchEvent(new Event("change"));
    await vi.waitFor(() => expect(own(calls)).toHaveLength(2));
    expect(must(own(calls).at(-1))[1]).toMatchObject({ schema: "sql_devnegocios", table: null });
    await vi.waitFor(() =>
      expect(view.root.querySelector(".queries-schema-note")?.textContent).toContain("sql_devnegocios"),
    );
    expect(schema.value).toBe("sql_devnegocios");
    const table = must(view.root.querySelector<HTMLInputElement>("[name=queries-table]"));
    table.value = "MensalSFN";
    table.dispatchEvent(new Event("change"));
    await vi.waitFor(() => expect(own(calls)).toHaveLength(3));
    expect(must(own(calls).at(-1))[1]).toMatchObject({ schema: "sql_devnegocios", table: "MensalSFN" });
  });

  it("o schema escolhido continua no seletor mesmo sem vir na lista nova", async () => {
    let schemas = ["a", "b"];
    const { view } = setup({ "queries.top": () => ({ ok: true, result: result({ schemas }) }) });
    await view.refresh();
    const schema = must(view.root.querySelector<HTMLSelectElement>("[name=queries-schema]"));
    schema.value = "b";
    schemas = ["a"];
    await view.refresh();
    expect(schema.value).toBe("b");
    expect(options(view).map((o) => o[0])).toEqual(["", "b", "a"]);
  });

  it("comparar dois momentos também filtra pelo schema", async () => {
    const snaps: SnapshotInfo[] = [
      { id: 2, taken_at: "2026-12-16T11:00:00+00:00", stats_since: null, items: 40 },
    ];
    const { view, calls } = setup({
      "queries.top": () => ({ ok: true, result: result({ schemas: ["shop", "erp"] }) }),
      "queries.snapshots": () => ({ ok: true, result: snaps }),
      "queries.compare": () => ({
        ok: true,
        result: {
          engine: "postgresql",
          available: true,
          reason: null,
          period_from: "2026-12-16T11:00:00+00:00",
          period_to: "2026-12-16T12:00:00+00:00",
          to_now: true,
          incomplete: false,
          sort: "total_time",
          limit: 20,
          table: null,
          schema: "erp",
          schemas: ["erp", "shop"],
          matched: 0,
          queries: [],
        } satisfies CompareResult,
      }),
    });
    await view.refresh();
    must(view.root.querySelector<HTMLSelectElement>("[name=queries-schema]")).value = "erp";
    const mode = must(view.root.querySelector<HTMLSelectElement>("[name=queries-mode]"));
    mode.value = "compare";
    mode.dispatchEvent(new Event("change"));
    await vi.waitFor(() => expect(calls.some((c) => c[0] === "queries.compare")).toBe(true));
    expect(must(calls.find((c) => c[0] === "queries.compare"))[1]).toMatchObject({ schema: "erp" });
  });

  it("Ver em Consultas (Acompanhar) limpa o schema para a tabela não sumir", async () => {
    const { view, calls } = setup({
      "queries.top": () => ({ ok: true, result: result({ schemas: ["shop", "erp"] }) }),
    });
    await view.refresh();
    must(view.root.querySelector<HTMLSelectElement>("[name=queries-schema]")).value = "erp";
    await view.focusTable("shop.orders");
    expect(must(own(calls).at(-1))[1]).toMatchObject({ schema: null, table: "shop.orders" });
  });
  describe("consulta cortada pelo servidor no MySQL", () => {
    const cut = "SELECT `$Table` . `Chave` AS `Chave` , `$Table` . `Valor` AS";
    const full = "select `$Table`.`Chave` as `Chave`, `$Table`.`Valor` as `Valor` from f_cartao as `$Table`";
    function mysql(change: Partial<HeavyQuery>): HeavyQueriesResult {
      return result({
        engine: "mysql",
        rows_read_kind: "rows_examined",
        text_limits: { digest: 1024, sql_text: 2048 },
        queries: [query({ rank: 1, key: "c", user: null, sql: cut, truncated: true, tables: [], ...change })],
      });
    }
    async function open(change: Partial<HeavyQuery>) {
      const writes: string[] = [];
      Object.defineProperty(navigator, "clipboard", {
        configurable: true,
        value: { writeText: (text: string) => { writes.push(text); return Promise.resolve(); } },
      });
      const { view, inspected } = setup({ "queries.top": () => ({ ok: true, result: mysql(change) }) });
      await view.refresh();
      must(view.root.querySelector<HTMLElement>(".queries-table tbody tr")).click();
      return { view, shown: must(inspected.at(-1)), writes };
    }

    it("sem texto inteiro, selo cortada na grade, motivo e parâmetros na Inspeção, aviso ao copiar", async () => {
      const { view, shown, writes } = await open({ sample_sql: "select 1 ...", sample_truncated: true });
      const badge = must(view.root.querySelector<HTMLElement>(".queries-table [data-query-cut]"));
      expect(badge.textContent).toBe("cortada");
      expect(badge.title).toContain("1.024 bytes");
      const note = must(shown.query?.note as HTMLElement | null).textContent ?? "";
      expect(note).toContain("não marca o corte");
      expect(note).toContain("max_digest_length");
      expect(note).toContain("performance_schema_max_digest_length");
      expect(note).toContain("performance_schema_max_sql_text_length");
      expect(note).toContain("2.048 bytes");
      expect(note).toContain("reinicie");
      expect(shown.query?.sql).toBe(cut);
      const sample = shown.fields.find((f) => f.label === "Exemplo com valores");
      expect((sample?.value as HTMLElement).textContent).toContain("também está cortado");
      (shown.actions as HTMLButtonElement).click();
      expect(writes).toEqual([cut]);
      await vi.waitFor(() => expect(document.body.textContent).toContain("Copiado, mas esta consulta está cortada"));
    });

    it("com o texto inteiro, a Inspeção e o Copiar usam ele, sem selo, com aviso de valores reais", async () => {
      const { view, shown, writes } = await open({ full_sql: full, full_sql_source: "running" });
      expect(view.root.querySelector(".queries-table [data-query-cut]")).toBeNull();
      expect(shown.query?.sql).toBe(full);
      expect(shown.query?.label).toContain("sessão que executa esta consulta agora");
      expect((shown.query?.note as HTMLElement).textContent).toContain("valores reais");
      const normalized = shown.fields.find((f) => f.label === "Texto normalizado (cortado pelo servidor)");
      expect((normalized?.value as HTMLElement).textContent).toContain("`$Table` . `Valor` AS");
      (shown.actions as HTMLButtonElement).click();
      expect(writes).toEqual([full]);
    });

    it("o exemplo inteiro vira o SQL completo e não se repete como exemplo", async () => {
      const { shown } = await open({ sample_sql: full, full_sql: full, full_sql_source: "sample" });
      expect(shown.query?.label).toBe("SQL completo (do exemplo com valores)");
      expect(shown.fields.some((f) => f.label === "Exemplo com valores")).toBe(false);
    });

    it("o texto guardado de uma leitura anterior aparece com a data e o aviso de que foi guardado", async () => {
      const { view, shown, writes } = await open({ full_sql: full, full_sql_source: "saved", full_sql_seen_at: "2026-12-21T17:00:00+00:00" });
      expect(view.root.querySelector(".queries-table [data-query-cut]")).toBeNull();
      expect(shown.query?.label).toContain("guardado pelo app em");
      expect(shown.query?.label).toContain("21/12/2026");
      expect((shown.query?.note as HTMLElement).textContent).toContain("guardou no seu computador");
      (shown.actions as HTMLButtonElement).click();
      expect(writes).toEqual([full]);
    });

    it("textos em EN", async () => {
      setLanguage("en");
      const { shown } = await open({});
      const note = (shown.query?.note as HTMLElement).textContent ?? "";
      expect(note).toContain("does not mark the cut");
      expect(note).toContain("restart MySQL");
    });
  });
});
