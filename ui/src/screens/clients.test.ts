import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import type { ClientHistory, HistoryBucket, HistoryClients } from "../bridge/commands";
import { setLanguage } from "../i18n";
import { clientSession, clientsResult, diagnosticsResult } from "../test/fixtures";
import { expectOnlyLanguageTexts, fakeClient, type Handler } from "../test/helpers";
import { createClientsView, type ClientsDeps, duration, filterSessions, findingsByPid, humanSpan, locksText, queryCutText } from "./clients";
import { inspectInLayout, type InspectionItem } from "../components/inspection";
import { createLayout } from "../components/layout";
import { querySummary } from "../components/tech";

const record = diagnosticsResult().connection;

function setup(handlers: Record<string, Handler>, extra: Partial<ClientsDeps> = {}, askPassword = vi.fn()) {
  const { client, calls } = fakeClient(handlers);
  const view = createClientsView(client, {
    connectionId: () => 1,
    connection: () => record,
    askPassword,
    now: () => new Date("2026-12-15T10:30:00Z"),
    ...extra,
  });
  document.body.append(view.root);
  return { view, calls, askPassword };
}

const ok = (change = {}) => () => ({ ok: true, result: clientsResult(change) });

function pids(root: HTMLElement): string[] {
  return [...root.querySelectorAll<HTMLElement>("tbody tr")].map((tr) => tr.dataset.pid ?? "");
}

function choose(root: HTMLElement, name: string, value: string): void {
  if (name === "clients-state") {
    // O estado virou botões que ligam e desligam; "all" e "not_idle" são os atalhos
    const preset = root.querySelector<HTMLButtonElement>(`[data-state-preset="${value}"]`);
    if (preset) {
      preset.click();
      return;
    }
    root.querySelector<HTMLButtonElement>('[data-state-preset="all"]')?.click();
    const chip = root.querySelector<HTMLButtonElement>(`[data-filter="clients-state"] [data-state="${value}"]`);
    if (!chip) throw new Error(value);
    chip.click();
    return;
  }
  const select = root.querySelector<HTMLSelectElement>(`select[name="${name}"]`);
  if (!select) throw new Error(name);
  select.value = value;
  select.dispatchEvent(new Event("change"));
}

afterEach(() => {
  setLanguage("pt");
  document.body.replaceChildren();
  vi.useRealTimers();
  // O filtro de estado é lembrado por conexão: um teste não herda a escolha do outro
  window.localStorage.clear();
});

describe("regras de exibição", () => {
  it("duração é a da consulta quando ativa e o tempo no estado nos outros casos", () => {
    expect(duration(clientSession({ state: "active", query_seconds: 12, state_seconds: 12 }))).toBe(12);
    expect(duration(clientSession({ state: "idle", query_seconds: null, state_seconds: 40 }))).toBe(40);
  });

  it("filtra por estado, usuário, duração mínima e busca", () => {
    const sessions = clientsResult().clients.sessions;
    const base = { states: [], user: "", minSeconds: 0, search: "" };
    expect(filterSessions(sessions, { ...base, states: ["idle_in_transaction"] }).map((s) => s.pid)).toEqual([7]);
    // Mais de um estado de uma vez
    expect(filterSessions(sessions, { ...base, states: ["idle_in_transaction", "idle"] }).map((s) => s.pid)).toEqual([9, 7].sort((a, b) => sessions.findIndex((x) => x.pid === a) - sessions.findIndex((x) => x.pid === b)));
    expect(filterSessions(sessions, { ...base, user: "app" }).map((s) => s.pid)).toEqual([4242, 9]);
    expect(filterSessions(sessions, { ...base, minSeconds: 60 }).map((s) => s.pid)).toEqual([7]);
    expect(filterSessions(sessions, { ...base, search: "METABASE" }).map((s) => s.pid)).toEqual([7]);
  });

  it("liga achados à sessão pelo pid", () => {
    expect([...findingsByPid(clientsResult().findings).keys()]).toEqual(["7"]);
  });
});

describe("tela de clientes conectados", () => {
  it("Por padrão esconde Usuário e Transação; o seletor de colunas traz de volta", async () => {
    const { view } = setup({ "clients.list": ok() });
    await view.refresh();
    const heads = (): string[] => [...view.root.querySelectorAll<HTMLElement>("thead th")].map((th) => th.dataset.col ?? "");
    expect(heads()).not.toContain("user");
    expect(heads()).not.toContain("transaction");
    expect(heads()).toContain("quality");
    expect(heads()).toContain("query");
  });

  it("lista as sessões com usuário, programa, origem, estado, consulta e duração, mais os achados", async () => {
    window.localStorage.setItem("dbcheckup.ui.grid.clients", JSON.stringify({ hidden: [] }));
    const { view, calls } = setup({ "clients.list": ok() });
    await view.refresh();
    expect(calls).toEqual([["clients.list", { id: 1 }]]);
    const root = view.root;
    expect(root.querySelector(".client-summary")?.textContent).toBe(
      "Sessões: 3 · ativas: 1 · paradas: 1 · paradas com transação aberta: 1",
    );
    // padrão: maior duração primeiro
    expect(pids(root)).toEqual(["7", "9", "4242"]);
    const row = root.querySelector<HTMLElement>('tr[data-pid="7"]');
    expect(row?.textContent).toContain("report");
    expect(row?.textContent).toContain("metabase");
    expect(row?.textContent).toContain("10.0.0.5");
    expect(row?.textContent).toContain("parada com transação aberta");
    expect(row?.querySelector(".client-state-raw .tech")?.textContent).toBe("idle in transaction");
    expect(row?.textContent).toContain("95 s");
    // A consulta inteira fica na dica da célula, não mais no title
    row?.querySelector<HTMLElement>("td[data-hint]")?.dispatchEvent(new FocusEvent("focus"));
    expect(document.querySelector(".hint")?.textContent).toContain("UPDATE products");
    expect(row?.querySelector(".ti-quality-item")?.getAttribute("data-rule")).toBe("postgresql.clients.idle_in_transaction");
    expect(root.querySelector('tr[data-pid="4242"] .ti-ok')).not.toBeNull();
    expect(root.querySelectorAll(".ti-findings .finding")).toHaveLength(1);
    expect(root.querySelector('[data-note="visibility"]')?.textContent).toContain("pg_read_all_stats");
  });

  it("MySQL: transação em rollback é um estado próprio, com as linhas a desfazer", async () => {
    const base = clientsResult();
    const rolling = clientSession({
      pid: 7369962,
      state: "rolling_back",
      state_raw: "Sleep",
      state_seconds: 240,
      trx_rows_modified: 201034,
      trx_rows_locked: 296000,
    });
    const result = clientsResult({ clients: { ...base.clients, engine: "mysql", sessions: [rolling] } });
    const { view } = setup({ "clients.list": () => ({ ok: true, result }) });
    await view.refresh();
    const row = view.root.querySelector<HTMLElement>('tr[data-pid="7369962"]');
    expect(row?.textContent).toContain("desfazendo transação (rollback)");
    expect(row?.textContent).not.toContain("parada com transação aberta");
    const rows = row?.querySelector<HTMLElement>(".client-state-rollback");
    expect(rows?.textContent).toContain("201.034");
    expect(rows?.textContent).toContain("296.000");
    expect(rows?.getAttribute("title")).toContain("não há COMMIT".replace("não há", "Não há"));
    // aparece como opção do filtro de estados
    const chips = [...view.root.querySelectorAll<HTMLElement>('[data-filter="clients-state"] [data-state]')];
    expect(chips.map((o) => o.dataset.state)).toContain("rolling_back");
  });

  it("ordena por coluna e filtra pelos seletores", async () => {
    const { view } = setup({ "clients.list": ok() });
    await view.refresh();
    const root = view.root;
    root.querySelector<HTMLButtonElement>('[data-sort="pid"]')?.click();
    expect(pids(root)).toEqual(["4242", "9", "7"]);
    root.querySelector<HTMLButtonElement>('[data-sort="pid"]')?.click();
    expect(pids(root)).toEqual(["7", "9", "4242"]);
    choose(root, "clients-state", "active");
    expect(pids(root)).toEqual(["4242"]);
    choose(root, "clients-state", "all");
    choose(root, "clients-user", "app");
    expect(pids(root)).toEqual(["9", "4242"]);
    choose(root, "clients-duration", "60");
    expect(root.querySelector(".ti-empty")?.textContent).toBe("Nenhuma sessão com essa busca e esses filtros.");
  });

  it("sem outras sessões, diz isso", async () => {
    const { view } = setup({
      "clients.list": ok({ clients: { engine: "mysql", truncated: false, sessions: [] }, findings: [] }),
    });
    await view.refresh();
    expect(view.root.querySelector(".client-none")?.textContent).toBe("Nenhuma outra sessão conectada agora.");
    expect(view.root.querySelector('[data-note="visibility"]')?.textContent).toContain("PROCESS");
  });

  it("senha pedida uma vez fica em memória para as próximas leituras", async () => {
    const askPassword = vi.fn().mockResolvedValue("digitada");
    const { view, calls } = setup(
      {
        "clients.list": (p) =>
          (p as { password?: string }).password
            ? { ok: true, result: clientsResult() }
            : { ok: false, error: { code: "password_required", message: "x" } },
      },
      { askPassword },
    );
    await view.refresh();
    await view.refresh();
    expect(askPassword).toHaveBeenCalledTimes(1);
    expect(calls.at(-1)).toEqual(["clients.list", { id: 1, password: "digitada" }]);
  });

  describe("atualização periódica", () => {
    beforeEach(() => {
      vi.useFakeTimers();
    });

    it("atualiza sozinha a cada 5 s; pausa e retoma pelo botão", async () => {
      const { view, calls } = setup({ "clients.list": ok() });
      view.start();
      expect(view.running()).toBe(true);
      await vi.advanceTimersByTimeAsync(10_000);
      expect(calls).toHaveLength(2);
      view.root.querySelector<HTMLButtonElement>('[data-action="pause-clients"]')?.click();
      expect(view.running()).toBe(false);
      expect(view.root.querySelector(".ti-read-at")?.textContent).toContain("Atualização pausada.");
      await vi.advanceTimersByTimeAsync(30_000);
      expect(calls).toHaveLength(2);
      view.root.querySelector<HTMLButtonElement>('[data-action="pause-clients"]')?.click();
      await vi.advanceTimersByTimeAsync(5_000);
      expect(calls).toHaveLength(3);
      choose(view.root, "clients-interval", "30");
      await vi.advanceTimersByTimeAsync(25_000);
      expect(calls).toHaveLength(3);
      await vi.advanceTimersByTimeAsync(5_000);
      expect(calls).toHaveLength(4);
    });

    it("stop() para; start() retoma; com a tela fora da janela segue lendo até pausar", async () => {
      const { view, calls } = setup({ "clients.list": ok() });
      view.start();
      view.stop();
      await vi.advanceTimersByTimeAsync(20_000);
      expect(calls).toHaveLength(0);
      view.start();
      view.root.remove();
      await vi.advanceTimersByTimeAsync(10_000);
      expect(view.running()).toBe(true);
      expect(calls).toHaveLength(2);
      view.setPaused(true);
      await vi.advanceTimersByTimeAsync(20_000);
      expect(calls).toHaveLength(2);
    });

    it("erro pausa a atualização e aparece explicado", async () => {
      const { view, calls } = setup({
        "clients.list": () => ({ ok: false, error: { code: "permission_denied", message: "x", details: { detail: "42501" } } }),
      });
      view.start();
      await vi.advanceTimersByTimeAsync(5_000);
      expect(view.running()).toBe(false);
      await vi.advanceTimersByTimeAsync(20_000);
      expect(calls).toHaveLength(1);
      expect(view.root.querySelector(".conn-status")?.hasAttribute("hidden")).toBe(false);
    });
  });

  it("troca de idioma sem ler de novo e só mostra textos do idioma", async () => {
    const { view, calls } = setup({ "clients.list": ok() });
    await view.refresh();
    setLanguage("en");
    expect(view.root.querySelector(".client-summary")?.textContent).toBe(
      "Sessions: 3 · active: 1 · idle: 1 · idle with an open transaction: 1",
    );
    expect(view.root.querySelector('tr[data-pid="7"]')?.textContent).toContain("idle with an open transaction");
    expect(calls).toHaveLength(1);
    expectOnlyLanguageTexts(view.root);
  });
});

