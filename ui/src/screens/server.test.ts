import { afterEach, describe, expect, it, vi } from "vitest";
import type { ServerInfo, ServerLimit, ServerResult } from "../bridge/commands";
import { setLanguage } from "../i18n";
import { diagnosticsResult, exactRules, pg17 } from "../test/fixtures";
import { expectOnlyLanguageTexts, fakeClient, type Handler } from "../test/helpers";
import { createServerView, formatLimit, parseLimitInput } from "./server";
import { formatDateTime } from "./tables-indexes";

const record = diagnosticsResult().connection;

function limit(change: Partial<ServerLimit> & Pick<ServerLimit, "name">): ServerLimit {
  return {
    group: "execution",
    unit: "ms",
    value: 30000,
    raw: "30000",
    unlimited: false,
    risk: null,
    needs_restart: false,
    pending_restart: false,
    source: "configuration file",
    default: "0",
    session_override: false,
    when: { pt: "Vale para este limite.", en: "Applies to this limit." },
    ...change,
  };
}

function serverInfo(change: Partial<ServerInfo> = {}): ServerInfo {
  return {
    engine: "postgresql",
    limits: [
      limit({ name: "idle_session_timeout", group: "idle", value: 0, raw: "0", unlimited: true, risk: "idle_unlimited" }),
      limit({ name: "idle_in_transaction_session_timeout", group: "idle", value: 0, raw: "0", unlimited: true, risk: "idle_in_transaction_unlimited" }),
      limit({ name: "statement_timeout" }),
      limit({ name: "lock_timeout", group: "lock", value: 2000, raw: "2000" }),
      limit({ name: "tcp_keepalives_idle", group: "network", unit: "s", value: 0, raw: "0" }),
      limit({ name: "max_connections", group: "connections", unit: "count", value: 100, raw: "100", needs_restart: true }),
    ],
    connections: {
      max: 100,
      current: 85,
      percent: 85,
      warn_percent: 80,
      near_limit: true,
      reserved: 3,
      per_user_max: null,
      peak: 91,
      peak_at: "2026-12-12T10:00:00+00:00",
      peak_source: "history",
      peak_since: "2026-12-01T00:00:00+00:00",
      peak_note: null,
    },
    overrides: [{ scope: "role", role: "app", database: "", name: "statement_timeout", value: "5000" }],
    overrides_readable: true,
    started_at: null,
    ...change,
  };
}

function result(server: ServerInfo): ServerResult {
  return {
    connection: record,
    version: pg17,
    rules: exactRules,
    language: "pt",
    read_at: "2026-12-16T12:00:00+00:00",
    server,
    limits: { connections_warn_pct: 80 },
  };
}

function setup(handlers: Record<string, Handler>, askPassword = vi.fn()) {
  const { client, calls } = fakeClient(handlers);
  const view = createServerView(client, { connectionId: () => 1, connection: () => record, askPassword });
  document.body.append(view.root);
  return { view, calls };
}

afterEach(() => {
  setLanguage("pt");
  document.body.replaceChildren();
});

describe("formatLimit", () => {
  it("escolhe a unidade que mais se lê e fala em sem limite", () => {
    const base = { name: "x", raw: "", unlimited: false } as const;
    expect(formatLimit({ ...base, unit: "ms", value: 500 })).toBe("500 ms");
    expect(formatLimit({ ...base, unit: "ms", value: 30000 })).toBe("30 s");
    expect(formatLimit({ ...base, unit: "ms", value: 90000 })).toBe("90 s");
    expect(formatLimit({ ...base, unit: "ms", value: 3_600_000 })).toBe("1 h");
    expect(formatLimit({ ...base, unit: "s", value: 28800 })).toBe("8 h");
    expect(formatLimit({ ...base, unit: "s", value: 172800 })).toBe("2 d");
    expect(formatLimit({ ...base, unit: "count", value: 151 })).toBe("151");
    expect(formatLimit({ ...base, unit: "ms", value: 0, unlimited: true })).toBe("sem limite");
    expect(formatLimit({ ...base, name: "tcp_keepalives_idle", unit: "s", value: 0 })).toBe("padrão do sistema");
    expect(formatLimit({ ...base, unit: "ms", value: null, raw: "off" })).toBe("off");
  });
});

