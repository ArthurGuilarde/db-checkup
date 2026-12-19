import type { InspectionItem } from "../components/inspection";
import { afterEach, describe, expect, it, vi } from "vitest";
import type { AccessLog, AccessLogResult } from "../bridge/commands";
import { setLanguage } from "../i18n";
import { diagnosticsResult, finding, pg17, exactRules } from "../test/fixtures";
import { expectOnlyLanguageTexts, fakeClient, type Handler } from "../test/helpers";
import { createAccessLogView, filterEntries } from "./access-log";
import { formatDateTime } from "./tables-indexes";

const record = diagnosticsResult().connection;

function accessLog(change: Partial<AccessLog> = {}): AccessLog {
  return {
    engine: "postgresql",
    enabled: true,
    readable: true,
    reason: null,
    settings: { log_connections: "on", logging_collector: "on", log_destination: "stderr" },
    source: "log/postgresql-2026-12-15.log",
    truncated: false,
    entries: [
      { at: "2026-12-15T11:43:00.000+00:00", event: "disconnect", user: "app", client: "172.18.0.1", database: "shop", application: "", pid: "91" },
      { at: "2026-12-15T11:42:05.020+00:00", event: "auth_failed", user: "intruso", client: "10.0.0.9", database: "", application: "", pid: "92" },
      { at: "2026-12-15T11:42:00.010+00:00", event: "connect", user: "app", client: "172.18.0.1", database: "shop", application: "billing", pid: "91" },
    ],
    ...change,
  };
}

const offFinding = finding({
  rule_id: "postgresql.logs.connections_not_logged",
  area: "logs",
  severity: "warning",
  object: "log_connections = off",
  technical_term: "log_connections",
  title: "O servidor não registra as conexões",
  values: { log_connections: "off" },
  templates: {
    pt: { title: "O servidor não registra as conexões", explanation: "log_connections está {log_connections}.", suggestion: "Ligue." },
    en: { title: "The server does not log connections", explanation: "log_connections is {log_connections}.", suggestion: "Turn it on." },
  },
  suggested_sql: "ALTER SYSTEM SET log_connections = on;",
  suggested_sql_kind: "intervention",
});

function result(log: AccessLog, change: Partial<AccessLogResult> = {}): AccessLogResult {
  return {
    connection: record,
    version: pg17,
    rules: exactRules,
    language: "pt",
    read_at: "2026-12-15T11:45:00+00:00",
    access_log: log,
    findings: [],
    errors: [],
    rules_run: 1,
    duration_ms: 5,
    cancelled: false,
    ...change,
  };
}

function setup(handlers: Record<string, Handler>, askPassword = vi.fn()) {
  const { client, calls } = fakeClient(handlers);
  const view = createAccessLogView(client, { connectionId: () => 1, connection: () => record, askPassword });
  document.body.append(view.root);
  return { view, calls };
}

afterEach(() => {
  setLanguage("pt");
  document.body.replaceChildren();
});