describe("histórico por amostragem", () => {
  const historyResult = (buckets: Partial<HistoryBucket>[] = []): ClientHistory => ({
    connection_id: 1,
    user: "report",
    application: "metabase",
    client_host: "10.0.0.5",
    since: "2026-12-15T09:30:00+00:00",
    until: "2026-12-15T10:30:00+00:00",
    bucket_seconds: 15,
    truncated: false,
    buckets: buckets.map((b, i) => ({
      start: `2026-12-15T10:0${i}:00+00:00`,
      end: `2026-12-15T10:0${i}:15+00:00`,
      samples: 1,
      sessions: 1,
      active: 0,
      idle: 0,
      idle_in_transaction: 1,
      other: 0,
      rolling_back: 0,
      rollback_seconds: null,
      max_rows_modified: null,
      max_rows_locked: null,
      max_tables_locked: null,
      locked_pid: null,
      state: "idle_in_transaction",
      max_seconds: 95,
      max_xact_seconds: 120,
      query: "UPDATE products SET stock = stock WHERE id = 1",
      pids: [7],
      worst_pid: 7,
      query_pid: 7,
      query_state: "idle_in_transaction",
      hosts: ["10.0.0.5"],
      worst_host: "10.0.0.5",
      ...b,
    })),
  });

  it("mostra se o histórico está gravando, com intervalo e guarda", async () => {
    const { view } = setup({ "clients.list": ok() });
    await view.refresh();
    const line = view.root.querySelector<HTMLElement>("[data-sampling]");
    expect(line?.dataset.sampling).toBe("on");
    expect(line?.textContent).toBe("Histórico: gravando a cada 30 s, guardado por 7 dias (60 leituras nesta sessão).");
  });

  it("singular com 1 leitura e 1 dia", async () => {
    const sampling = { ...clientsResult().sampling, samples: 1, retention_days: 1 };
    const { view } = setup({ "clients.list": ok({ sampling }) });
    await view.refresh();
    expect(view.root.querySelector("[data-sampling]")?.textContent).toBe(
      "Histórico: gravando a cada 30 s, guardado por 1 dia (1 leitura nesta sessão).",
    );
  });

  it("desligado, explica que só grava com a conexão ligada; erro aparece com o código", async () => {
    const sampling = { ...clientsResult().sampling, running: false, last_error: "host_unreachable" };
    const { view } = setup({ "clients.list": ok({ sampling }) });
    await view.refresh();
    const line = view.root.querySelector<HTMLElement>("[data-sampling]");
    expect(line?.dataset.sampling).toBe("off");
    expect(line?.textContent).toContain("só grava com a conexão ligada");
    expect(line?.querySelector(".tech")?.textContent).toBe("host_unreachable");
  });

  it("Configurar histórico abre a configuração da conexão ativa", async () => {
    const openSettings = vi.fn();
    const { view } = setup({ "clients.list": ok() }, { openSettings });
    await view.refresh();
    expect(view.root.querySelector(".client-sampling-form")).toBeNull();
    view.root.querySelector<HTMLButtonElement>('[data-action="configure-sampling"]')?.click();
    expect(openSettings).toHaveBeenCalledOnce();
    expect(openSettings).toHaveBeenCalledWith(1);
  });

  it("abre a linha do tempo do cliente da linha, troca o período e fecha", async () => {
    const { view, calls } = setup({
      "clients.list": ok(),
      "clients.history": () => ({ ok: true, result: historyResult([{ state: "active", active: 1, idle_in_transaction: 0 }, {}]) }),
    });
    await view.refresh();
    view.root.querySelector<HTMLButtonElement>('tr[data-pid="7"] [data-action="client-history"]')?.click();
    await vi.waitFor(() => expect(view.root.querySelector(".client-timeline")).not.toBeNull());
    expect(calls.at(-1)).toEqual([
      "clients.history",
      { id: 1, user: "report", application: "metabase", client: "10.0.0.5", hours: 1 },
    ]);
    const panel = view.root.querySelector<HTMLElement>(".client-history");
    expect(panel?.querySelector(".client-history-title .tech")?.textContent).toBe("report · metabase · 10.0.0.5");
    const ticks = [...(panel?.querySelectorAll<HTMLElement>(".client-tick") ?? [])];
    expect(ticks.map((t) => t.dataset.state)).toEqual(["active", "idle_in_transaction"]);
    expect(ticks[0]?.style.left).toBe(`${(30 * 60 * 100) / 3600}%`);
    // tabela: mais recente primeiro
    const rows = [...(panel?.querySelectorAll<HTMLElement>(".client-history-table tbody tr") ?? [])];
    expect(rows.map((r) => r.dataset.start)).toEqual(["2026-12-15T10:01:00+00:00", "2026-12-15T10:00:00+00:00"]);
    expect(rows[0]?.textContent).toContain("parada com transação aberta");
    choose(view.root, "history-window", "168");
    await vi.waitFor(() => expect(calls.at(-1)?.[1]).toMatchObject({ hours: 168 }));
    view.root.querySelector<HTMLButtonElement>('[data-action="close-history"]')?.click();
    expect(panel?.hidden).toBe(true);
  });

  it("rollback tem cor, legenda e duração próprias na linha do tempo", async () => {
    const { view } = setup({
      "clients.list": ok(),
      "clients.history": () => ({
        ok: true,
        result: historyResult([
          { state: "rolling_back", rolling_back: 1, rollback_seconds: 1800, worst_pid: 7, query_state: "rolling_back" },
          { state: "idle", idle_in_transaction: 0, rollback_seconds: null, query: "" },
        ]),
      }),
    });
    await view.refresh();
    view.root.querySelector<HTMLButtonElement>('[data-action="client-history"]')?.click();
    await vi.waitFor(() => expect(view.root.querySelector(".client-timeline")).not.toBeNull());
    const panel = view.root.querySelector<HTMLElement>(".client-history");
    const ticks = [...(panel?.querySelectorAll<HTMLElement>(".client-tick") ?? [])];
    expect(ticks.map((t) => t.dataset.state)).toEqual(["rolling_back", "idle"]);
    expect(ticks[0]?.classList.contains("client-state-rolling_back")).toBe(true);
    expect(ticks[0]?.title).toContain("rollback de pelo menos 1.800 s");
    expect(panel?.querySelector(".client-legend .client-state-rolling_back")).not.toBeNull();
    const rows = [...(panel?.querySelectorAll<HTMLElement>(".client-history-table tbody tr") ?? [])];
    const rolled = rows.find((r) => r.dataset.start === "2026-12-15T10:00:00+00:00");
    expect(rolled?.textContent).toContain("desfazendo transação (rollback)");
    expect(rolled?.textContent).toContain("rollback de pelo menos 1.800 s");
    expect(rolled?.querySelector(".client-query-kind")?.textContent).toBe("Último comando");
  });

  it("consulta guardada no tamanho máximo do histórico ganha o selo de cortada", async () => {
    const { view } = setup({
      "clients.list": ok(),
      "clients.history": () => ({
        ok: true,
        result: historyResult([
          { state: "active", worst_pid: 7, query_state: "active", query: `SELECT ${"x".repeat(493)}` },
          { state: "idle", idle_in_transaction: 0, query: "" },
        ]),
      }),
    });
    await view.refresh();
    view.root.querySelector<HTMLButtonElement>('[data-action="client-history"]')?.click();
    await vi.waitFor(() => expect(view.root.querySelector(".client-history-table tbody tr")).not.toBeNull());
    const badge = view.root.querySelector<HTMLElement>(".client-history-table [data-query-cut]");
    expect(badge?.title).toContain("500 caracteres");
  });

  it("o histórico mostra as linhas e tabelas travadas depois que a transação acabou", async () => {
    const { view } = setup({
      "clients.list": ok(),
      "clients.history": () => ({
        ok: true,
        result: historyResult([
          { max_rows_modified: 12400, max_rows_locked: 15000, max_tables_locked: 3, locked_pid: 7 },
          { state: "idle", idle_in_transaction: 0 },
        ]),
      }),
    });
    await view.refresh();
    view.root.querySelector<HTMLButtonElement>('[data-action="client-history"]')?.click();
    await vi.waitFor(() => expect(view.root.querySelector(".client-history-table")).not.toBeNull());
    const head = [...view.root.querySelectorAll(".client-history-table thead th")].map((th) => th.textContent);
    expect(head).toContain("Travando");
    const rows = [...view.root.querySelectorAll<HTMLElement>(".client-history-table tbody tr")];
    const locks = (r: HTMLElement | undefined): string | undefined => r?.querySelector(".client-locks")?.textContent ?? undefined;
    expect(locks(rows.find((r) => r.dataset.start === "2026-12-15T10:00:00+00:00"))).toBe("12.400 linhas alteradas · 15.000 linhas travadas · 3 tabelas");
    expect(locks(rows.find((r) => r.dataset.start === "2026-12-15T10:01:00+00:00"))).toBe("—");
    expect(view.root.querySelector(".client-tick")?.getAttribute("title")).toContain("15.000 linhas travadas");
  });

  it("no PostgreSQL só aparecem as tabelas, rotuladas como aproximadas", () => {
    expect(locksText(null, null, 2)).toBe("2 tabelas (aprox.)");
    expect(locksText(null, null, null)).toBe("");
    expect(locksText(3, 4, 1)).toBe("3 linhas alteradas · 4 linhas travadas · 1 tabela");
  });

  it("o ponto agrupado diz de qual sessão vêm o pior estado e a consulta", async () => {
    const { view } = setup({
      "clients.list": ok(),
      "clients.history": () => ({
        ok: true,
        result: historyResult([{ sessions: 3, worst_pid: 7, query_pid: 9, query_state: "idle_in_transaction" }]),
      }),
    });
    await view.refresh();
    view.root.querySelector<HTMLButtonElement>('[data-action="client-history"]')?.click();
    await vi.waitFor(() => expect(view.root.querySelector(".client-history-table")).not.toBeNull());
    const row = view.root.querySelector(".client-history-table tbody tr");
    expect(row?.textContent).toContain("pior estado da sessão 7");
    expect(row?.textContent).toContain("consulta da sessão 9");
    expect(row?.textContent).toContain("Último comando");
    expect(row?.textContent).not.toContain("já terminou");
    expect(row?.querySelectorAll("td")[1]?.textContent).toBe("3");
  });

  it("Explica o agrupamento em linguagem simples e deixa escolher o período", async () => {
    const { view } = setup({
      "clients.list": ok(),
      "clients.history": () => ({ ok: true, result: { ...historyResult([{}]), bucket_seconds: 2520 } }),
    });
    await view.refresh();
    view.root.querySelector<HTMLButtonElement>('[data-action="client-history"]')?.click();
    await vi.waitFor(() => expect(view.root.querySelector(".client-history-grouped")).not.toBeNull());
    expect(view.root.querySelector(".client-history-grouped")?.textContent).toContain("Cada ponto resume 42 min de leituras");
    const periods = [...view.root.querySelectorAll<HTMLOptionElement>('select[name="history-window"] option')].map((o) => o.value);
    expect(periods).toEqual(["1", "6", "24", "168"]);
    expect(humanSpan(15)).toBe("15 s");
    expect(humanSpan(3600)).toBe("1 h");
    expect(humanSpan(5400)).toBe("1 h 30 min");
  });

  it("Estado e consulta da mesma sessão dizem qual é, uma vez só", async () => {
    const { view } = setup({
      "clients.list": ok(),
      "clients.history": () => ({
        ok: true,
        result: historyResult([{ sessions: 3, worst_pid: 7, query_pid: 7, query_state: "idle_in_transaction" }]),
      }),
    });
    await view.refresh();
    view.root.querySelector<HTMLButtonElement>('[data-action="client-history"]')?.click();
    await vi.waitFor(() => expect(view.root.querySelector(".client-history-table")).not.toBeNull());
    const text = view.root.querySelector(".client-history-table tbody tr")?.textContent ?? "";
    expect(text).toContain("estado e consulta da sessão 7");
    expect(text).not.toContain("consulta da sessão 7 ");
    expect(text).toContain("Último comando");
  });

  it("Sessão parada sem comando próprio diz isso em vez de mostrar traço", async () => {
    const { view } = setup({
      "clients.list": ok(),
      "clients.history": () => ({
        ok: true,
        result: historyResult([{ query: "", worst_pid: 8, query_pid: null, state: "idle", query_state: "" }]),
      }),
    });
    await view.refresh();
    view.root.querySelector<HTMLButtonElement>('[data-action="client-history"]')?.click();
    await vi.waitFor(() => expect(view.root.querySelector(".client-history-table")).not.toBeNull());
    expect(view.root.querySelector(".client-history-table tbody tr")?.textContent).toContain("sem consulta guardada");
  });

  it("Alterna para Por sessão, filtra por sessão e abre as sessões de um ponto", async () => {
    const sample = (pid: number, state: string, query = "") => ({
      sampled_at: "2026-12-15T10:00:00+00:00",
      pid,
      state,
      seconds: 5,
      xact_seconds: state === "idle_in_transaction" ? 90 : null,
      query,
    });
    const { view, calls } = setup({
      "clients.list": ok(),
      "clients.history": () => ({ ok: true, result: historyResult([{}]) }),
      "clients.history_sessions": (p) => ({
        ok: true,
        result: {
          connection_id: 1,
          since: "2026-12-15T09:30:00+00:00",
          until: "2026-12-15T10:30:00+00:00",
          truncated: false,
          rows: [sample(7, "idle_in_transaction", "UPDATE products SET stock = 1"), sample(8, "idle")].filter(
            (r) => (p as { pid?: number }).pid === undefined || r.pid === (p as { pid?: number }).pid,
          ),
        },
      }),
    });
    await view.refresh();
    view.root.querySelector<HTMLButtonElement>('[data-action="client-history"]')?.click();
    await vi.waitFor(() => expect(view.root.querySelector(".client-history-table")).not.toBeNull());
    view.root.querySelector<HTMLButtonElement>('[data-mode="session"]')?.click();
    await vi.waitFor(() => expect(view.root.querySelectorAll(".client-session-table tbody tr")).toHaveLength(2));
    const first = view.root.querySelector('.client-session-table tr[data-pid="7"]');
    expect(first?.textContent).toContain("Último comando");
    expect(view.root.querySelector('.client-session-table tr[data-pid="8"]')?.textContent).toContain("sem consulta guardada");
    // filtro por sessão
    choose(view.root, "history-session", "8");
    await vi.waitFor(() => expect(view.root.querySelectorAll(".client-session-table tbody tr")).toHaveLength(1));
    expect(calls.at(-1)).toEqual([
      "clients.history_sessions",
      { id: 1, user: "report", application: "metabase", client: "10.0.0.5", hours: 1, pid: 8 },
    ]);
    // voltar ao agrupado e clicar num ponto abre só as sessões dele
    view.root.querySelector<HTMLButtonElement>('[data-mode="client"]')?.click();
    view.root.querySelector<HTMLButtonElement>('[data-action="open-point"]')?.click();
    await vi.waitFor(() =>
      expect(calls.at(-1)?.[1]).toMatchObject({ start: "2026-12-15T10:00:00+00:00", end: "2026-12-15T10:00:15+00:00" }),
    );
    expect(view.root.querySelector('[data-action="clear-point"]')).not.toBeNull();
  });

  it("sem leituras no período, explica de onde vem o histórico", async () => {
    const { view } = setup({ "clients.list": ok(), "clients.history": () => ({ ok: true, result: historyResult() }) });
    await view.refresh();
    view.root.querySelector<HTMLButtonElement>('[data-action="client-history"]')?.click();
    await vi.waitFor(() => expect(view.root.querySelector(".client-history-empty")).not.toBeNull());
    expect(view.root.querySelector(".client-history-empty")?.textContent).toContain("conexão fica ligada");
  });

  const seenClients = (): HistoryClients => ({
    connection_id: 1,
    clients: [
      { user: "report", application: "metabase", client_host: "10.0.0.5", first_seen: "2026-12-15T09:00:00+00:00", last_seen: "2026-12-15T10:00:00+00:00", samples: 40 },
      { user: "report", application: "psql", client_host: "10.0.0.9", first_seen: "2026-12-15T08:00:00+00:00", last_seen: "2026-12-15T09:00:00+00:00", samples: 3 },
      { user: "etl", application: "", client_host: "", first_seen: "2026-12-14T08:00:00+00:00", last_seen: "2026-12-14T09:00:00+00:00", samples: 9 },
    ],
  });

  it("Histórico de um usuário lista quem está gravado e abre o usuário inteiro", async () => {
    const { view, calls } = setup({
      "clients.list": ok(),
      "clients.history_clients": () => ({ ok: true, result: seenClients() }),
      "clients.history": () => ({ ok: true, result: { ...historyResult([{}]), application: null, client_host: null } }),
    });
    await view.refresh();
    view.root.querySelector<HTMLButtonElement>('[data-action="open-user-history"]')?.click();
    await vi.waitFor(() => expect(view.root.querySelector('select[name="history-user"]')).not.toBeNull());
    expect(calls.at(-1)).toEqual(["clients.history_clients", { id: 1 }]);
    const users = [...view.root.querySelectorAll<HTMLOptionElement>('select[name="history-user"] option')].map((o) => o.value);
    expect(users).toEqual(["", "etl", "report"]);
    choose(view.root, "history-user", "report");
    await vi.waitFor(() => expect(view.root.querySelector(".client-timeline")).not.toBeNull());
    expect(calls.find((c) => c[0] === "clients.history")).toEqual(["clients.history", { id: 1, user: "report", hours: 1 }]);
    expect(view.root.querySelector(".client-history-title .tech")?.textContent).toBe("report · todos os programas e origens");
    const keys = [...view.root.querySelectorAll<HTMLOptionElement>('select[name="history-client"] option')].map((o) => o.textContent);
    expect(keys).toEqual(["todos os programas e origens", "metabase · 10.0.0.5", "psql · 10.0.0.9"]);
    choose(view.root, "history-client", "psql\u000010.0.0.9");
    await vi.waitFor(() =>
      expect(calls.at(-1)).toEqual(["clients.history", { id: 1, user: "report", application: "psql", client: "10.0.0.9", hours: 1 }]),
    );
  });

  it("histórico do usuário inteiro diz de onde veio cada sessão", async () => {
    const sample = (pid: number, host: string, application: string) => ({
      sampled_at: "2026-12-15T10:00:00+00:00",
      pid,
      application,
      client_host: host,
      state: "idle",
      seconds: 5,
      xact_seconds: null,
      query: "",
      rows_modified: null,
      rows_locked: null,
      tables_locked: null,
    });
    const hosts = ["10.0.0.5", "10.0.0.6", "10.0.0.7", "10.0.0.9"];
    const { view } = setup({
      "clients.list": ok(),
      "clients.history_clients": () => ({ ok: true, result: seenClients() }),
      "clients.history": () => ({ ok: true, result: { ...historyResult([{ hosts }, { hosts: ["10.0.0.5"] }]), application: null, client_host: null } }),
      "clients.history_sessions": () => ({
        ok: true,
        result: {
          connection_id: 1,
          since: "2026-12-15T09:30:00+00:00",
          until: "2026-12-15T10:30:00+00:00",
          truncated: false,
          rows: [sample(7, "10.0.0.5", "metabase"), sample(8, "10.0.0.9", "")],
        },
      }),
    });
    await view.refresh();
    await view.openUserHistory("report");
    await vi.waitFor(() => expect(view.root.querySelector(".client-history-table")).not.toBeNull());
    const summary = view.root.querySelector<HTMLElement>(".client-history-origins");
    expect(summary?.dataset.origins).toBe("4");
    expect(summary?.textContent).toBe("As sessões deste período vieram de 4 origens: 10.0.0.5, 10.0.0.6, 10.0.0.7, 10.0.0.9.");
    const heads = [...view.root.querySelectorAll(".client-history-table thead th")].map((th) => th.textContent);
    expect(heads[2]).toBe("Origem");
    const cells = [...view.root.querySelectorAll<HTMLElement>(".client-history-table tbody .client-origin")];
    expect(cells.map((c) => c.textContent)).toEqual(["10.0.0.5", "10.0.0.5, 10.0.0.6, 10.0.0.7 +1"]);
    expect(cells[1]?.title).toBe(hosts.join(", "));
    const tick = [...view.root.querySelectorAll<HTMLElement>(".client-tick")].find((b) => b.title.includes("+1"));
    expect(tick?.title).toContain("origens: 10.0.0.5, 10.0.0.6, 10.0.0.7 +1");
    view.root.querySelector<HTMLButtonElement>('[data-mode="session"]')?.click();
    await vi.waitFor(() => expect(view.root.querySelectorAll(".client-session-table tbody tr")).toHaveLength(2));
    expect([...view.root.querySelectorAll(".client-session-table thead th")].map((th) => th.textContent)[2]).toBe("Origem");
    const origins = [...view.root.querySelectorAll(".client-session-table tbody .client-origin")].map((c) => c.textContent);
    expect(origins).toEqual(["10.0.0.5metabase", "10.0.0.9sem programa"]);
  });

  it("uma origem só no período é dita com o nome dela", async () => {
    const { view } = setup({
      "clients.list": ok(),
      "clients.history_clients": () => ({ ok: true, result: seenClients() }),
      "clients.history": () => ({ ok: true, result: { ...historyResult([{}]), application: null, client_host: null } }),
    });
    await view.refresh();
    await view.openUserHistory("report");
    await vi.waitFor(() => expect(view.root.querySelector(".client-history-origins")).not.toBeNull());
    expect(view.root.querySelector(".client-history-origins")?.textContent).toBe("Todas as sessões deste período vieram de uma origem só: 10.0.0.5.");
  });

  it("histórico de uma linha de Sessões (origem fixa) fica sem coluna nem resumo de origem", async () => {
    const { view } = setup({ "clients.list": ok(), "clients.history": () => ({ ok: true, result: historyResult([{}]) }) });
    await view.refresh();
    view.root.querySelector<HTMLButtonElement>('[data-action="client-history"]')?.click();
    await vi.waitFor(() => expect(view.root.querySelector(".client-history-table")).not.toBeNull());
    expect(view.root.querySelector(".client-history-origins")).toBeNull();
    expect(view.root.querySelector(".client-origin")).toBeNull();
  });

  it("sem nada gravado, o seletor explica de onde vem o histórico", async () => {
    const { view } = setup({
      "clients.list": ok(),
      "clients.history_clients": () => ({ ok: true, result: { connection_id: 1, clients: [] } }),
    });
    await view.refresh();
    view.root.querySelector<HTMLButtonElement>('[data-action="open-user-history"]')?.click();
    await vi.waitFor(() => expect(view.root.querySelector(".client-history-empty")).not.toBeNull());
    expect(view.root.querySelector(".client-history-empty")?.textContent).toContain("enquanto estava aberto com a conexão ligada");
  });

  it("Aberto por Usuários ou Acessos, usuário sem gravação aparece como sem registros", async () => {
    const { view, calls } = setup({
      "clients.list": ok(),
      "clients.history_clients": () => ({ ok: true, result: seenClients() }),
      "clients.history": () => ({ ok: true, result: { ...historyResult(), user: "ghost", application: null, client_host: null } }),
    });
    await view.refresh();
    await view.openUserHistory("ghost");
    await vi.waitFor(() => expect(view.root.querySelector(".client-history-empty")?.textContent).toContain("Sem registros deste usuário"));
    expect(calls.find((c) => c[0] === "clients.history")?.[1]).toEqual({ id: 1, user: "ghost", hours: 1 });
    expect(view.root.querySelector<HTMLSelectElement>('select[name="history-user"]')?.value).toBe("ghost");
  });

  it("histórico troca de idioma e só mostra textos do idioma", async () => {
    const { view } = setup({ "clients.list": ok(), "clients.history": () => ({ ok: true, result: historyResult([{}]) }) });
    await view.refresh();
    view.root.querySelector<HTMLButtonElement>('tr[data-pid="7"] [data-action="client-history"]')?.click();
    await vi.waitFor(() => expect(view.root.querySelector(".client-timeline")).not.toBeNull());
    setLanguage("en");
    expect(view.root.querySelector(".client-history-title")?.textContent).toContain("History of");
    expectOnlyLanguageTexts(view.root);
  });
});