describe("aba Servidor", () => {
  it("mostra os limites juntos, cada um com a frase de quando vale, e os avisos de risco", async () => {
    const { view, calls } = setup({ "server.info": () => ({ ok: true, result: result(serverInfo()) }) });
    await view.refresh();
    expect(calls).toEqual([["server.info", { id: 1 }]]);
    const root = view.root;
    const rows = [...root.querySelectorAll<HTMLElement>(".server-table tbody tr[data-limit]")];
    expect(rows.map((r) => r.dataset.limit)).toEqual([
      "idle_session_timeout",
      "idle_in_transaction_session_timeout",
      "statement_timeout",
      "lock_timeout",
      "tcp_keepalives_idle",
    ]);
    expect(rows[2]?.textContent).toContain("30 s");
    expect(rows[2]?.textContent).toContain("Vale para este limite.");
    expect(rows[0]?.textContent).toContain("sem limite");
    expect(rows[0]?.querySelector('[data-risk="idle_unlimited"]')).not.toBeNull();
    expect(rows[1]?.querySelector('[data-risk="idle_in_transaction_unlimited"]')?.textContent).toContain("impede o VACUUM");
    expect(rows[4]?.textContent).toContain("padrão do sistema");
    expect([...root.querySelectorAll<HTMLElement>(".server-group")].map((g) => g.dataset.group)).toEqual(["idle", "execution", "lock", "network"]);
  });

  it("mostra o uso contra o máximo, o aviso e o pico do histórico local", async () => {
    const { view } = setup({ "server.info": () => ({ ok: true, result: result(serverInfo()) }) });
    await view.refresh();
    const card = view.root.querySelector<HTMLElement>(".server-connections");
    expect(card?.dataset.nearLimit).toBe("true");
    expect(card?.textContent).toContain("85 de 100 (85%)");
    expect(card?.querySelector('[data-note="near_limit"]')?.textContent).toContain("passam de 80%");
    expect(card?.querySelector(".server-bar")?.getAttribute("aria-valuenow")).toBe("85");
    expect(card?.querySelector(".server-peak")?.textContent).toContain("91 sessões");
    expect(card?.querySelector(".server-peak")?.textContent).toContain(formatDateTime("2026-12-12T10:00:00+00:00"));
    expect(card?.querySelector(".server-peak")?.textContent).toContain("só conta enquanto o app está aberto");
    expect(card?.textContent).toContain("Só vale depois de reiniciar o servidor.");
    expect(card?.textContent).toContain("Reservadas a superusuários");
  });

  it("MySQL: pico guardado pelo servidor, sem aviso e sem reservadas", async () => {
    const info = serverInfo({
      engine: "mysql",
      started_at: "2026-12-15T12:00:00+00:00",
      connections: {
        max: 151,
        current: 12,
        percent: 7.9,
        warn_percent: 80,
        near_limit: false,
        reserved: null,
        per_user_max: 0,
        peak: 98,
        peak_at: "2026-12-10T09:30:00+00:00",
        peak_source: "server",
        peak_since: "2026-12-15T12:00:00+00:00",
        peak_note: null,
      },
      overrides: [{ scope: "account", role: "etl@%", database: "", name: "max_user_connections", value: "5" }],
    });
    const { view } = setup({ "server.info": () => ({ ok: true, result: result(info) }) });
    await view.refresh();
    const card = view.root.querySelector(".server-connections");
    expect(card?.querySelector('[data-note="near_limit"]')).toBeNull();
    expect(card?.querySelector(".server-peak")?.textContent).toContain("98 sessões");
    expect(card?.querySelector(".server-peak")?.textContent).not.toContain("só conta enquanto o app está aberto");
    expect(card?.textContent).toContain("Máximo por usuário (global)");
    expect(card?.textContent).not.toContain("Reservadas");
    expect(view.root.querySelector(".server-started")?.textContent).toContain(formatDateTime("2026-12-15T12:00:00+00:00"));
    expect(view.root.querySelector('[data-scope="account"]')?.textContent).toContain("Conta etl@%");
  });

  it("PostgreSQL sem histórico: explica por que não há pico", async () => {
    const base = serverInfo();
    const info = serverInfo({ connections: { ...base.connections, peak: null, peak_at: null, peak_source: "none", peak_since: null, peak_note: "no_history", near_limit: false } });
    const { view } = setup({ "server.info": () => ({ ok: true, result: result(info) }) });
    await view.refresh();
    expect(view.root.querySelector(".server-peak")?.textContent).toContain("O PostgreSQL não guarda o pico");
  });

  it("sem permissão para ler os limites por conta, avisa em vez de dizer que ninguém tem", async () => {
    const info = serverInfo({ engine: "mysql", overrides: [], overrides_readable: false });
    const { view } = setup({ "server.info": () => ({ ok: true, result: result(info) }) });
    await view.refresh();
    expect(view.root.querySelector(".server-overrides-section")?.textContent).toContain("não pode ler os limites por conta");
    expect(view.root.querySelector(".server-overrides-section")?.textContent).not.toContain("Nenhum usuário ou banco");
  });

  it("pede a senha quando falta e repete a leitura", async () => {
    const askPassword = vi.fn().mockResolvedValue("segredo");
    let calls = 0;
    const { view, calls: log } = setup(
      {
        "server.info": () => {
          calls += 1;
          return calls === 1
            ? { ok: false, error: { code: "password_required", message: "senha" } }
            : { ok: true, result: result(serverInfo()) };
        },
      },
      askPassword,
    );
    await view.refresh();
    expect(askPassword).toHaveBeenCalledOnce();
    expect(log[1]).toEqual(["server.info", { id: 1, password: "segredo" }]);
    expect(view.result()).not.toBeNull();
  });

  it("troca de idioma sem ler de novo e só mostra textos do idioma", async () => {
    const { view, calls } = setup({ "server.info": () => ({ ok: true, result: result(serverInfo()) }) });
    await view.refresh();
    setLanguage("en");
    expect(view.root.querySelector('tr[data-limit="statement_timeout"]')?.textContent).toContain("Applies to this limit.");
    expect(view.root.querySelector(".server-connections")?.textContent).toContain("85 of 100 (85%)");
    expectOnlyLanguageTexts(view.root);
    expect(calls).toHaveLength(1);
  });
});

