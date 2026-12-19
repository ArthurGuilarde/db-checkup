import { afterEach, describe, expect, it, vi } from "vitest";
import type { ListenEventRow, ListenerStatus, ListenSet, ListenSetsResult } from "../bridge/commands";
import { setLanguage } from "../i18n";
import { diagnosticsResult } from "../test/fixtures";
import { expectOnlyLanguageTexts, fakeClient, type Handler } from "../test/helpers";
import { barParts, createListenView, sourceWarnings, timelineMax } from "./listen";

const record = diagnosticsResult().connection;
const orders: ListenSet = { id: 5, connection_id: 1, name: "Pedidos", tables: ["shop.orders"], created_at: "2026-12-17T10:00:00+00:00" };
const names = { connection: record, read_at: "x", names: { engine: "postgresql", database: "d", truncated: false, schemas: [{ name: "shop", tables: ["orders", "items"] }] } };

function status(change: Partial<ListenerStatus> = {}): ListenerStatus {
  return { set_id: 5, running: true, started_at: "2026-12-17T10:00:00+00:00", last_read_at: "2026-12-17T10:01:00+00:00", reads: 2, events: 3, io_rows: 4, notes: [], last_error: null, ...change };
}
function sets(change: Partial<ListenSetsResult> = {}): ListenSetsResult {
  return { sets: [orders], statuses: [], interval_seconds: 30, retention_days: 7, ...change };
}
const event = (change: Partial<ListenEventRow> = {}): ListenEventRow => ({
  sampled_at: "2026-12-17T10:00:30+00:00", kind: "lock", table: "shop.orders", pid: 11, user: "app", host: "10.0.0.5", application: "billing", state: "active", detail: "RowExclusiveLock", sql: "UPDATE shop.orders SET a = 1", ...change,
});
const sources = { locks: true, statements: true, io: true };

function setup(handlers: Record<string, Handler>) {
  const { client, calls } = fakeClient({
    "listen.sets": () => ({ ok: true, result: sets() }),
    "listen.sources": () => ({ ok: true, result: sources }),
    "schema.names": () => ({ ok: true, result: names }),
    ...handlers,
  });
  const view = createListenView(client, { connectionId: () => 1, connection: () => record, askPassword: vi.fn() });
  document.body.append(view.root);
  return { view, calls };
}

afterEach(() => {
  setLanguage("pt");
  document.body.replaceChildren();
});