describe("ações por sessão", () => {
  it("toda sessão que não é do app tem Cancelar consulta e Encerrar sessão", async () => {
    const sessions = clientsResult().clients.sessions;
    const own = { ...sessions[0], pid: 1234, own: true };
    const { view } = setup({ "clients.list": ok({ clients: { engine: "postgresql", sessions: [...sessions, own], truncated: false } }) });
    await view.refresh();
    view.stop();
    for (const tr of view.root.querySelectorAll<HTMLElement>("tbody tr")) {
      const buttons = [...tr.querySelectorAll<HTMLButtonElement>("[data-action=cancel-query], [data-action=terminate-session]")];
      if (tr.dataset.pid === "1234") {
        expect(buttons).toEqual([]);
        expect(tr.querySelector("[data-own]")?.textContent).toBe("sessão do app");
      } else {
        expect(buttons.map((b) => b.dataset.pid)).toEqual([tr.dataset.pid, tr.dataset.pid]);
      }
    }
  });
});

describe("consulta resumida e rótulo de sessão parada", () => {
  it("querySummary pega a primeira linha, em uma linha só, e corta com reticências", () => {
    expect(querySummary("SELECT a,\n   b\nFROM t")).toBe("SELECT a,");
    expect(querySummary("\n\n  UPDATE   t SET   x = 1  ")).toBe("UPDATE t SET x = 1");
    expect(querySummary("x".repeat(200), 10)).toBe(`${"x".repeat(9)}…`);
    expect(querySummary("")).toBe("");
  });

  it("A grade diz Último comando na sessão parada e Consulta em execução na ativa; o estado fica só na coluna de estado", async () => {
    const { view } = setup({ "clients.list": ok() });
    await view.refresh();
    const stopped = view.root.querySelector('tr[data-pid="7"] .client-query-cell');
    expect(stopped?.querySelector(".client-query-kind")?.textContent).toBe("Último comando");
    expect(stopped?.textContent).not.toContain("já terminou");
    // O texto que ia no title agora vai na dica da célula
    const hintOf = (tr: Element | null | undefined): string => {
      tr?.closest("tr")?.querySelector<HTMLElement>("td[data-hint]")?.dispatchEvent(new FocusEvent("focus"));
      return document.querySelector(".hint")?.textContent ?? "";
    };
    expect(hintOf(stopped)).toMatch(/^Último comando:\nUPDATE products/);
    const running = view.root.querySelector('tr[data-pid="4242"] .client-query-cell');
    expect(running?.querySelector(".client-query-kind")?.textContent).toBe("Consulta em execução");
    expect(hintOf(running)).toMatch(/^Consulta em execução:/);
    expect(view.root.querySelector('tr[data-pid="7"] .client-state-label')?.textContent).toBe("parada com transação aberta");
  });

});

