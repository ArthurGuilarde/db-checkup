import { afterEach, describe, expect, it, vi } from "vitest";
import type {
  AccessRole,
  AccessRolesResult,
  ErrorLogResult,
  ObjectsResult,
  UserLimitsInfo,
  UserActivity,
  UsersInfo,
  UsersResult,
} from "../bridge/commands";
import type { InspectionItem } from "../components/inspection";
import { setLanguage } from "../i18n";
import { diagnosticsResult, exactRules, pg17 } from "../test/fixtures";
import {
  expectOnlyLanguageTexts,
  fakeClient,
  type Handler,
} from "../test/helpers";
import { createAccessView } from "./access";
import { abortReasonText } from "./users";

const record = diagnosticsResult().connection;

function user(
  change: Partial<UserActivity> & Pick<UserActivity, "user">,
): UserActivity {
  return {
    hosts: [],
    account_hosts: [],
    state: "active",
    registered: true,
    connected_now: 0,
    interactions: 10,
    connections: null,
    last_active_at: "2026-12-15T10:00:00+00:00",
    last_active_source: "snapshots",
    never_seen: false,
    databases: 1,
    ...change,
  };
}

function info(change: Partial<UsersInfo> = {}): UsersInfo {
  const users = [
    user({ user: "app", interactions: 5000, databases: 2 }),
    user({
      user: "report",
      state: "idle",
      last_active_at: null,
      last_active_source: null,
    }),
    user({
      user: "ghost",
      state: "inactive",
      interactions: 0,
      last_active_at: null,
      last_active_source: null,
      never_seen: true,
    }),
  ];
  return {
    engine: "postgresql",
    source: "pg_stat_statements",
    counted_since: "2026-08-01T00:00:00+00:00",
    limit_days: 60,
    users,
    warnings: ["pgss_partial"],
    snapshots: 3,
    observed_since: "2026-12-01T00:00:00+00:00",
    counts: { active: 1, idle: 1, inactive: 1, unknown: 0 },
    howto: null,
    ...change,
  };
}

function result(users: UsersInfo): UsersResult {
  return {
    connection: record,
    version: pg17,
    rules: exactRules,
    language: "pt",
    read_at: "2026-12-16T12:00:00+00:00",
    users,
    limits: { user_inactivity_days: 60 },
  };
}

const noLog: ErrorLogResult = {
  engine: "postgresql",
  available: true,
  reason: null,
  source: null,
  entries: [],
  aborted: 0,
  by_user: [],
  truncated: false,
};

/** As contas do servidor que combinam com o uso: na aba única cada uma é uma linha. */
function rolesOf(usage: UsersInfo): AccessRolesResult {
  const users = usage.users.flatMap((u) =>
    (u.account_hosts.length ? u.account_hosts : [""]).map(
      (host): AccessRole => ({
        name: u.user, host, kind: "user", can_login: true, inactive: false, superuser: false, system: false,
        password: { state: "no_expiry", expires_at: null }, groups: [], members: [],
      }),
    ),
  );
  return { engine: usage.engine, readable: true, groups_available: true, users, groups: [], warnings: [] };
}

/** Subaba aberta por clique, como faz quem usa. */
const openTab = (name: string): void => document.querySelector<HTMLButtonElement>(`[role="tab"][data-tab="${name}"]`)?.click();

function setup(handlers: Record<string, Handler>, openHistory?: (user: string) => void) {
  const { client, calls } = fakeClient({
    "access.roles": async () => {
      const res = (await (handlers["users.list"] as unknown as () => unknown)()) as { result: UsersResult };
      return { ok: true, result: rolesOf(res.result.users) };
    },
    ...handlers,
  });
  const inspected: (InspectionItem | null)[] = [];
  const view = createAccessView(client, {
    connectionId: () => 1,
    connection: () => record,
    askPassword: vi.fn(),
    inspect: (build) => inspected.push(build ? build() : null),
    ...(openHistory ? { openHistory } : {}),
  });
  document.body.append(view.root);
  return { view, calls, inspected };
}

afterEach(() => {
  setLanguage("pt");
  document.body.replaceChildren();
});