describe("tela Escuta", () => {
  it("Lista os conjuntos e cria um escolhendo as tabelas na árvore", async () => {
    const save = vi.fn<Handler>(() => ({ ok: true, result: sets({ sets: [orders] }) }));
    const { view, calls } = setup({ "listen.sets": () => ({ ok: true, result: sets({ sets: [] }) }), "listen.save_set": save });
    await view.refresh();
    expect(document.querySelector(".listen-sets")?.textContent).toContain("Nenhum conjunto");
    (document.querySelector('[data-action="new-listen-set"]') as HTMLButtonElement).click();
    await vi.waitFor(() => expect(document.querySelector('[data-node="s:shop"]')).not.toBeNull());
    expect(calls.some(([c]) => c === "schema.names")).toBe(true);
    // sem nome nem tabela, não salva
    (document.querySelector('[data-action="save-listen-set"]') as HTMLButtonElement).click();
    expect(save).not.toHaveBeenCalled();
    (document.querySelector(".listen-name") as HTMLInputElement).value = "Pedidos";
    (document.querySelector('[data-node="s:shop"]') as HTMLElement).click();
    const orderBox = document.querySelector<HTMLInputElement>('input[data-key="shop.orders"]');
    expect(orderBox).not.toBeNull();
    if (!orderBox) return;
    orderBox.checked = true;
    orderBox.dispatchEvent(new Event("change", { bubbles: true }));
    (document.querySelector('[data-action="save-listen-set"]') as HTMLButtonElement).click();
    await vi.waitFor(() => expect(save).toHaveBeenCalled());
    expect(save.mock.calls[0]?.[0]).toEqual({ id: 1, name: "Pedidos", tables: ["shop.orders"] });
    await vi.waitFor(() => expect(document.querySelector(".listen-set")?.textContent ?? "").toContain("Pedidos"));
  });

  it("Liga e para a escuta de um conjunto, mostrando a última leitura", async () => {
    const start = vi.fn<Handler>(() => ({ ok: true, result: sets({ statuses: [status()] }) }));
    const stop = vi.fn<Handler>(() => ({ ok: true, result: sets({ statuses: [] }) }));
    const { view } = setup({ "listen.start": start, "listen.stop": stop });
    await view.refresh();
    (document.querySelector('[data-action="start-listen"]') as HTMLButtonElement).click();
    await vi.waitFor(() => expect(document.querySelector('.listen-set[data-running="true"]')).not.toBeNull());
    expect(start.mock.calls[0]?.[0]).toEqual({ id: 1, set_id: 5 });
    expect(document.querySelector(".listen-set")?.textContent).toContain("2 leituras");
    (document.querySelector('[data-action="stop-listen"]') as HTMLButtonElement).click();
    await vi.waitFor(() => expect(document.querySelector('.listen-set[data-running="false"]')).not.toBeNull());
    expect(stop).toHaveBeenCalledTimes(1);
  });

  it("Mostra o intervalo e a guarda do histórico de clientes", async () => {
    const { view } = setup({});
    await view.refresh();
    expect(document.querySelector(".listen-interval")?.textContent).toBe("Lê a cada 30 s e guarda por 7 dias.");
  });

  it("Avisa o que o servidor não permite ver", async () => {
    const { view } = setup({
      "listen.sources": () => ({ ok: true, result: { locks: false, statements: false, io: true } }),
      "listen.sets": () => ({ ok: true, result: sets({ statuses: [status({ notes: ["query_hidden"] })] }) }),
    });
    await view.refresh();
    const text = document.querySelector(".listen-warnings")?.textContent ?? "";
    expect(text).toContain("locks");
    expect(text).toContain("pg_stat_statements");
    expect(document.querySelector(".listen-notes")?.textContent).toContain("escondidas");
    expect(sourceWarnings({ locks: true, statements: true, io: true })).toEqual([]);
    expect(sourceWarnings(null)).toEqual([]);
  });

  it("Abre o que foi gravado do conjunto, filtrando por tabela e tipo", async () => {
    const eventsCall = vi.fn<Handler>(() => ({ ok: true, result: { set: orders, since: "a", until: "b", truncated: false, events: [event(), event({ kind: "wait", pid: 12 })] } }));
    const { view } = setup({ "listen.events": eventsCall });
    await view.refresh();
    (document.querySelector('[data-action="show-listen-events"]') as HTMLButtonElement).click();
    await vi.waitFor(() => expect(view.events()?.events.length).toBe(2));
    expect(eventsCall.mock.calls[0]?.[0]).toEqual({ id: 1, set_id: 5, hours: 1, table: null, kind: null });
    expect(document.querySelectorAll(".listen-events tbody tr").length).toBe(2);
    const kind = document.querySelector<HTMLSelectElement>(".listen-kind");
    if (!kind) return;
    kind.value = "wait";
    kind.dispatchEvent(new Event("change"));
    await vi.waitFor(() => expect(eventsCall).toHaveBeenCalledTimes(2));
    expect(eventsCall.mock.calls[1]?.[0]).toMatchObject({ kind: "wait" });
  });

  it("Mostra leituras e escritas por tabela do período", async () => {
    const io = vi.fn<Handler>(() => ({
      ok: true,
      result: { set: orders, since: "a", until: "b", rows: [], totals: [{ table: "shop.orders", reads: 1500, writes: 20, disk_reads: 3 }] },
    }));
    const { view } = setup({ "listen.events": () => ({ ok: true, result: { set: orders, since: "a", until: "b", truncated: false, events: [] } }), "listen.io": io });
    await view.refresh();
    (document.querySelector('[data-action="show-listen-events"]') as HTMLButtonElement).click();
    await vi.waitFor(() => expect(view.io()?.totals.length).toBe(1));
    expect(io.mock.calls[0]?.[0]).toEqual({ id: 1, set_id: 5, hours: 1, table: null });
    const text = document.querySelector(".listen-io")?.textContent ?? "";
    expect(text).toContain("shop.orders");
    expect(text).toContain("Linhas escritas");
  });

  it("Lista as consultas pesadas que tocam o conjunto, ou avisa que o servidor não as registra", async () => {
    const query = { rank: 1, key: "k", schema: "shop", user: null, sql: "SELECT * FROM shop.orders", sample_sql: null, calls: 10, total_ms: 1200, mean_ms: 120, max_ms: 300, rows: 5, rows_read: 99, no_index_calls: null, tables: [], truncated: false, first_seen: null, last_seen: null };
    const base = { engine: "postgresql" as const, available: true, reason: null, howto: null, intervention: null, since: null, until: "x", sort: "total_time" as const, limit: 20, table: null, include_system: false, accumulated: true, rows_read_kind: "blocks", candidates: 1, matched: 1, hidden: 0, queries: [query] };
    let result: unknown = base;
    const queries = vi.fn<Handler>(() => ({ ok: true, result }));
    const { view } = setup({
      "listen.events": () => ({ ok: true, result: { set: orders, since: "a", until: "b", truncated: false, events: [] } }),
      "listen.io": () => ({ ok: true, result: { set: orders, since: "a", until: "b", rows: [], totals: [] } }),
      "listen.queries": queries,
    });
    await view.refresh();
    (document.querySelector('[data-action="show-listen-events"]') as HTMLButtonElement).click();
    await vi.waitFor(() => expect(document.querySelector('[data-action="load-listen-heavy"]')).not.toBeNull());
    (document.querySelector('[data-action="load-listen-heavy"]') as HTMLButtonElement).click();
    await vi.waitFor(() => expect(view.heavy()?.queries.length).toBe(1));
    expect(queries.mock.calls[0]?.[0]).toEqual({ id: 1, set_id: 5, sort: "total_time" });
    expect(document.querySelector(".listen-heavy")?.textContent).toContain("SELECT * FROM shop.orders");
    result = { ...base, available: false, reason: "pgss_missing", queries: [] };
    (document.querySelector('[data-action="load-listen-heavy"]') as HTMLButtonElement).click();
    await vi.waitFor(() => expect(document.querySelector(".listen-heavy-note")?.textContent ?? "").toContain("não registra"));
  });

  it("Desenha a linha do tempo e abre os eventos da janela clicada", async () => {
    const zero = { access: 0, locks: 0, waits: 0, reads: 0, writes: 0 };
    const busy = { access: 2, locks: 1, waits: 1, reads: 500, writes: 3 };
    const timeline = {
      since: "2026-12-17T10:00:00+00:00",
      until: "2026-12-17T10:01:30+00:00",
      bucket_seconds: 30,
      tables: ["shop.orders"],
      totals: { "shop.orders": busy },
      points: [
        { start: "2026-12-17T10:00:00+00:00", end: "2026-12-17T10:00:30+00:00", total: zero, tables: {} },
        { start: "2026-12-17T10:00:30+00:00", end: "2026-12-17T10:01:00+00:00", total: busy, tables: { "shop.orders": busy } },
        { start: "2026-12-17T10:01:00+00:00", end: "2026-12-17T10:01:30+00:00", total: zero, tables: {} },
      ],
    };
    const eventsCall = vi.fn<Handler>(() => ({ ok: true, result: { set: orders, since: "a", until: "b", truncated: false, events: [event()] } }));
    const { view } = setup({
      "listen.events": eventsCall,
      "listen.timeline": () => ({ ok: true, result: timeline }),
      "listen.io": () => ({ ok: true, result: { set: orders, since: "a", until: "b", rows: [], totals: [] } }),
    });
    await view.refresh();
    (document.querySelector('[data-action="show-listen-events"]') as HTMLButtonElement).click();
    await vi.waitFor(() => expect(document.querySelectorAll(".listen-bar").length).toBe(3));
    const bars = document.querySelectorAll<HTMLButtonElement>(".listen-bar");
    expect(bars[1]?.title).toContain("2 acessos");
    expect(bars[1]?.querySelectorAll(".listen-seg").length).toBe(3);
    expect(bars[0]?.querySelectorAll(".listen-seg").length).toBe(0);
    bars[1]?.click();
    await vi.waitFor(() => expect(eventsCall).toHaveBeenCalledTimes(2));
    expect(eventsCall.mock.calls[1]?.[0]).toMatchObject({ since: "2026-12-17T10:00:30+00:00", until: "2026-12-17T10:01:00+00:00" });
    await vi.waitFor(() => expect(document.querySelector(".listen-selected")).not.toBeNull());
    (document.querySelector('[data-action="clear-listen-window"]') as HTMLButtonElement).click();
    await vi.waitFor(() => expect(eventsCall).toHaveBeenCalledTimes(3));
    expect(eventsCall.mock.calls[2]?.[0]).not.toHaveProperty("since");
  });

  it("A altura das colunas segue a métrica escolhida", () => {
    const point = (total: { access: number; locks: number; waits: number; reads: number; writes: number }) => ({ start: "a", end: "b", total, tables: {} });
    const a = point({ access: 1, locks: 1, waits: 2, reads: 10, writes: 0 });
    const b = point({ access: 0, locks: 0, waits: 0, reads: 40, writes: 5 });
    expect(timelineMax([a, b], "events")).toBe(4);
    expect(barParts(a, "events", 4).height).toBe(1);
    expect(barParts(a, "events", 4).parts.map((p) => p.key)).toEqual(["access", "locks", "waits"]);
    expect(barParts(b, "events", 4)).toEqual({ height: 0, parts: [] });
    expect(barParts(b, "reads", 40).parts).toEqual([{ key: "reads", share: 1 }]);
    expect(barParts(a, "writes", 5).height).toBe(0);
  });

  it("Exporta o relatório do período em .md e em PDF (impressão)", async () => {
    const report = { filename: "dbcheckup-escuta-pg-1.md", markdown: "# Escuta", html: "<html></html>", title: "Escuta", partial: false, cancelled: false };
    const reportCall = vi.fn<Handler>(() => ({ ok: true, result: report }));
    const save = vi.fn<Handler>(() => ({ ok: true, result: { path: "/tmp/x.md" } }));
    const printHtml = vi.fn();
    const { client } = fakeClient({
      "listen.sets": () => ({ ok: true, result: sets() }),
      "listen.sources": () => ({ ok: true, result: sources }),
      "listen.events": () => ({ ok: true, result: { set: orders, since: "a", until: "b", truncated: false, events: [] } }),
      "listen.timeline": () => ({ ok: true, result: { since: "a", until: "b", bucket_seconds: 30, tables: [], totals: {}, points: [] } }),
      "listen.io": () => ({ ok: true, result: { set: orders, since: "a", until: "b", rows: [], totals: [] } }),
      "listen.report": reportCall,
      "report.save": save,
    });
    const view = createListenView(client, { connectionId: () => 1, connection: () => record, askPassword: vi.fn(), printHtml });
    document.body.append(view.root);
    await view.refresh();
    (document.querySelector('[data-action="show-listen-events"]') as HTMLButtonElement).click();
    await vi.waitFor(() => expect(document.querySelector('[data-action="listen-export-md"]')).not.toBeNull());
    await view.exportMarkdown();
    expect(reportCall.mock.calls[0]?.[0]).toEqual({ id: 1, set_id: 5, hours: 1 });
    expect(save.mock.calls[0]?.[0]).toEqual({ filename: "dbcheckup-escuta-pg-1.md", content: "# Escuta" });
    await view.exportPdf();
    expect(printHtml).toHaveBeenCalledWith("<html></html>");
  });

  it("apaga o conjunto só depois de confirmar", async () => {
    const remove = vi.fn<Handler>(() => ({ ok: true, result: sets({ sets: [] }) }));
    const { view } = setup({ "listen.delete_set": remove });
    await view.refresh();
    (document.querySelector('[data-action="delete-listen-set"]') as HTMLButtonElement).click();
    await vi.waitFor(() => expect(document.querySelector('[data-action="confirm"]')).not.toBeNull());
    (document.querySelector('[data-action="confirm"]') as HTMLButtonElement).click();
    await vi.waitFor(() => expect(remove).toHaveBeenCalled());
    expect(remove.mock.calls[0]?.[0]).toEqual({ id: 1, set_id: 5 });
  });

  it("os textos seguem o idioma escolhido", async () => {
    const { view } = setup({});
    await view.refresh();
    setLanguage("en");
    expect(document.querySelector(".listen-interval")?.textContent).toContain("Reads every 30 s");
    expectOnlyLanguageTexts(view.root);
  });
});