describe("clicar na linha abre a Inspeção", () => {
  it("a sessão selecionada mostra detalhes, consulta inteira, só os achados dela e as ações; Esc limpa", async () => {
    const { client } = fakeClient({ "clients.list": ok() });
    const inspect = vi.fn<(build: (() => InspectionItem) | null) => void>();
    const view = createClientsView(client, { connectionId: () => 1, connection: () => undefined, askPassword: vi.fn(), inspect });
    document.body.append(view.root);
    await view.refresh();
    view.root.querySelector<HTMLElement>('tr[data-pid="7"] td:nth-child(2)')?.click();
    const build = inspect.mock.calls.at(-1)?.[0];
    expect(build).toBeTypeOf("function");
    const item = build?.();
    expect(item?.kind).toBe("session");
    expect(item?.title).toContain("7");
    expect(item?.query?.label).toBe("Último comando");
    expect(item?.query?.sql).toContain("UPDATE products");
    expect(item?.findings).toHaveLength(1);
    expect(item?.actions).toBeInstanceOf(HTMLElement);
    view.root.querySelector<HTMLElement>("table")?.dispatchEvent(new KeyboardEvent("keydown", { key: "Escape", bubbles: true }));
    expect(inspect.mock.calls.at(-1)?.[0]).toBeNull();
    document.body.replaceChildren();
  });
});