describe("uso das contas na aba Usuários e Acessos", () => {
  it("lista as contas com estado, interações, avisos e o resumo", async () => {
    const { view, calls } = setup({
      "users.list": () => ({ ok: true, result: result(info()) }),
      "users.error_log": () => ({ ok: true, result: noLog }),
    });
    await view.refresh();
    expect(calls.map((c) => c[0])).toEqual(["access.roles", "users.list", "users.error_log", "users.objects"]);
    const rows = [
      ...view.root.querySelectorAll<HTMLElement>(".users-table tbody tr"),
    ];
    expect(rows.map((r) => r.dataset.name)).toEqual(["app", "report", "ghost"]);
    expect(rows[0]?.textContent).toContain("5.000");
    expect(rows[2]?.textContent).toContain("Sem uso");
    expect(rows[2]?.textContent).toContain("sem uso desde");
    expect(
      view.root.querySelector('[data-warning="pgss_partial"]')?.textContent,
    ).toContain("pg_read_all_stats");
    expect(view.root.querySelector(".access-about summary")?.textContent).toContain(
      "1 em uso · 1 parados · 1 sem uso",
    );
  });

  it("filtra por atividade e por nome", async () => {
    const { view } = setup({
      "users.list": () => ({ ok: true, result: result(info()) }),
      "users.error_log": () => ({ ok: true, result: noLog }),
    });
    await view.refresh();
    const names = () => [...view.root.querySelectorAll<HTMLElement>(".users-table tbody tr[data-name]")].map((r) => r.dataset.name);
    const pick = (value: string) => {
      const select = view.root.querySelector<HTMLSelectElement>('[name="access-filter-usage"]') as HTMLSelectElement;
      select.value = value;
      select.dispatchEvent(new Event("change"));
    };
    const search = (value: string) => {
      const input = view.root.querySelector<HTMLInputElement>('input[type="search"]') as HTMLInputElement;
      input.value = value;
      input.dispatchEvent(new Event("input"));
    };
    pick("inactive");
    expect(names()).toEqual(["ghost"]);
    pick("");
    search("AP");
    expect(names()).toEqual(["app"]);
    pick("idle");
    search("app");
    expect(names()).toEqual([]);
    pick("");
    search("");
    expect(names()).toHaveLength(3);
  });

  it("o seletor de atividade mostra rótulos traduzidos, não o código", async () => {
    const { view } = setup({
      "users.list": () => ({ ok: true, result: result(info()) }),
      "users.error_log": () => ({ ok: true, result: noLog }),
    });
    await view.refresh();
    const select = view.root.querySelector<HTMLSelectElement>('[name="access-filter-usage"]') as HTMLSelectElement;
    expect([...select.options].map((o) => o.textContent)).toEqual(["Atividade: todas", "Em uso", "Parado", "Sem uso", "Dados insuficientes"]);
  });

  it("No MySQL, Origem e Conexões feitas começam escondidas", async () => {
    const { view } = setup({
      "users.list": () => ({ ok: true, result: result(info({ engine: "mysql", source: "performance_schema" })) }),
      "users.error_log": () => ({ ok: true, result: noLog }),
    });
    await view.refresh();
    const heads = [...view.root.querySelectorAll<HTMLElement>(".users-table thead th")].map((th) => th.dataset.col);
    expect(heads).toContain("aborted");
    expect(heads).toContain("interactions");
    expect(heads).not.toContain("from");
    expect(heads).not.toContain("connections");
  });

  it("clicar numa linha abre os detalhes na Inspeção", async () => {
    const { view, inspected } = setup({
      "users.list": () => ({ ok: true, result: result(info()) }),
      "users.error_log": () => ({ ok: true, result: noLog }),
    });
    await view.refresh();
    (view.root.querySelector('tr[data-name="app"] td') as HTMLElement).click();
    expect(inspected.at(-1)?.title).toBe("app");
    expect(
      inspected
        .at(-1)
        ?.fields.map((f) => f.value)
        .join(" "),
    ).toContain("5.000 chamadas");
  });

  it("Inspeção do usuário tem Ver histórico de sessões, que abre o histórico dele", async () => {
    const openHistory = vi.fn();
    const { view, inspected } = setup(
      {
        "users.list": () => ({ ok: true, result: result(info()) }),
        "users.error_log": () => ({ ok: true, result: noLog }),
      },
      openHistory,
    );
    await view.refresh();
    (view.root.querySelector('tr[data-name="app"] td') as HTMLElement).click();
    const button = inspected.at(-1)?.actions?.querySelector<HTMLButtonElement>('[data-action="open-user-history"]');
    expect(button?.textContent).toBe("Ver histórico de sessões");
    button?.click();
    expect(openHistory).toHaveBeenCalledWith("app");
  });

  it("Sem destino para o histórico, a Inspeção não mostra o botão", async () => {
    const { view, inspected } = setup({
      "users.list": () => ({ ok: true, result: result(info()) }),
      "users.error_log": () => ({ ok: true, result: noLog }),
    });
    await view.refresh();
    (view.root.querySelector('tr[data-name="app"] td') as HTMLElement).click();
    expect(inspected.at(-1)?.actions?.querySelector('[data-action="open-user-history"]') ?? null).toBeNull();
  });

  it("Mostra as conexões derrubadas com o motivo explicado", async () => {
    const log: ErrorLogResult = {
      engine: "mysql",
      available: true,
      reason: null,
      source: "performance_schema.error_log",
      truncated: false,
      aborted: 1,
      by_user: [{ user: "app", aborted: 1, reasons: { net_write: 1 } }],
      entries: [
        {
          at: "2026-12-15T10:00:00+00:00",
          thread_id: 4242,
          level: "note",
          code: "",
          subsystem: "",
          message: "",
          kind: "aborted_connection",
          user: "app",
          host: "192.0.2.10",
          database: "shop",
          reason: "net_write",
          reason_text: "",
        },
      ],
    };
    const { view } = setup({
      "users.list": () => ({
        ok: true,
        result: result(info({ engine: "mysql", source: "performance_schema" })),
      }),
      "users.error_log": () => ({ ok: true, result: log }),
    });
    await view.refresh();
    // as interações somem do texto para o "1" ser mesmo o das quedas
    expect(view.root.querySelector('.users-table tr[data-name="app"]')?.textContent?.replace("5.000", "")).toContain("1");
    openTab("aborted");
    const row = view.root.querySelector<HTMLElement>(".users-aborted tbody tr");
    expect(row?.textContent).toContain("4242");
    expect(row?.textContent).toContain("A rede falhou ao enviar");
  });

  it("sem permissão ou sem a tabela, a seção avisa em vez de falhar", async () => {
    const { view } = setup({
      "users.list": () => ({ ok: true, result: result(info()) }),
      "users.error_log": () => ({
        ok: true,
        result: { ...noLog, available: false, reason: "permission_denied" },
      }),
    });
    await view.refresh();
    openTab("aborted");
    expect(
      view.root.querySelector(".users-aborted-unavailable")?.textContent,
    ).toContain("não pode ler o log de erros");
  });

  it("explica o motivo conhecido e repete o texto do servidor no desconhecido", () => {
    expect(
      abortReasonText({
        kind: "aborted_connection",
        reason: "idle_timeout",
        reason_text: "",
      }),
    ).toContain("wait_timeout");
    expect(
      abortReasonText({
        kind: "aborted_connection",
        reason: "other",
        reason_text: "algo novo",
      }),
    ).toContain("algo novo");
    expect(
      abortReasonText({ kind: "auth_failed", reason: "", reason_text: "" }),
    ).toBe("Acesso recusado");
  });

  it("mostra bancos e tabelas por usuário na Inspeção, com origem e período", async () => {
    const objects: ObjectsResult = {
      engine: "postgresql",
      available: true,
      reason: null,
      howto: null,
      sources: ["pg_stat_statements"],
      sampled: false,
      shared: [],
      users: [
        {
          user: "app",
          objects: [
            { kind: "database", schema: "", name: "shop", count: 50, source: "exact", since: "2026-11-16T12:00:00+00:00", until: "2026-12-16T12:00:00+00:00" },
            { kind: "table", schema: "public", name: "orders", count: 50, source: "approximate", since: "2026-11-16T12:00:00+00:00", until: "2026-12-16T12:00:00+00:00" },
          ],
        },
      ],
    };
    const { view, inspected } = setup({
      "users.list": () => ({ ok: true, result: result(info()) }),
      "users.error_log": () => ({ ok: true, result: noLog }),
      "users.objects": () => ({ ok: true, result: objects }),
    });
    await view.refresh();
    (view.root.querySelector('tr[data-name="app"] td') as HTMLElement).click();
    const text = inspected.at(-1)?.fields.map((f) => f.value).join(" | ") ?? "";
    expect(text).toContain("shop (50, exato)");
    expect(text).toContain("public.orders (50, aproximado)");
    openTab("objects");
    expect(view.root.querySelector(".users-objects-section")?.textContent).toContain("a");
  });

  it("MySQL sem o histórico longo: schemas do servidor inteiro, aviso e botão para ligar", async () => {
    const objects: ObjectsResult = {
      engine: "mysql",
      available: true,
      reason: "consumer_off",
      howto: "UPDATE performance_schema.setup_consumers SET ENABLED = 'YES'",
      sources: ["events_statements_summary_by_digest"],
      sampled: false,
      users: [],
      shared: [{ kind: "schema", schema: "", name: "shop", count: 100, source: "exact", since: "2026-11-26T12:00:00+00:00", until: "2026-12-16T12:00:00+00:00" }],
    };
    const { view } = setup({
      "users.list": () => ({ ok: true, result: result(info({ engine: "mysql" })) }),
      "users.error_log": () => ({ ok: true, result: noLog }),
      "users.objects": () => ({ ok: true, result: objects }),
    });
    await view.refresh();
    openTab("objects");
    expect(view.root.querySelector('[data-reason="consumer_off"]')?.textContent).toContain("histórico longo");
    expect(view.root.querySelector('[data-action="enable-history-long"]')).not.toBeNull();
    expect(view.root.querySelector(".users-shared tr")?.textContent).toContain("shop");
    expect(view.root.querySelector('.users-shared tr[data-source="exact"]')).not.toBeNull();
  });

  it("PostgreSQL sem pg_stat_statements: explica e não inventa dado", async () => {
    const objects: ObjectsResult = { engine: "postgresql", available: false, reason: "pgss_missing", howto: "shared_preload_libraries = 'pg_stat_statements'", sources: [], sampled: false, users: [], shared: [] };
    const { view } = setup({
      "users.list": () => ({ ok: true, result: result(info()) }),
      "users.error_log": () => ({ ok: true, result: noLog }),
      "users.objects": () => ({ ok: true, result: objects }),
    });
    await view.refresh();
    openTab("objects");
    expect(view.root.querySelector('[data-reason="pgss_missing"]')?.textContent).toContain("pg_stat_statements");
    expect(view.root.querySelector(".users-shared")).toBeNull();
    expect(view.root.querySelector('[data-action="enable-history-long"]')).toBeNull();
  });

  it("a Inspeção mostra os limites da conta e Voltar ao do servidor chama a intervenção", async () => {
    const limits: UserLimitsInfo = {
      engine: "postgresql",
      user: "app",
      host: "",
      readable: true,
      found: true,
      limits: [
        { name: "statement_timeout", unit: "ms", user_value: "5000", server_value: "30000" },
        { name: "connection_limit", unit: "count", user_value: null, server_value: "100" },
      ],
    };
    const { view, calls, inspected } = setup({
      "users.list": () => ({ ok: true, result: result(info()) }),
      "users.error_log": () => ({ ok: true, result: noLog }),
      "users.limits": () => ({ ok: true, result: limits }),
      "interventions.preview": () => ({ ok: false, error: { code: "intervention_not_found", message: "x" } }),
    });
    await view.refresh();
    (view.root.querySelector('tr[data-name="app"] td') as HTMLElement).click();
    const actions = inspected.at(-1)?.actions as HTMLElement;
    await vi.waitFor(() => expect(actions.querySelectorAll(".user-limit").length).toBe(2));
    expect(calls.find((c) => c[0] === "users.limits")?.[1]).toEqual({ id: 1, user: "app", host: "" });
    const rows = [...actions.querySelectorAll<HTMLElement>(".user-limit")];
    expect(rows[0]?.textContent).toContain("da conta: 5 s");
    expect(rows[0]?.textContent).toContain("do servidor: 30 s");
    expect(rows[1]?.textContent).toContain("segue o do servidor");
    expect(rows[1]?.querySelector<HTMLButtonElement>('[data-action="reset-user-limit"]')?.disabled).toBe(true);
    rows[0]?.querySelector<HTMLButtonElement>('[data-action="reset-user-limit"]')?.click();
    await vi.waitFor(() => expect(calls.some((c) => c[0] === "interventions.preview")).toBe(true));
    expect(calls.find((c) => c[0] === "interventions.preview")?.[1]).toEqual({
      id: 1,
      intervention: "postgresql.user.reset_statement_timeout",
      params: { role: "app" },
    });
  });

  it("MySQL: cada conta (usuário@host) tem os próprios limites e o aviso sem permissão", async () => {
    const denied: UserLimitsInfo = { engine: "mysql", user: "app", host: "%", readable: false, found: false, limits: [] };
    const { view, calls, inspected } = setup({
      "users.list": () => ({ ok: true, result: result(info({ engine: "mysql", users: [user({ user: "app", account_hosts: ["%", "10.%"] })] })) }),
      "users.error_log": () => ({ ok: true, result: noLog }),
      "users.limits": () => ({ ok: true, result: denied }),
    });
    await view.refresh();
    const rows = [...view.root.querySelectorAll<HTMLElement>('tr[data-name="app"]')];
    expect(rows).toHaveLength(2);
    for (const [index, account] of ["app@%", "app@10.%"].entries()) {
      (rows[index]?.querySelector("td:last-child") as HTMLElement).click();
      const limits = inspected.at(-1)?.actions?.querySelector(".user-limits") as HTMLElement;
      await vi.waitFor(() => expect(limits.querySelectorAll(".rules-warning").length).toBe(1));
      expect(limits.textContent).toContain(account);
      expect(limits.textContent).toContain("mysql.user");
    }
    expect(calls.filter((c) => c[0] === "users.limits").map((c) => (c[1] as { host: string }).host)).toEqual(["%", "10.%"]);
  });

  it("troca de idioma sem sobrar texto do outro", async () => {
    const { view } = setup({
      "users.list": () => ({ ok: true, result: result(info()) }),
      "users.error_log": () => ({ ok: true, result: noLog }),
    });
    await view.refresh();
    setLanguage("en");
    expectOnlyLanguageTexts(view.root);
  });
});