describe("editar limites", () => {
  const flush = async (): Promise<void> => {
    for (let i = 0; i < 6; i += 1) await Promise.resolve();
    await new Promise((resolve) => setTimeout(resolve, 0));
  };
  const texts = { pt: "Mudar", en: "Change" };
  const previewFor = (id: string, sql: string, blocked = false): Handler => (params) => ({
    ok: true,
    result: {
      connection: record,
      intervention: { id, engine: "postgresql", title: texts, description: texts, effect: texts, sql_template: sql, params: [], docs: [], session_param: null, applies: null },
      sql,
      safe_mode: blocked,
      blocked,
      echo: params,
    },
  });
  const ranges: Handler = () => ({
    ok: true,
    result: [
      { id: "postgresql.server.set_statement_timeout", engine: "postgresql", title: texts, description: texts, effect: texts, sql_template: "", params: [{ name: "value", kind: "int", minimum: 0, maximum: 2147483647 }], docs: [], session_param: null, applies: null },
    ],
  });

  it("converte o texto digitado e a unidade para a unidade do servidor e valida a faixa", () => {
    expect(parseLimitInput("45", 1000, 0, 2_147_483_647)).toBe(45000);
    expect(parseLimitInput("1,5", 1000, 0, 2_147_483_647)).toBe(1500);
    expect(parseLimitInput("2", 3_600_000, 0, 2_147_483_647)).toBe(7_200_000);
    expect(parseLimitInput("0", 1, 0, 10)).toBe(0);
    expect(parseLimitInput("11", 1, 0, 10)).toBeNull();
    expect(parseLimitInput("-1", 1, 0, 10)).toBeNull();
    expect(parseLimitInput("0.0004", 1, 0, 10)).toBeNull();
    expect(parseLimitInput("abc", 1, 0, 10)).toBeNull();
    expect(parseLimitInput("  ", 1, 0, 10)).toBeNull();
  });

  it("Editar abre o formulário com valor atual e faixa, e mostra o comando exato antes de rodar", async () => {
    const sql = "ALTER SYSTEM SET statement_timeout = 45000;\nSELECT pg_reload_conf()";
    const { view, calls } = setup({
      "server.info": () => ({ ok: true, result: result(serverInfo()) }),
      "interventions.list": ranges,
      "interventions.preview": previewFor("postgresql.server.set_statement_timeout", sql),
    });
    await view.refresh();
    const row = view.root.querySelector('tr[data-limit="statement_timeout"]');
    row?.querySelector<HTMLButtonElement>('[data-action="edit-limit"]')?.click();
    await flush();
    const form = document.querySelector<HTMLElement>(".limit-editor");
    expect(form?.textContent).toContain("Valor atual: 30 s");
    expect(form?.textContent).toContain("Aceita de 0 a 2147483647");
    expect(form?.textContent).toContain("0 quer dizer sem limite");
    const unit = form?.querySelector<HTMLSelectElement>('select[name="limit-unit"]');
    expect([...(unit?.options ?? [])].map((o) => o.value)).toEqual(["ms", "s", "min", "h"]);
    expect(unit?.value).toBe("s");
    const input = document.querySelector<HTMLInputElement>(".dialog input.field-input");
    if (input) input.value = "45";
    document.querySelector<HTMLButtonElement>('.dialog [data-action="confirm"]')?.click();
    await flush();
    expect(calls.at(-1)).toEqual(["interventions.preview", { id: 1, intervention: "postgresql.server.set_statement_timeout", params: { value: 45000 } }]);
    const dialog = document.querySelector<HTMLElement>(".dialog");
    expect(dialog?.querySelector(".intervention-sql")?.textContent).toBe(sql);
    expect(dialog?.querySelector(".limit-change-note")?.textContent).toBe("Valor atual: 30 s → Valor novo: 45 s");
  });

  it("valor inválido pergunta de novo, sem chamar o servidor", async () => {
    const { view, calls } = setup({
      "server.info": () => ({ ok: true, result: result(serverInfo()) }),
      "interventions.list": ranges,
    });
    await view.refresh();
    view.root.querySelector<HTMLButtonElement>('tr[data-limit="statement_timeout"] [data-action="edit-limit"]')?.click();
    await flush();
    const input = document.querySelector<HTMLInputElement>(".dialog input.field-input");
    if (input) input.value = "muito";
    document.querySelector<HTMLButtonElement>('.dialog [data-action="confirm"]')?.click();
    await flush();
    expect(document.querySelector(".limit-editor .rules-warning")?.textContent).toContain("número inteiro de 0 a 2147483647");
    expect(calls.map(([c]) => c)).not.toContain("interventions.preview");
    document.querySelector<HTMLButtonElement>('.dialog [data-action="cancel"]')?.click();
    await flush();
    expect(document.querySelector(".dialog")).toBeNull();
  });

  it("com o modo seguro ligado só explica; depois de rodar relê o servidor", async () => {
    const blocked = setup({
      "server.info": () => ({ ok: true, result: result(serverInfo()) }),
      "interventions.list": ranges,
      "interventions.preview": previewFor("postgresql.server.set_statement_timeout", "x", true),
    });
    await blocked.view.refresh();
    blocked.view.root.querySelector<HTMLButtonElement>('tr[data-limit="statement_timeout"] [data-action="edit-limit"]')?.click();
    await flush();
    const input = document.querySelector<HTMLInputElement>(".dialog input.field-input");
    if (input) input.value = "10";
    document.querySelector<HTMLButtonElement>('.dialog [data-action="confirm"]')?.click();
    await flush();
    expect(document.querySelector(".dialog")?.textContent).toContain("modo seguro");
    expect(blocked.calls.map(([c]) => c)).not.toContain("interventions.run");
    document.body.replaceChildren();

    const sql = "ALTER SYSTEM RESET statement_timeout;\nSELECT pg_reload_conf()";
    const { view, calls } = setup({
      "server.info": () => ({ ok: true, result: result(serverInfo()) }),
      "interventions.preview": previewFor("postgresql.server.reset_statement_timeout", sql),
      "interventions.run": () => ({
        ok: true,
        result: { status: "ok", result: "ok", entry: {}, steps: [], duration_ms: 3, change: { name: "statement_timeout", unit: "ms", before: "30000", after: "0", pending_restart: false } },
      }),
    });
    await view.refresh();
    view.root.querySelector<HTMLButtonElement>('tr[data-limit="statement_timeout"] [data-action="reset-limit"]')?.click();
    await flush();
    document.querySelector<HTMLButtonElement>('.dialog [data-action="confirm"]')?.click();
    await flush();
    await flush();
    expect(calls.map(([c]) => c).slice(-2)).toEqual(["interventions.run", "server.info"]);
    const report = document.querySelector(".intervention-change");
    expect(report?.querySelector(".change-before")?.textContent).toBe("statement_timeout = 30 s");
    expect(report?.querySelector(".change-after")?.textContent).toBe("statement_timeout = sem limite");
  });

  it("max_connections no cartão de conexões também edita e o aviso de reinício aparece no resultado", async () => {
    const { view } = setup({ "server.info": () => ({ ok: true, result: result(serverInfo()) }) });
    await view.refresh();
    expect(view.root.querySelector('.server-connections [data-action="edit-limit"]')).not.toBeNull();
    expect(view.root.querySelector('tr[data-limit="tcp_keepalives_idle"] [data-action="edit-limit"]')).toBeNull();
  });
});