describe("Atualização automática só troca as linhas da grade", () => {
  function sessions(...list: ReturnType<typeof clientSession>[]) {
    const base = clientsResult();
    return { ...base, clients: { ...base.clients, sessions: list } };
  }

  async function twoReads(second: ReturnType<typeof clientsResult>, inspect?: (build: (() => InspectionItem) | null) => void) {
    let call = 0;
    const first = clientsResult();
    const { client } = fakeClient({ "clients.list": () => ({ ok: true, result: call++ === 0 ? first : second }) });
    const view = createClientsView(client, {
      connectionId: () => 1,
      connection: () => undefined,
      askPassword: vi.fn(),
      ...(inspect ? { inspect } : {}),
    });
    document.body.append(view.root);
    await view.refresh();
    return view;
  }

  it("Filtros, ordenação, cabeçalho e linhas sem mudança continuam os mesmos nós", async () => {
    const second = clientsResult();
    // a sessão 4242 mudou; 7 e 9 ficam iguais
    second.clients.sessions[0] = clientSession({ query: "SELECT 2", query_seconds: 9 });
    const view = await twoReads(second);
    choose(view.root, "clients-state", "idle");
    choose(view.root, "clients-state", "all");
    view.root.querySelector<HTMLElement>('[data-sort="pid"]')?.click();
    const keep = {
      table: view.root.querySelector("table"),
      thead: view.root.querySelector("thead"),
      tbody: view.root.querySelector("tbody"),
      stateSelect: view.root.querySelector('[data-filter="clients-state"] [data-state="idle"]'),
      userSelect: view.root.querySelector('select[name="clients-user"]'),
      search: view.root.querySelector('input[name="clients-search"]'),
      refresh: view.root.querySelector('[data-action="refresh-clients"]'),
      row7: view.root.querySelector('tr[data-pid="7"]'),
      row9: view.root.querySelector('tr[data-pid="9"]'),
      sampling: view.root.querySelector(".client-sampling-line, .client-sampling"),
      findings: view.root.querySelector(".ti-findings"),
    };
    expect(keep.table).not.toBeNull();
    const before = pids(view.root);
    await view.refresh({ auto: true });
    expect(view.root.querySelector("table")).toBe(keep.table);
    expect(view.root.querySelector("thead")).toBe(keep.thead);
    expect(view.root.querySelector("tbody")).toBe(keep.tbody);
    expect(view.root.querySelector('[data-filter="clients-state"] [data-state="idle"]')).toBe(keep.stateSelect);
    expect(view.root.querySelector('select[name="clients-user"]')).toBe(keep.userSelect);
    expect(view.root.querySelector('input[name="clients-search"]')).toBe(keep.search);
    expect(view.root.querySelector('[data-action="refresh-clients"]')).toBe(keep.refresh);
    expect(view.root.querySelector('tr[data-pid="7"]')).toBe(keep.row7);
    expect(view.root.querySelector('tr[data-pid="9"]')).toBe(keep.row9);
    expect(view.root.querySelector(".client-sampling-line, .client-sampling")).toBe(keep.sampling);
    expect(view.root.querySelector(".ti-findings")).toBe(keep.findings);
    // ordenação escolhida continua e a linha mudada mostra o dado novo
    expect(pids(view.root)).toEqual(before);
    expect(view.root.querySelector('tr[data-pid="4242"]')?.textContent).toContain("SELECT 2");
  });

  it("o filtro escolhido continua depois da atualização", async () => {
    const view = await twoReads(clientsResult());
    choose(view.root, "clients-state", "idle");
    expect(pids(view.root)).toEqual(["9"]);
    await view.refresh({ auto: true });
    expect(pids(view.root)).toEqual(["9"]);
    expect(view.root.querySelector('[data-filter="clients-state"] [data-state="idle"]')?.getAttribute("aria-pressed")).toBe("true");
  });

  it("Sessão nova entra e sessão que terminou sai, sem refazer a tabela", async () => {
    const second = sessions(clientSession({ pid: 9, state: "idle", query: "" }), clientSession({ pid: 55, query: "SELECT 55" }));
    const view = await twoReads(second);
    const table = view.root.querySelector("table");
    await view.refresh({ auto: true });
    expect(view.root.querySelector("table")).toBe(table);
    expect(pids(view.root).sort()).toEqual(["55", "9"]);
  });

  it("A Inspeção segue a sessão selecionada e, se ela terminou, diz isso em vez de fechar", async () => {
    const inspect = vi.fn<(build: (() => InspectionItem) | null) => void>();
    const second = sessions(clientSession({ pid: 9, state: "idle", query: "" }));
    const view = await twoReads(second, inspect);
    view.root.querySelector<HTMLElement>('tr[data-pid="7"] td:nth-child(2)')?.click();
    expect(inspect.mock.calls.at(-1)?.[0]).toBeTypeOf("function");
    const calls = inspect.mock.calls.length;
    await view.refresh({ auto: true });
    expect(inspect.mock.calls.length).toBeGreaterThan(calls);
    const last = inspect.mock.calls.at(-1)?.[0];
    expect(last).toBeTypeOf("function");
    const item = last?.();
    expect(item?.title).toContain("7");
    expect(JSON.stringify(item?.fields)).toContain("terminou");
  });

  it("a Inspeção não é refeita quando a sessão selecionada não mudou", async () => {
    const inspect = vi.fn<(build: (() => InspectionItem) | null) => void>();
    const view = await twoReads(clientsResult(), inspect);
    view.root.querySelector<HTMLElement>('tr[data-pid="7"] td:nth-child(2)')?.click();
    const calls = inspect.mock.calls.length;
    await view.refresh({ auto: true });
    expect(inspect.mock.calls.length).toBe(calls);
    expect(view.root.querySelector('tr[data-pid="7"]')?.classList.contains("row-selected")).toBe(true);
  });

  it("a atualização automática não troca o texto do botão Atualizar", async () => {
    const view = await twoReads(clientsResult());
    const label = view.root.querySelector('[data-action="refresh-clients"] span');
    const pending = view.refresh({ auto: true });
    expect(label?.textContent).toBe("Atualizar");
    await pending;
  });
});