describe("Grade única", () => {
  it("As contas usam a grade única", async () => {
    const { view } = setup({
      "users.list": () => ({ ok: true, result: result(info()) }),
      "users.error_log": () => ({ ok: true, result: noLog }),
    });
    await view.refresh();
    expect(view.root.querySelector('[data-grid="access-users"] .dg-toolbar')).not.toBeNull();
    // ordenar, mover, redimensionar, escolher colunas e paginar: tudo do componente único
    expect(view.root.querySelector('[data-grid="access-users"] [data-action="choose-columns"]')).not.toBeNull();
    expect(view.root.querySelector('[data-grid="access-users"] [data-action="page-size"]')).not.toBeNull();
  });
});

describe("Carregamento padrão", () => {
  it("Lê com o indicador da área (etapa, botão sem 'Lendo...') e termina limpo", async () => {
    let release!: () => void;
    const gate = new Promise<void>((resolve) => {
      release = resolve;
    });
    const { view } = setup({ "users.error_log": () => ({ ok: true, result: noLog }), "users.list": async () => {
      await gate;
      return { ok: true, result: result(info()) };
    } });
    const pending = view.refresh();
    const area = view.root.querySelector(".loading-area");
    expect(area?.getAttribute("data-state")).toBe("loading");
    expect(area?.querySelector(".loading-step")?.textContent).toBe("Lendo usuários e grupos");
    expect(view.root.querySelector('[data-action="refresh-access"]')?.textContent).toBe("Atualizar");
    release();
    await pending;
    expect(area?.getAttribute("data-state")).toBe("idle");
  });
});