describe("logs de acesso", () => {
  it("filtra por evento e busca", () => {
    const entries = accessLog().entries;
    expect(filterEntries(entries, { event: "auth_failed", search: "" }).map((e) => e.user)).toEqual(["intruso"]);
    expect(filterEntries(entries, { event: "all", search: "BILLING" }).map((e) => e.pid)).toEqual(["91"]);
  });

  it("ligado e legível: mostra a configuração e os acessos recentes", async () => {
    const { view, calls } = setup({ "logs.access": () => ({ ok: true, result: result(accessLog()) }) });
    await view.refresh();
    expect(calls).toEqual([["logs.access", { id: 1 }]]);
    const root = view.root;
    expect(root.querySelector(".access-state")?.textContent).toBe("Registro de acessos ligado");
    expect([...root.querySelectorAll(".access-settings dt")].map((n) => n.textContent)).toContain("log_connections");
    expect(root.querySelector(".access-source .tech")?.textContent).toBe("log/postgresql-2026-12-15.log");
    expect(root.querySelector(".ti-findings-title")?.textContent).toBe("Acessos recentes: 3");
    const rows = [...root.querySelectorAll<HTMLElement>(".access-table tbody tr")];
    expect(rows.map((r) => r.dataset.event)).toEqual(["disconnect", "auth_failed", "connect"]);
    expect(rows[1]?.textContent).toContain("recusada");
    expect(rows[2]?.textContent).toContain("billing");
    // horário no fuso deste computador, como a "Última leitura"
    expect(rows[0]?.querySelector("td")?.textContent).toBe(formatDateTime("2026-12-15T11:43:00.000+00:00"));
    const select = root.querySelector<HTMLSelectElement>('select[name="access-event"]');
    if (select) {
      select.value = "connect";
      select.dispatchEvent(new Event("change"));
    }
    expect(root.querySelectorAll(".access-table tbody tr")).toHaveLength(1);
  });

  it("desligado: explica o que isso significa e mostra o achado", async () => {
    const log = accessLog({ enabled: false, readable: false, reason: "logging_off", source: null, entries: [], settings: { log_connections: "off" } });
    const { view } = setup({ "logs.access": () => ({ ok: true, result: result(log, { findings: [offFinding] }) }) });
    await view.refresh();
    const root = view.root;
    expect(root.querySelector<HTMLElement>(".access-state")?.dataset.enabled).toBe("false");
    expect(root.querySelector(".access-state")?.textContent).toBe("Registro de acessos desligado");
    expect(root.querySelector('[data-reason="logging_off"]')?.textContent).toContain("não anota quem se conecta");
    expect(root.querySelector(".access-table")).toBeNull();
    expect(root.querySelectorAll(".ti-findings .finding")).toHaveLength(1);
  });

  it("sem permissão: diz o que falta em cada banco", async () => {
    const pg = accessLog({ readable: false, reason: "permission_denied", entries: [] });
    const { view } = setup({ "logs.access": () => ({ ok: true, result: result(pg) }) });
    await view.refresh();
    const reason = view.root.querySelector('[data-reason="permission_denied"]');
    expect([...(reason?.querySelectorAll(".tech") ?? [])].map((n) => n.textContent)).toEqual(["pg_monitor", "pg_read_server_files"]);
    const my = accessLog({ engine: "mysql", readable: false, reason: "permission_denied", entries: [] });
    const second = setup({ "logs.access": () => ({ ok: true, result: result(my) }) });
    await second.view.refresh();
    expect(second.view.root.querySelector('[data-reason="permission_denied"] .tech')?.textContent).toBe("mysql.general_log");
  });

  it("diz qual formato leu e por quê, e a mensagem de formato não lido não confunde", async () => {
    const csv = accessLog({ format: "csvlog", destinations: ["csvlog"], source: "log/postgresql.csv" });
    const first = setup({ "logs.access": () => ({ ok: true, result: result(csv) }) });
    await first.view.refresh();
    expect(first.view.root.querySelector<HTMLElement>(".access-format")?.dataset.format).toBe("csvlog");
    expect(first.view.root.querySelector(".access-format")?.textContent).toBe("Formato lido: csvlog.");
    const many = accessLog({ format: "jsonlog", destinations: ["stderr", "csvlog", "jsonlog"] });
    const second = setup({ "logs.access": () => ({ ok: true, result: result(many) }) });
    await second.view.refresh();
    expect(second.view.root.querySelector(".access-format")?.textContent).toContain("o preferido entre os que o servidor grava (stderr, csvlog, jsonlog)");
    const syslog = accessLog({ readable: false, reason: "unsupported_format", format: null, destinations: ["syslog"], source: null, entries: [] });
    const third = setup({ "logs.access": () => ({ ok: true, result: result(syslog) }) });
    await third.view.refresh();
    const text = third.view.root.querySelector('[data-reason="unsupported_format"]')?.textContent ?? "";
    expect(text).toContain("grava o log em syslog");
    expect(text).toContain("só lê stderr, csvlog e jsonlog");
    expect(text).not.toContain("ainda não lê");
    expect(third.view.root.querySelector(".access-format")).toBeNull();
  });

  it("troca de idioma sem ler de novo e só mostra textos do idioma", async () => {
    const { view, calls } = setup({ "logs.access": () => ({ ok: true, result: result(accessLog()) }) });
    await view.refresh();
    setLanguage("en");
    expect(view.root.querySelector(".access-state")?.textContent).toBe("Access logging on");
    expect(calls).toHaveLength(1);
    expectOnlyLanguageTexts(view.root);
  });
});