describe("Filtro Todos exceto Sleep", () => {
  it("Esconde as sessões paradas (idle no PostgreSQL) e mantém as paradas com transação aberta", async () => {
    const { view } = setup({ "clients.list": ok() });
    await view.refresh();
    expect(view.root.querySelector('[data-state-preset="not_idle"]')?.textContent).toBe("Todos exceto parados");
    choose(view.root, "clients-state", "not_idle");
    expect(pids(view.root).sort()).toEqual(["4242", "7"]);
  });

  it("no MySQL a opção se chama Sleep e o filtro vale igual", async () => {
    const result = clientsResult();
    result.clients.engine = "mysql";
    const { view } = setup({ "clients.list": () => ({ ok: true, result }) });
    await view.refresh();
    const labels = [...view.root.querySelectorAll<HTMLElement>("[data-state-preset]")].map((o) => o.textContent);
    expect(labels).toContain("Todos exceto Sleep");
    choose(view.root, "clients-state", "not_idle");
    expect(pids(view.root)).not.toContain("9");
  });

  it("a escolha é lembrada por conexão", async () => {
    const first = setup({ "clients.list": ok() });
    await first.view.refresh();
    choose(first.view.root, "clients-state", "not_idle");
    document.body.replaceChildren();
    const again = setup({ "clients.list": ok() });
    await again.view.refresh();
    expect(pids(again.view.root).sort()).toEqual(["4242", "7"]);
    expect(again.view.root.querySelector('[data-state-preset="not_idle"]')?.getAttribute("aria-pressed")).toBe("true");
    // outra conexão não herda
    document.body.replaceChildren();
    const { client } = fakeClient({ "clients.list": ok() });
    const other = createClientsView(client, { connectionId: () => 2, connection: () => record, askPassword: vi.fn() });
    document.body.append(other.root);
    await other.refresh();
    expect(pids(other.root)).toHaveLength(3);
  });

  it("inglês: All except idle", async () => {
    setLanguage("en");
    const { view } = setup({ "clients.list": ok() });
    await view.refresh();
    const labels = [...view.root.querySelectorAll<HTMLElement>("[data-state-preset]")].map((o) => o.textContent);
    expect(labels).toContain("All except idle");
    expect(view.root.querySelector('tr[data-pid="7"] .client-query-kind')?.textContent).toBe("Last command");
  });
});

describe("Grade única", () => {
  it("Clientes usa a grade única", async () => {
    const { view } = setup({ "clients.list": ok() });
    await view.refresh();
    expect(view.root.querySelector('[data-grid="clients"] .dg-toolbar')).not.toBeNull();
    // ordenar, mover, redimensionar, escolher colunas e paginar: tudo do componente único
    expect(view.root.querySelector('[data-grid="clients"] [data-action="choose-columns"]')).not.toBeNull();
    expect(view.root.querySelector('[data-grid="clients"] [data-action="page-size"]')).not.toBeNull();
  });

  it("A ordem e as larguras salvas (cols.clients) continuam valendo", async () => {
    window.localStorage.setItem("dbcheckup.ui.cols.clients", JSON.stringify({ order: [2, 0], widths: { "0": 120 } }));
    const { view } = setup({ "clients.list": ok() });
    await view.refresh();
    const heads = [...view.root.querySelectorAll<HTMLElement>("thead th")].map((th) => th.dataset.col);
    // A caixa de marcar é fixa e vem antes de todas
    expect(heads.slice(0, 3)).toEqual(["select", "application", "pid"]);
    expect(view.root.querySelector<HTMLElement>('col[data-col="pid"]')?.style.width).toBe("120px");
  });
});

describe("Copiar SQL", () => {
  it("A coluna de consulta tem Copiar e copia a consulta inteira", async () => {
    const writeText = vi.fn<(text: string) => Promise<void>>(async () => undefined);
    Object.defineProperty(navigator, "clipboard", { value: { writeText }, configurable: true });
    const { view } = setup({ "clients.list": ok() });
    await view.refresh();
    const row = view.root.querySelector('tr[data-pid="4242"]');
    row?.querySelector<HTMLButtonElement>('[data-action="copy-sql"]')?.click();
    await vi.waitFor(() => expect(writeText).toHaveBeenCalled());
    expect(String(writeText.mock.calls[0]?.[0]).length).toBeGreaterThan(0);
  });
});

describe("Carregamento padrão", () => {
  it("Lê com o indicador da área (etapa, botão sem 'Lendo...') e termina limpo", async () => {
    let release!: () => void;
    const gate = new Promise<void>((resolve) => {
      release = resolve;
    });
    const { view } = setup({ "clients.list": async () => {
      await gate;
      return { ok: true, result: clientsResult() };
    } });
    const pending = view.refresh();
    const area = view.root.querySelector(".loading-area");
    expect(area?.getAttribute("data-state")).toBe("loading");
    expect(area?.querySelector(".loading-step")?.textContent).toBe("Lendo as sessões do banco");
    expect(view.root.querySelector('[data-action="refresh-clients"]')?.textContent).toBe("Atualizar");
    release();
    await pending;
    expect(area?.getAttribute("data-state")).toBe("idle");
  });
});


describe("Sessões: estados múltiplos e ações em lote", () => {
  const flush = () => new Promise((resolve) => setTimeout(resolve, 0));
  const bulkPreview = (intervention: string, sql: string) => {
    const texts = { pt: "Encerrar as sessões marcadas", en: "Terminate the selected sessions" };
    return {
      connection: { ...record, safe_mode: false },
      intervention: {
        id: intervention,
        engine: "postgresql",
        title: texts,
        description: texts,
        effect: texts,
        sql_template: "SELECT pg_terminate_backend({pid:int})",
        params: [{ name: "pid", kind: "ints" }],
        docs: [],
        session_param: "pid",
        applies: null,
      },
      sql,
      safe_mode: false,
      blocked: false,
    };
  };
  const mark = (root: HTMLElement, pid: number) => {
    const box = root.querySelector<HTMLInputElement>(`input[data-mark-pid="${pid}"]`);
    if (!box) throw new Error(String(pid));
    box.checked = !box.checked;
    box.dispatchEvent(new Event("change"));
  };

  it("A aba se chama Sessões e a introdução aponta Acessos para usuários e permissões", async () => {
    const { view } = setup({ "clients.list": ok() });
    await view.refresh();
    expect(view.root.querySelector(".lock-intro")?.textContent).toContain("Acessos");
    expect(view.root.querySelector(".lock-intro")?.textContent).toContain("várias de uma vez");
    setLanguage("en");
    expect(view.root.querySelector(".lock-intro")?.textContent).toContain("Access tab");
  });

  it("Marca dois estados de uma vez, mostra a contagem de cada um e Todos volta a tudo", async () => {
    const { view } = setup({ "clients.list": ok() });
    await view.refresh();
    const chip = (state: string) => view.root.querySelector<HTMLButtonElement>(`[data-filter="clients-state"] [data-state="${state}"]`);
    expect(chip("active")?.textContent).toBe("ativa (1)");
    chip("active")?.click();
    chip("idle")?.click();
    expect(pids(view.root).sort()).toEqual(["4242", "9"]);
    expect(chip("active")?.getAttribute("aria-pressed")).toBe("true");
    expect(chip("idle")?.getAttribute("aria-pressed")).toBe("true");
    chip("active")?.click();
    expect(pids(view.root)).toEqual(["9"]);
    view.root.querySelector<HTMLButtonElement>('[data-state-preset="all"]')?.click();
    expect(pids(view.root)).toHaveLength(3);
    expect(view.root.querySelector('[data-state-preset="all"]')?.getAttribute("aria-pressed")).toBe("true");
  });

  it("A escolha de vários estados é lembrada por conexão; a preferência antiga ainda vale", async () => {
    window.localStorage.setItem("dbcheckup.ui.clients.state.1", "idle");
    const first = setup({ "clients.list": ok() });
    await first.view.refresh();
    expect(pids(first.view.root)).toEqual(["9"]);
    first.view.root.querySelector<HTMLButtonElement>('[data-filter="clients-state"] [data-state="active"]')?.click();
    document.body.replaceChildren();
    const again = setup({ "clients.list": ok() });
    await again.view.refresh();
    expect(pids(again.view.root).sort()).toEqual(["4242", "9"]);
  });

  it("Marca sessões, Marcar todas pega as mostradas (menos a do app) e a barra diz quantas", async () => {
    const result = clientsResult();
    const first = result.clients.sessions[0];
    if (first) result.clients.sessions[0] = { ...first, own: true };
    const { view } = setup({ "clients.list": () => ({ ok: true, result }) });
    await view.refresh();
    const bar = view.root.querySelector<HTMLElement>(".client-bulk");
    expect(bar?.dataset.count).toBe("0");
    expect(view.root.querySelector<HTMLButtonElement>('[data-action="bulk-terminate"]')?.disabled).toBe(true);
    expect(view.root.querySelector<HTMLButtonElement>('[data-action="bulk-clear"]')?.hidden).toBe(true);
    expect(view.root.querySelector('input[data-mark-pid="4242"]')).toBeNull();
    mark(view.root, 7);
    expect(bar?.textContent).toContain("1 sessão marcada");
    const all = view.root.querySelector<HTMLInputElement>('input[name="clients-select-all"]');
    expect(all?.indeterminate).toBe(true);
    if (!all) throw new Error("select-all");
    all.checked = true;
    all.dispatchEvent(new Event("change"));
    expect(bar?.textContent).toContain("2 sessões marcadas");
    expect(view.root.querySelector<HTMLButtonElement>('[data-action="bulk-terminate"]')?.disabled).toBe(false);
    // o filtro esconde a 7: ela sai da marcação (só age no que está à vista)
    choose(view.root, "clients-state", "idle");
    expect(bar?.dataset.count).toBe("1");
    view.root.querySelector<HTMLButtonElement>('[data-action="bulk-clear"]')?.click();
    expect(bar?.dataset.count).toBe("0");
  });

  it("Encerrar sessões roda uma intervenção só, com prévia, a lista no diálogo e confirmação", async () => {
    const sql = "SELECT pg_terminate_backend(4242);\nSELECT pg_terminate_backend(7)";
    const { view, calls } = setup({
      "clients.list": ok(),
      "interventions.preview": () => ({ ok: true, result: bulkPreview("postgresql.sessions.terminate_many", sql) }),
      "interventions.run": () => ({
        ok: true,
        result: { status: "ok", result: "2/2 ok", entry: {}, steps: [], duration_ms: 1, maintenance: null, change: null },
      }),
    });
    await view.refresh();
    mark(view.root, 4242);
    mark(view.root, 7);
    view.root.querySelector<HTMLButtonElement>('[data-action="bulk-terminate"]')?.click();
    await flush();
    const previewCall = calls.find((c) => c[0] === "interventions.preview");
    expect(previewCall?.[1]).toMatchObject({ intervention: "postgresql.sessions.terminate_many" });
    expect(((previewCall?.[1] as { params: { pid: number[] } }).params.pid).sort()).toEqual([4242, 7].sort());
    const list = document.querySelector(".dialog .client-bulk-list");
    expect(list?.textContent).toContain("(2)");
    expect(list?.querySelectorAll("li")).toHaveLength(2);
    expect(document.querySelector(".dialog .intervention-sql")?.textContent).toBe(sql);
    expect(calls.some((c) => c[0] === "interventions.run")).toBe(false);
    document.querySelector<HTMLButtonElement>('.dialog [data-action="confirm"]')?.click();
    await flush();
    await flush();
    await flush();
    expect(calls.filter((c) => c[0] === "interventions.run")).toHaveLength(1);
    // depois de rodar: lê de novo e desmarca
    expect(calls.filter((c) => c[0] === "clients.list").length).toBeGreaterThanOrEqual(2);
    expect(view.root.querySelector<HTMLElement>(".client-bulk")?.dataset.count).toBe("0");
  });

  it("Cancelar o diálogo não roda nada e mantém as marcadas", async () => {
    const { view, calls } = setup({
      "clients.list": ok(),
      "interventions.preview": () => ({ ok: true, result: bulkPreview("postgresql.sessions.cancel_many", "SELECT pg_cancel_backend(7)") }),
    });
    await view.refresh();
    mark(view.root, 7);
    view.root.querySelector<HTMLButtonElement>('[data-action="bulk-cancel"]')?.click();
    await flush();
    expect(calls.find((c) => c[0] === "interventions.preview")?.[1]).toMatchObject({ intervention: "postgresql.sessions.cancel_many", params: { pid: [7] } });
    document.querySelector<HTMLButtonElement>('.dialog [data-action="cancel"]')?.click();
    await flush();
    expect(calls.some((c) => c[0] === "interventions.run")).toBe(false);
    expect(view.root.querySelector<HTMLElement>(".client-bulk")?.dataset.count).toBe("1");
  });

  it("Textos da barra e dos estados em inglês", async () => {
    setLanguage("en");
    const { view } = setup({ "clients.list": ok() });
    await view.refresh();
    mark(view.root, 7);
    expect(view.root.querySelector(".client-bulk")?.textContent).toContain("1 session selected");
    expect(view.root.querySelector('[data-action="bulk-terminate"]')?.textContent).toBe("Terminate sessions");
    expect(view.root.querySelector('[data-state-preset="all"]')?.textContent).toBe("All");
    expectOnlyLanguageTexts(view.root.querySelector(".client-bulk") as HTMLElement);
  });
});