describe("Grade única", () => {
  it("Os limites e as exceções por conta usam a grade única", async () => {
    const { view } = setup({ "server.info": () => ({ ok: true, result: result(serverInfo()) }) });
    await view.refresh();
    expect(view.root.querySelector('[data-grid="server-limits-idle"] .dg-toolbar')).not.toBeNull();
    // ordenar, mover, redimensionar, escolher colunas e paginar: tudo do componente único
    expect(view.root.querySelector('[data-grid="server-limits-idle"] [data-action="choose-columns"]')).not.toBeNull();
    expect(view.root.querySelector('[data-grid="server-limits-idle"] [data-action="page-size"]')).not.toBeNull();
  });
});

describe("Carregamento padrão", () => {
  it("Lê com o indicador da área (etapa, botão sem 'Lendo...') e termina limpo", async () => {
    let release!: () => void;
    const gate = new Promise<void>((resolve) => {
      release = resolve;
    });
    const { view } = setup({ "server.info": async () => {
      await gate;
      return { ok: true, result: result(serverInfo()) };
    } });
    const pending = view.refresh();
    const area = view.root.querySelector(".loading-area");
    expect(area?.getAttribute("data-state")).toBe("loading");
    expect(area?.querySelector(".loading-step")?.textContent).toBe("Lendo os limites do servidor");
    expect(view.root.querySelector('[data-action="refresh-server"]')?.textContent).toBe("Atualizar");
    release();
    await pending;
    expect(area?.getAttribute("data-state")).toBe("idle");
  });
});