describe("ligar o log de acesso", () => {
  const flush = () => new Promise((resolve) => setTimeout(resolve, 0));
  const texts = { pt: "Ligar o log de acesso", en: "Turn on the access log" };
  const applies = { pt: "Precisa de recarregar a configuração (reload).", en: "Needs a configuration reload." };
  const sql = "ALTER SYSTEM SET log_connections = on;\nSELECT pg_reload_conf()";
  const preview = () => ({
    ok: true,
    result: {
      connection: { ...record, safe_mode: false },
      intervention: { id: "postgresql.logs.enable_connections", engine: "postgresql", title: texts, description: texts, effect: texts, sql_template: sql, params: [], docs: [], session_param: null, applies },
      sql,
      safe_mode: false,
      blocked: false,
    },
  });
  const off = accessLog({ enabled: false, readable: false, reason: "logging_off", entries: [], source: null, settings: { log_connections: "off", logging_collector: "off", log_destination: "stderr" } });

  it("com o log desligado oferece ligar; mostra o comando, quando vale e o aviso do logging_collector", async () => {
    let enabled = false;
    const { view, calls } = setup({
      "logs.access": () => ({ ok: true, result: result(enabled ? accessLog() : off) }),
      "interventions.preview": preview,
      "interventions.run": () => {
        enabled = true;
        return { ok: true, result: { status: "ok", result: "True", entry: {}, steps: [], duration_ms: 1 } };
      },
    });
    await view.refresh();
    const button = view.root.querySelector<HTMLButtonElement>('[data-action="enable-access-log"]');
    expect(button?.textContent).toBe("Ligar o log de acesso");
    button?.click();
    await flush();
    expect(calls.at(-1)).toEqual(["interventions.preview", { id: 1, intervention: "postgresql.logs.enable_connections", params: {} }]);
    const dialog = document.querySelector<HTMLElement>(".dialog");
    expect(dialog?.querySelector(".intervention-sql")?.textContent).toBe(sql);
    expect(dialog?.textContent).toContain("Quando passa a valer");
    expect(dialog?.querySelector(".intervention-applies")?.textContent).toBe(applies.pt);
    expect(dialog?.querySelector(".access-collector-note")?.textContent).toContain("logging_collector, hoje off");
    document.querySelector<HTMLButtonElement>('.dialog [data-action="confirm"]')?.click();
    await flush();
    await flush();
    expect(calls.map(([c]) => c).slice(-2)).toEqual(["interventions.run", "logs.access"]);
    // ligado e legível: a oferta some
    expect(view.root.querySelector('[data-action="enable-access-log"]')).toBeNull();
  });

  it("no MySQL oferece também quando o general log só grava em arquivo; ligado e legível não oferece", async () => {
    const mysqlFile = accessLog({ engine: "mysql", enabled: true, readable: false, reason: "log_to_file", entries: [], source: null, settings: { general_log: "ON", log_output: "FILE" } });
    const first = setup({ "logs.access": () => ({ ok: true, result: result(mysqlFile) }) });
    await first.view.refresh();
    expect(first.view.root.querySelector('[data-action="enable-access-log"]')).not.toBeNull();
    const on = setup({ "logs.access": () => ({ ok: true, result: result(accessLog()) }) });
    await on.view.refresh();
    expect(on.view.root.querySelector('[data-action="enable-access-log"]')).toBeNull();
  });
});

describe("clicar na linha abre a Inspeção", () => {
  it("o acesso selecionado mostra todos os campos", async () => {
    const { client } = fakeClient({ "logs.access": () => ({ ok: true, result: result(accessLog()) }) });
    const inspect = vi.fn<(build: (() => InspectionItem) | null) => void>();
    const view = createAccessLogView(client, { connectionId: () => 1, connection: () => record, askPassword: vi.fn(), inspect });
    document.body.append(view.root);
    await view.refresh();
    view.root.querySelector<HTMLElement>(".access-table tbody tr td")?.click();
    const item = inspect.mock.calls.at(-1)?.[0]?.();
    expect(item?.kind).toBe("log");
    expect(item?.fields.map((f) => f.label)).toEqual(["Usuário", "Origem", "Banco", "Programa", "Sessão"]);
    document.body.replaceChildren();
  });
});

describe("Grade única", () => {
  it("Os acessos recentes usam a grade única", async () => {
    const { view } = setup({ "logs.access": () => ({ ok: true, result: result(accessLog()) }) });
    await view.refresh();
    expect(view.root.querySelector('[data-grid="access-log"] .dg-toolbar')).not.toBeNull();
    // ordenar, mover, redimensionar, escolher colunas e paginar: tudo do componente único
    expect(view.root.querySelector('[data-grid="access-log"] [data-action="choose-columns"]')).not.toBeNull();
    expect(view.root.querySelector('[data-grid="access-log"] [data-action="page-size"]')).not.toBeNull();
  });
});

describe("Carregamento padrão", () => {
  it("Lê com o indicador da área (etapa, botão sem 'Lendo...') e termina limpo", async () => {
    let release!: () => void;
    const gate = new Promise<void>((resolve) => {
      release = resolve;
    });
    const { view } = setup({ "logs.access": async () => {
      await gate;
      return { ok: true, result: result(accessLog()) };
    } });
    const pending = view.refresh();
    const area = view.root.querySelector(".loading-area");
    expect(area?.getAttribute("data-state")).toBe("loading");
    expect(area?.querySelector(".loading-step")?.textContent).toBe("Lendo o log de acessos");
    expect(view.root.querySelector('[data-action="refresh-access-log"]')?.textContent).toBe("Atualizar");
    release();
    await pending;
    expect(area?.getAttribute("data-state")).toBe("idle");
  });
});