describe("Duração pelo limite do servidor", () => {
  // fixture: idle_session_timeout 60 s, idle_in_transaction 100 s, statement sem limite; margem 20%
  it("Abaixo, perto e acima do limite usam a margem; sem limite a sessão fica de fora", () => {
    const sessions = clientsResult().clients.sessions; // 4242 ativa 12 s, 7 parada c/ transação 95 s, 9 parada 40 s
    const base = { states: [], user: "", minSeconds: 0, search: "", limits: clientsResult().session_limits, marginPct: 20 };
    const ids = (relative: "below" | "near" | "above") => filterSessions(sessions, { ...base, relative }).map((s) => s.pid).sort();
    // 7: 95 s contra 100 s (80..120); 9: 40 s contra 60 s (48..72); 4242: sem limite
    expect(ids("below")).toEqual([7]);
    expect(ids("near")).toEqual([7]);
    expect(ids("above")).toEqual([]);
    expect(filterSessions(sessions, { ...base, relative: "below", marginPct: 40 }).map((s) => s.pid).sort()).toEqual([7, 9]);
  });

  it("A Duração oferece Qualquer, as faixas pelo limite com a margem e as fixas; a referência aparece ao escolher", async () => {
    const { view } = setup({ "clients.list": ok() });
    await view.refresh();
    const select = view.root.querySelector<HTMLSelectElement>('select[name="clients-duration"]');
    const labels = [...(select?.options ?? [])].map((o) => o.textContent);
    expect(labels[0]).toBe("Qualquer duração");
    expect(labels).toContain("Perto do limite (±20%)");
    expect(labels).toContain("20% ou mais acima do limite");
    expect(labels).toContain("60 s ou mais");
    const ref = view.root.querySelector<HTMLElement>(".client-duration-ref");
    expect(ref?.hidden).toBe(true);
    choose(view.root, "clients-duration", "near");
    expect(pids(view.root)).toEqual(["7"]);
    expect(ref?.hidden).toBe(false);
    expect(ref?.textContent).toContain("idle_in_transaction_session_timeout 100 s");
    expect(ref?.textContent).toContain("statement_timeout sem limite");
    choose(view.root, "clients-duration", "0");
    expect(pids(view.root)).toHaveLength(3);
  });

  it("Servidor sem nenhum limite desliga as faixas e as fixas seguem valendo", async () => {
    const result = clientsResult({
      session_limits: { active: { name: "max_execution_time", seconds: null }, idle: { name: "wait_timeout", seconds: null }, idle_in_transaction: { name: "wait_timeout", seconds: null } },
    });
    const { view } = setup({ "clients.list": () => ({ ok: true, result }) });
    await view.refresh();
    const near = view.root.querySelector<HTMLOptionElement>('select[name="clients-duration"] option[value="near"]');
    expect(near?.disabled).toBe(true);
    choose(view.root, "clients-duration", "60");
    expect(pids(view.root)).toEqual(["7"]);
  });
});

describe("Célula Programa · origem · banco sem traço solto", () => {
  const withSessions = (sessions: ReturnType<typeof clientSession>[]) => () => {
    const result = clientsResult();
    return { ok: true, result: { ...result, clients: { ...result.clients, sessions } } };
  };
  const cell = (root: HTMLElement, pid: number) =>
    root.querySelector<HTMLElement>(`tr[data-pid="${pid}"] .client-from`)?.textContent ?? "";

  it("Programa vazio não deixa '—' na frente de origem e banco", async () => {
    const { view } = setup({ "clients.list": ok() });
    await view.refresh();
    expect(cell(view.root, 9)).toBe("10.0.0.5 · shop");
  });

  it("Origem ou banco vazios somem sem deixar '·' sobrando", async () => {
    const { view } = setup({
      "clients.list": withSessions([
        clientSession({ pid: 21, application: "psql", client: "", database: "shop" }),
        clientSession({ pid: 22, application: "psql", client: "10.0.0.5", database: "—" }),
        clientSession({ pid: 23, application: "", client: "", database: "shop" }),
      ]),
    });
    await view.refresh();
    expect(cell(view.root, 21)).toBe("psqlshop");
    expect(view.root.querySelector('tr[data-pid="21"] .client-from-detail')?.textContent).toBe("shop");
    expect(view.root.querySelector('tr[data-pid="22"] .client-from-detail')?.textContent).toBe("10.0.0.5");
    expect(cell(view.root, 23)).toBe("shop");
    expect(view.root.querySelector(".client-from")?.textContent).not.toMatch(/·\s*$|^\s*·/);
  });

  it("Só mostra um '—' quando as três partes faltam", async () => {
    const { view } = setup({
      "clients.list": withSessions([clientSession({ pid: 31, application: "", client: " ", database: null as unknown as string })]),
    });
    await view.refresh();
    expect(cell(view.root, 31)).toBe("—");
  });
});

