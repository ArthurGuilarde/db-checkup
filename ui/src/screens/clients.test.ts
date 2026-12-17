import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import type { ClientHistory, HistoryBucket } from "../bridge/commands";
import { setLanguage } from "../i18n";
import { clientSession, clientsResult, diagnosticsResult } from "../test/fixtures";
import { expectOnlyLanguageTexts, fakeClient, type Handler } from "../test/helpers";
import { createClientsView, duration, filterSessions, findingsByPid, locksText } from "./clients";
import type { InspectionItem } from "../components/inspection";
import { querySummary } from "../components/tech";

const record = diagnosticsResult().connection;

function setup(handlers: Record<string, Handler>, askPassword = vi.fn()) {
  const { client, calls } = fakeClient(handlers);
  const view = createClientsView(client, {
    connectionId: () => 1,
    connection: () => record,
    askPassword,
    now: () => new Date("2026-12-15T10:30:00Z"),
  });
  document.body.append(view.root);
  return { view, calls, askPassword };
}

const ok = (change = {}) => () => ({ ok: true, result: clientsResult(change) });

function pids(root: HTMLElement): string[] {
  return [...root.querySelectorAll<HTMLElement>("tbody tr")].map((tr) => tr.dataset.pid ?? "");
}

function choose(root: HTMLElement, name: string, value: string): void {
  const select = root.querySelector<HTMLSelectElement>(`select[name="${name}"]`);
  if (!select) throw new Error(name);
  select.value = value;
  select.dispatchEvent(new Event("change"));
}

afterEach(() => {
  setLanguage("pt");
  document.body.replaceChildren();
  vi.useRealTimers();
});

describe("regras de exibição", () => {
  it("duração é a da consulta quando ativa e o tempo no estado nos outros casos", () => {
    expect(duration(clientSession({ state: "active", query_seconds: 12, state_seconds: 12 }))).toBe(12);
    expect(duration(clientSession({ state: "idle", query_seconds: null, state_seconds: 40 }))).toBe(40);
  });

  it("filtra por estado, usuário, duração mínima e busca", () => {
    const sessions = clientsResult().clients.sessions;
    const base = { state: "all" as const, user: "", minSeconds: 0, search: "" };
    expect(filterSessions(sessions, { ...base, state: "idle_in_transaction" }).map((s) => s.pid)).toEqual([7]);
    expect(filterSessions(sessions, { ...base, user: "app" }).map((s) => s.pid)).toEqual([4242, 9]);
    expect(filterSessions(sessions, { ...base, minSeconds: 60 }).map((s) => s.pid)).toEqual([7]);
    expect(filterSessions(sessions, { ...base, search: "METABASE" }).map((s) => s.pid)).toEqual([7]);
  });

  it("liga achados à sessão pelo pid", () => {
    expect([...findingsByPid(clientsResult().findings).keys()]).toEqual(["7"]);
  });
});

describe("tela de clientes conectados", () => {
  it("lista as sessões com usuário, programa, origem, estado, consulta e duração, mais os achados", async () => {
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
    expect(row?.querySelector(".client-query")?.getAttribute("title")).toContain("UPDATE products");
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
    const options = [...view.root.querySelectorAll<HTMLOptionElement>('select[name="clients-state"] option')];
    expect(options.map((o) => o.value)).toContain("rolling_back");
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
      askPassword,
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

    it("sair da aba para; voltar retoma; a tela fora da janela para sozinha", async () => {
      const { view, calls } = setup({ "clients.list": ok() });
      view.start();
      view.stop();
      await vi.advanceTimersByTimeAsync(20_000);
      expect(calls).toHaveLength(0);
      view.start();
      view.root.remove();
      await vi.advanceTimersByTimeAsync(20_000);
      expect(view.running()).toBe(false);
      expect(calls).toHaveLength(0);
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

  it("configura intervalo e guarda", async () => {
    const { view, calls } = setup({
      "clients.list": ok(),
      "sampling.set_settings": (p) => ({
        ok: true,
        result: { interval_seconds: 30, retention_days: 7, interval_range: [5, 3600], retention_range: [1, 90], ...(p as object) },
      }),
    });
    await view.refresh();
    const form = view.root.querySelector<HTMLElement>(".client-sampling-form");
    expect(form?.hidden).toBe(true);
    view.root.querySelector<HTMLButtonElement>('[data-action="configure-sampling"]')?.click();
    expect(form?.hidden).toBe(false);
    choose(view.root, "sampling-retention", "30");
    await vi.waitFor(() => expect(calls.at(-1)?.[0]).toBe("sampling.set_settings"));
    expect(calls.at(-1)).toEqual(["sampling.set_settings", { interval_seconds: 30, retention_days: 30 }]);
    await vi.waitFor(() =>
      expect(view.root.querySelector("[data-sampling]")?.textContent).toContain("guardado por 30 dias"),
    );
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
    expect(rolled?.querySelector(".client-query-tag")?.textContent).toBe("já terminou");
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
    expect(row?.textContent).toContain("já terminou");
    expect(row?.querySelectorAll("td")[1]?.textContent).toBe("3");
  });

  it("alterna para Por sessão, filtra por sessão e abre as sessões de um ponto", async () => {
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
    expect(first?.textContent).toContain("já terminou");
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

  it("a grade marca a consulta de sessão parada como já terminada e a ativa como em execução", async () => {
    const { view } = setup({ "clients.list": ok() });
    await view.refresh();
    const stopped = view.root.querySelector('tr[data-pid="7"] .client-query-cell');
    expect(stopped?.querySelector(".client-query-tag")?.textContent).toBe("já terminou");
    expect(stopped?.querySelector(".client-query")?.getAttribute("title")).toMatch(/^Última consulta \(já terminou\):\nUPDATE products/);
    const running = view.root.querySelector('tr[data-pid="4242"] .client-query-cell');
    expect(running?.querySelector(".client-query-tag")).toBeNull();
    expect(running?.querySelector(".client-query")?.getAttribute("title")).toMatch(/^Consulta em execução:/);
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
    expect(item?.query?.label).toBe("Última consulta (já terminou)");
    expect(item?.query?.sql).toContain("UPDATE products");
    expect(item?.findings).toHaveLength(1);
    expect(item?.actions).toBeInstanceOf(HTMLElement);
    view.root.querySelector<HTMLElement>("table")?.dispatchEvent(new KeyboardEvent("keydown", { key: "Escape", bubbles: true }));
    expect(inspect.mock.calls.at(-1)?.[0]).toBeNull();
    document.body.replaceChildren();
  });
});
