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
    expect(captions).toEqual(["Ordenar por", "Quantas consultas mostrar", "Modo", "De (snapshot inicial)", "Até (snapshot final)"]);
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