describe("Duração com o limite de Configurações quando o servidor não limita", () => {
  // fixture: statement_timeout sem limite; a ativa 4242 tem 3 s
  const fixtureLimits = {
    idle: { name: "idle_session_timeout", seconds: 60 },
    idle_in_transaction: { name: "idle_in_transaction_session_timeout", seconds: 100 },
  };
  const withApp = (seconds: number) =>
    clientsResult({
      session_limits: {
        ...fixtureLimits,
        active: { name: "statement_timeout", seconds: null, app_reference: { param: "long_query_seconds", label: "Consulta longa: avisar a partir de (s)", seconds } },
      },
    });

  it("a ativa sem limite no servidor entra nas faixas pelo limite de Consulta longa", () => {
    const base = { states: [], user: "", minSeconds: 0, search: "", marginPct: 20 };
    const ids = (limits: ReturnType<typeof clientsResult>["session_limits"], relative: "below" | "near" | "above") =>
      filterSessions(clientsResult().clients.sessions, { ...base, limits, relative }).map((s) => s.pid).sort((a, b) => a - b);
    // 3 s contra 2 s: 20% ou mais acima (>= 2,4 s)
    expect(ids(withApp(2).session_limits, "above")).toEqual([4242]);
    // 3 s contra 3 s: perto (2,4..3,6); não acima
    expect(ids(withApp(3).session_limits, "near")).toEqual([7, 4242]);
    expect(ids(withApp(3).session_limits, "above")).toEqual([]);
  });

  it("com limite no servidor, o de Configurações não entra", () => {
    const limits = { ...fixtureLimits, active: { name: "statement_timeout", seconds: 100, app_reference: { param: "long_query_seconds", label: "x", seconds: 5 } } };
    const out = filterSessions(clientsResult().clients.sessions, { states: [], user: "", minSeconds: 0, search: "", limits, marginPct: 20, relative: "above" });
    expect(out.map((s) => s.pid)).toEqual([]);
  });

  it("a referência diz que o limite veio de Configurações e quais estados ficam de fora", async () => {
    const result = withApp(2);
    result.session_limits = { ...result.session_limits, idle: { name: "idle_session_timeout", seconds: null } } as typeof result.session_limits;
    const { view } = setup({ "clients.list": () => ({ ok: true, result }) });
    await view.refresh();
    choose(view.root, "clients-duration", "above");
    expect(pids(view.root)).toEqual(["4242"]);
    const ref = view.root.querySelector<HTMLElement>(".client-duration-ref")?.textContent ?? "";
    expect(ref).toContain("statement_timeout sem limite no servidor, então vale “Consulta longa: avisar a partir de (s)” de Configurações: 2 s (ativa)");
    expect(ref).toContain("Sessões no estado parada ficam de fora");
    expect(ref).not.toContain("Sessões sem limite no servidor ficam de fora");
  });

  it("só a referência de Configurações já liga as faixas", async () => {
    const result = clientsResult({
      session_limits: {
        active: { name: "max_execution_time", seconds: null, app_reference: { param: "long_query_seconds", label: "Long query", seconds: 60 } },
        idle: { name: "wait_timeout", seconds: null },
        idle_in_transaction: { name: "wait_timeout", seconds: null },
      },
    });
    const { view } = setup({ "clients.list": () => ({ ok: true, result }) });
    await view.refresh();
    const near = view.root.querySelector<HTMLOptionElement>('select[name="clients-duration"] option[value="near"]');
    expect(near?.disabled).toBe(false);
  });

  it("a referência em inglês", async () => {
    setLanguage("en");
    try {
      const { view } = setup({ "clients.list": () => ({ ok: true, result: withApp(2) }) });
      await view.refresh();
      choose(view.root, "clients-duration", "above");
      const ref = view.root.querySelector<HTMLElement>(".client-duration-ref")?.textContent ?? "";
      expect(ref).toContain("statement_timeout has no server limit, so “Consulta longa: avisar a partir de (s)” from Settings applies: 2 s");
    } finally {
      setLanguage("pt");
    }
  });
});

describe("a Inspeção não abre sozinha na atualização", () => {
  async function withLayout() {
    const layout = createLayout();
    // a cada leitura a sessão 4242 está há mais tempo rodando, como no servidor de verdade
    let seconds = 3;
    const { client } = fakeClient({
      "clients.list": () => {
        const result = clientsResult();
        result.clients.sessions[0] = clientSession({ query_seconds: seconds++ });
        return { ok: true, result };
      },
    });
    const view = createClientsView(client, {
      connectionId: () => 1,
      connection: () => undefined,
      askPassword: vi.fn(),
      inspect: (build) => inspectInLayout(layout, build),
    });
    document.body.append(view.root);
    await view.refresh();
    return { layout, view };
  }

  it("o clique na linha abre a Inspeção", async () => {
    const { layout, view } = await withLayout();
    expect(layout.isPanelOpen()).toBe(false);
    view.root.querySelector<HTMLElement>('tr[data-pid="7"] td:nth-child(2)')?.click();
    expect(layout.isPanelOpen()).toBe(true);
    document.body.replaceChildren();
  });

  it("fechada pela pessoa, a Inspeção continua fechada nas leituras novas e mostra a mais nova", async () => {
    const { layout, view } = await withLayout();
    view.root.querySelector<HTMLElement>('tr[data-pid="4242"] td:nth-child(2)')?.click();
    layout.setPanelOpen(false);
    await view.refresh({ auto: true });
    await view.refresh();
    expect(layout.isPanelOpen()).toBe(false);
    expect(layout.panel.textContent).toContain("4242");
    document.body.replaceChildren();
  });

  it("a sessão selecionada que termina não reabre o painel", async () => {
    let call = 0;
    const gone = clientsResult();
    gone.clients.sessions = gone.clients.sessions.filter((s) => s.pid !== 7);
    const layout = createLayout();
    const { client } = fakeClient({ "clients.list": () => ({ ok: true, result: call++ === 0 ? clientsResult() : gone }) });
    const view = createClientsView(client, { connectionId: () => 1, connection: () => undefined, askPassword: vi.fn(), inspect: (b) => inspectInLayout(layout, b) });
    document.body.append(view.root);
    await view.refresh();
    view.root.querySelector<HTMLElement>('tr[data-pid="7"] td:nth-child(2)')?.click();
    layout.setPanelOpen(false);
    await view.refresh({ auto: true });
    expect(layout.isPanelOpen()).toBe(false);
    expect(layout.panel.textContent).toContain("terminou");
    document.body.replaceChildren();
  });
});

describe("Consulta longa inteira para copiar", () => {
  const LONG = `SELECT ${Array.from({ length: 3000 }, (_, i) => `${i} AS c${i}`).join(", ")}`;

  function cutResult(engine: "mysql" | "postgresql") {
    const base = clientsResult();
    const name = engine === "mysql" ? "performance_schema_max_sql_text_length" : "track_activity_query_size";
    return clientsResult({
      clients: {
        ...base.clients,
        engine,
        query_limit: { name, bytes: 1024 },
        sessions: [
          clientSession({ pid: 50, state: "active", state_raw: "Query", query: LONG, query_cut: null }),
          clientSession({ pid: 51, state: "idle", state_raw: "Sleep", query: LONG.slice(0, 1021) + "...", query_cut: "server" }),
        ],
      },
    });
  }

  it("a consulta inteira (mais de 2000 caracteres) é a que o Copiar copia, sem selo de cortada", async () => {
    const writeText = vi.fn<(text: string) => Promise<void>>(async () => undefined);
    Object.defineProperty(navigator, "clipboard", { value: { writeText }, configurable: true });
    const { view } = setup({ "clients.list": () => ({ ok: true, result: cutResult("mysql") }) });
    await view.refresh();
    const row = view.root.querySelector('tr[data-pid="50"]');
    expect(row?.querySelector("[data-query-cut]")).toBeNull();
    row?.querySelector<HTMLButtonElement>('[data-action="copy-sql"]')?.click();
    await vi.waitFor(() => expect(writeText).toHaveBeenCalledWith(LONG));
  });

  it("consulta cortada pelo servidor ganha o selo, o motivo com o parâmetro e o aviso ao copiar", async () => {
    const writeText = vi.fn<(text: string) => Promise<void>>(async () => undefined);
    Object.defineProperty(navigator, "clipboard", { value: { writeText }, configurable: true });
    const { view } = setup({ "clients.list": () => ({ ok: true, result: cutResult("mysql") }) });
    await view.refresh();
    const badge = view.root.querySelector<HTMLElement>('tr[data-pid="51"] [data-query-cut]');
    expect(badge?.textContent).toBe("cortada");
    expect(badge?.title).toContain("performance_schema_max_sql_text_length");
    expect(badge?.title).toContain("1.024");
    expect(badge?.title).toContain("reinicie o MySQL");
    view.root.querySelector<HTMLButtonElement>('tr[data-pid="51"] [data-action="copy-sql"]')?.click();
    await vi.waitFor(() => expect(writeText).toHaveBeenCalled());
    await vi.waitFor(() => expect(document.body.textContent).toContain("esta consulta está cortada"));
  });

  it("a Inspeção da sessão mostra o motivo e como aumentar o limite (PostgreSQL)", async () => {
    const result = cutResult("postgresql");
    result.clients.sessions[1] = clientSession({ pid: 51, state: "active", state_raw: "active", query: LONG.slice(0, 1023), query_cut: "server" });
    const { client } = fakeClient({ "clients.list": () => ({ ok: true, result }) });
    const inspect = vi.fn<(build: (() => InspectionItem) | null) => void>();
    const view = createClientsView(client, { connectionId: () => 1, connection: () => undefined, askPassword: vi.fn(), inspect });
    document.body.append(view.root);
    await view.refresh();
    view.root.querySelector<HTMLElement>('tr[data-pid="51"] td:nth-child(2)')?.click();
    const note = inspect.mock.calls.at(-1)?.[0]?.()?.query?.note;
    expect(note?.textContent).toContain("track_activity_query_size");
    expect(note?.textContent).toContain("postgresql.conf");
  });

  it("consulta cortada pelo app diz o limite do app", () => {
    expect(queryCutText({ state: "active", query_cut: "app" }, "mysql", null)).toContain("100.000");
    expect(queryCutText({ state: "active", query_cut: null }, "mysql", null)).toBeNull();
  });

  it("os textos novos existem nos dois idiomas", async () => {
    setLanguage("en");
    expect(queryCutText({ state: "idle", query_cut: "server" }, "mysql", { name: "performance_schema_max_sql_text_length", bytes: 1024 })).toContain("restart MySQL");
  });
});
