import { afterEach, describe, expect, it, vi } from "vitest";
import type { AccessRole, AccessRolesResult, InterventionPreview, UsersResult } from "../bridge/commands";
import type { InspectionItem } from "../components/inspection";
import { groupCheckNote } from "../components/intervention";
import { setLanguage } from "../i18n";
import { diagnosticsResult } from "../test/fixtures";
import { expectOnlyLanguageTexts, fakeClient, type Handler } from "../test/helpers";
import { createAccessView, splitLabel } from "./access";

const record = diagnosticsResult().connection;

function role(change: Partial<AccessRole> & Pick<AccessRole, "name">): AccessRole {
  return {
    host: "",
    kind: "user",
    can_login: true,
    inactive: false,
    superuser: false,
    system: false,
    password: { state: "no_expiry", expires_at: null },
    groups: [],
    members: [],
    ...change,
  };
}

function roles(change: Partial<AccessRolesResult> = {}): AccessRolesResult {
  return {
    engine: "postgresql",
    readable: true,
    groups_available: true,
    users: [
      role({ name: "ana", groups: ["vendas"], password: { state: "valid", expires_at: "2027-01-31T00:00:00+00:00" } }),
      role({ name: "bia", inactive: true, can_login: false }),
    ],
    groups: [role({ name: "vendas", kind: "group", can_login: false, members: ["ana"] })],
    warnings: [],
    ...change,
  };
}

function preview(sql: string, extra: Partial<InterventionPreview> = {}): InterventionPreview {
  return {
    connection: record,
    intervention: {
      id: "x",
      engine: "postgresql",
      title: { pt: "Ação", en: "Action" },
      description: { pt: "desc", en: "desc" },
      effect: { pt: "efeito", en: "effect" },
      params: [],
      docs: [],
    },
    sql,
    safe_mode: false,
    blocked: false,
    ...extra,
  } as unknown as InterventionPreview;
}

const dialog = () => document.querySelector<HTMLElement>(".dialog");
const press = (action: string) => document.querySelector<HTMLButtonElement>(`.dialog [data-action="${action}"]`)?.click();
const flush = () => new Promise((r) => setTimeout(r, 0));

function setup(handlers: Record<string, Handler>, connected = true, openHistory?: (user: string) => void) {
  const { client, calls } = fakeClient({
    "access.roles": () => ({ ok: true, result: roles() }),
    "users.list": () => ({ ok: false, error: { code: "x", message: "x" } }),
    "interventions.preview": () => ({ ok: true, result: preview("SELECT 1") }),
    ...handlers,
  } as never);
  const inspected: (InspectionItem | null)[] = [];
  const view = createAccessView(client, {
    connectionId: () => (connected ? 1 : 0),
    connection: () => (connected ? record : undefined),
    askPassword: vi.fn(),
    inspect: (build) => {
      document.querySelector(".inspection-mount")?.remove();
      const item = build ? build() : null;
      inspected.push(item);
      // a Inspeção real é do layout: aqui só montamos o bloco de ações do item
      if (item?.actions) { const mount = document.createElement("div"); mount.className = "inspection-mount"; mount.append(item.actions); document.body.append(mount); }
    },
    ...(openHistory ? { openHistory } : {}),
  });
  document.body.append(view.root);
  return { view, calls, inspected };
}

afterEach(() => {
  setLanguage("pt");
  document.body.replaceChildren();
});

const rows = (kind: string) => [...document.querySelectorAll<HTMLElement>(`[data-kind="${kind}"] tbody tr`)];
const tabBtn = (name: string) => document.querySelector<HTMLButtonElement>(`[role="tab"][data-tab="${name}"]`) as HTMLButtonElement;
const goGroups = () => tabBtn("groups").click();
const click = (action: string) => document.querySelector<HTMLButtonElement>(`[data-action="${action}"]`)?.click();

describe("aba Acessos", () => {
  it("Sem permissão para ler as contas não diz que o servidor é 5.7 nem repete o aviso", async () => {
    const { view } = setup({
      "access.roles": async () => ({
        ok: true,
        result: roles({
          engine: "mysql",
          readable: false,
          groups_available: false,
          users: [],
          groups: [],
          warnings: [{ code: "permission_denied", message: "x" }],
        }),
      }),
    });
    await view.refresh();
    expect(document.querySelector(".access-no-groups")).toBeNull();
    expect(document.querySelector('[data-warning="permission_denied"]')).toBeNull();
    expect(document.body.textContent).toContain("mysql.role_edges");
  });

  it("Esconde as contas do sistema até marcar Mostrar contas do sistema", async () => {
    const { view } = setup({
      "access.roles": async () => ({
        ok: true,
        result: roles({ users: [role({ name: "ana" }), role({ name: "pg_sys", system: true })] }),
      }),
    });
    await view.refresh();
    expect(rows("user").map((r) => r.dataset.name)).toEqual(["ana"]);
    const box = document.querySelector<HTMLInputElement>('input[name="access-show-system"]');
    box?.click();
    expect(rows("user").map((r) => r.dataset.name)).toEqual(["ana", "pg_sys"]);
  });

  it("Inspeção de um usuário tem Ver histórico de sessões; grupo não tem", async () => {
    const openHistory = vi.fn();
    const { view, inspected } = setup({}, true, openHistory);
    await view.refresh();
    rows("user")[0]?.click();
    const button = (inspected.at(-1) as InspectionItem).actions?.querySelector<HTMLButtonElement>('[data-action="open-user-history"]');
    expect(button?.textContent).toBe("Ver histórico de sessões");
    button?.click();
    expect(openHistory).toHaveBeenCalledWith("ana");
    goGroups();
    rows("group")[0]?.click();
    expect((inspected.at(-1) as InspectionItem).actions?.querySelector('[data-action="open-user-history"]') ?? null).toBeNull();
  });

  it("Lista Usuários e Grupos na grade padrão, com a Inspeção do selecionado", async () => {
    const { view, calls, inspected } = setup({});
    await view.refresh();
    expect(calls[0]?.[0]).toBe("access.roles");
    expect(rows("user").map((r) => r.dataset.name)).toEqual(["ana", "bia"]);
    expect(rows("group")).toHaveLength(0); // uma grade por vez
    rows("user")[0]?.click();
    const item = inspected.at(-1) as InspectionItem;
    expect(item.title).toBe("ana");
    const text = item.fields.map((f) => `${f.label}: ${String(f.value)}`).join("\n");
    expect(text).toContain("Grupos: vendas");
    expect(text).toContain("Vale até");
    expect(text).toContain("Atividade");
    goGroups();
    rows("group")[0]?.click();
    expect((inspected.at(-1) as InspectionItem).fields.map((f) => String(f.value)).join()).toContain("ana");
  });

  it("Mostra a atividade da aba Usuários quando ela responde", async () => {
    const activity = { users: { users: [{ user: "ana", state: "idle" }] } } as unknown as UsersResult;
    const { view, inspected } = setup({ "users.list": () => ({ ok: true, result: activity }) });
    await view.refresh();
    rows("user")[0]?.click();
    const fields = (inspected.at(-1) as InspectionItem).fields;
    expect(String(fields.find((f) => f.label === "Atividade")?.value)).toBe("Parado");
  });

  it("Os botões da linha rodam as intervenções combinadas com os parâmetros certos", async () => {
    const { view, calls } = setup({});
    await view.refresh();
    rows("user")[1]?.click(); // bia, inativa
    expect(document.querySelector('[data-action="enable-user"]')).not.toBeNull();
    expect(document.querySelector('[data-action="disable-user"]')).toBeNull();
    click("enable-user");
    await flush();
    expect(calls.at(-1)).toEqual(["interventions.preview", { id: 1, intervention: "postgresql.access.user.enable", params: { role: "bia" } }]);
    expect(dialog()?.textContent).toContain("sessões que já estão abertas");
    press("cancel");
    await flush();
    rows("user")[0]?.click();
    click("disable-user");
    await flush();
    expect(calls.at(-1)?.[1]).toMatchObject({ intervention: "postgresql.access.user.disable", params: { role: "ana" } });
    press("cancel");
    await flush();
    click("clear-expiry");
    await flush();
    expect(calls.at(-1)?.[1]).toMatchObject({ intervention: "postgresql.access.user.password_expiry_clear" });
    press("cancel");
    await flush();
    goGroups();
    rows("group")[0]?.click();
    click("drop-group");
    await flush();
    expect(calls.at(-1)?.[1]).toMatchObject({ intervention: "postgresql.access.group.drop", params: { group: "vendas" } });
  });

  it("Excluir grupo mostra o group_check na confirmação", async () => {
    const check = { engine: "postgresql", supported: true, server: "", group: "vendas", exists: true, members: 3, owned_objects: 2, privileges: 5, blocked: true, reason: "has_objects", message: null };
    const { view } = setup({ "interventions.preview": () => ({ ok: true, result: preview("DROP ROLE vendas", { group_check: check as never }) }) });
    await view.refresh();
    goGroups();
    rows("group")[0]?.click();
    click("drop-group");
    await flush();
    const box = dialog()?.querySelector(".intervention-group-check");
    expect(box?.textContent).toContain("3 membro(s)");
    expect(box?.textContent).toContain("2 objeto(s)");
    expect(box?.textContent).toContain("não vai rodar");
  });

  it("Validade no PostgreSQL pede data e manda valid_until; data ruim volta com erro", async () => {
    const { view, calls } = setup({});
    await view.refresh();
    rows("user")[0]?.click();
    click("set-expiry");
    const input = () => dialog()?.querySelector<HTMLInputElement>("input") as HTMLInputElement;
    input().value = "amanhã";
    press("confirm");
    await flush();
    expect(dialog()?.textContent).toContain("AAAA-MM-DD");
    input().value = "2027-06-30";
    press("confirm");
    await flush();
    expect(calls.at(-1)).toEqual([
      "interventions.preview",
      { id: 1, intervention: "postgresql.access.user.password_expiry_set", params: { role: "ana", valid_until: "2027-06-30" } },
    ]);
  });

  it("Criar usuário pede o nome e depois a senha pelo campo secreto, sem mandá-la na prévia em claro além do param", async () => {
    const { view, calls } = setup({});
    await view.refresh();
    click("create-user");
    (dialog()?.querySelector("input") as HTMLInputElement).value = "carla";
    press("confirm");
    await flush();
    expect(dialog()?.textContent).toContain("Senha de carla");
    expect(dialog()?.textContent).toContain("Gerar senha");
    const secret = dialog()?.querySelector<HTMLInputElement>("input") as HTMLInputElement;
    secret.value = "S3gredo!";
    press("confirm");
    await flush();
    expect(calls.at(-1)).toEqual([
      "interventions.preview",
      { id: 1, intervention: "postgresql.access.user.create", params: { role: "carla", password: "S3gredo!" } },
    ]);
    press("cancel");
    await flush();
  });

  it("MySQL usa user/host e days; 5.7 mostra aviso e some o que é de grupo", async () => {
    const my = roles({
      engine: "mysql",
      groups_available: false,
      groups: [],
      users: [role({ name: "ana", host: "%" })],
      warnings: [{ code: "groups_unavailable", message: "" }],
    });
    const { view, calls } = setup({ "access.roles": () => ({ ok: true, result: my }) });
    await view.refresh();
    expect(document.querySelector(".access-no-groups")?.textContent).toContain("MySQL 5.7");
    expect(rows("group")).toHaveLength(0);
    expect(tabBtn("groups").disabled).toBe(true);
    tabBtn("groups").click();
    expect(tabBtn("users").getAttribute("aria-selected")).toBe("true");
    expect((document.querySelector('[data-action="create-group"]') as HTMLButtonElement).disabled).toBe(true);
    rows("user")[0]?.click();
    expect(document.querySelector('[data-action="add-to-group"]')).toBeNull();
    click("set-expiry");
    (dialog()?.querySelector("input") as HTMLInputElement).value = "90";
    press("confirm");
    await flush();
    expect(calls.at(-1)?.[1]).toMatchObject({
      intervention: "mysql.access.user.password_expiry_set",
      params: { user: "ana", host: "%", days: 90 },
    });
  });

  it("Sem conexão a tela fica desabilitada e não lê nada", async () => {
    const { view, calls } = setup({}, false);
    expect(await view.refresh()).toBeNull();
    expect(calls).toEqual([]);
    expect((document.querySelector('[data-action="create-user"]') as HTMLButtonElement).disabled).toBe(true);
    expect((document.querySelector('[data-action="refresh-access"]') as HTMLButtonElement).disabled).toBe(true);
    expect(document.querySelector(".access-disabled")?.textContent).toContain("Ligue uma conexão");
  });

  it("Textos em PT e EN, sem misturar idiomas", async () => {
    const { view } = setup({});
    await view.refresh();
    rows("user")[0]?.click();
    expectOnlyLanguageTexts(view.root);
    setLanguage("en");
    expect(view.root.textContent).toContain("Create user");
    rows("user")[1]?.click();
    expect(document.querySelector(".inspection-mount")?.textContent).toContain("Reactivate");
  });

  it("Tem as subabas Usuários e Grupos em tablist, com Usuários inicial e uma grade por vez", async () => {
    const { view } = setup({});
    await view.refresh();
    const list = document.querySelector('[role="tablist"]');
    expect([...(list?.querySelectorAll('[role="tab"]') ?? [])].map((b) => b.textContent)).toEqual(["Usuários (2)", "Grupos (1)"]);
    expect(tabBtn("users").getAttribute("aria-selected")).toBe("true");
    expect(tabBtn("groups").getAttribute("aria-selected")).toBe("false");
    expect(document.querySelector(".ti-findings-title")).toBeNull();
    goGroups();
    expect(tabBtn("groups").getAttribute("aria-selected")).toBe("true");
    expect(rows("user")).toHaveLength(0);
    expect(rows("group").map((r) => r.dataset.name)).toEqual(["vendas"]);
  });

  it("A contagem de cada subaba respeita a busca e Mostrar contas do sistema, que valem nas duas", async () => {
    const { view } = setup({
      "access.roles": async () => ({
        ok: true,
        result: roles({
          users: [role({ name: "ana" }), role({ name: "pg_sys", system: true })],
          groups: [role({ name: "vendas", kind: "group" }), role({ name: "pg_monitor", kind: "group", system: true })],
        }),
      }),
    });
    await view.refresh();
    expect([tabBtn("users").textContent, tabBtn("groups").textContent]).toEqual(["Usuários (1)", "Grupos (1)"]);
    document.querySelector<HTMLInputElement>('input[name="access-show-system"]')?.click();
    expect([tabBtn("users").textContent, tabBtn("groups").textContent]).toEqual(["Usuários (2)", "Grupos (2)"]);
    const search = document.querySelector<HTMLInputElement>('input[name="access-search"]') as HTMLInputElement;
    search.value = "pg_";
    search.dispatchEvent(new Event("input"));
    expect([tabBtn("users").textContent, tabBtn("groups").textContent]).toEqual(["Usuários (1)", "Grupos (1)"]);
    goGroups();
    expect(rows("group").map((r) => r.dataset.name)).toEqual(["pg_monitor"]);
    expect(search.value).toBe("pg_");
  });

  describe("filtro de estado", () => {
    const chip = (state: string) => document.querySelector<HTMLButtonElement>(`[data-filter="access-state"] [data-state="${state}"]`);
    const names = () => rows("user").map((r) => r.dataset.name);
    const users = [
      role({ name: "ana" }),
      role({ name: "bia", inactive: true, can_login: false }),
      role({ name: "root", superuser: true }),
      role({ name: "pg_sys", system: true }),
    ];
    const open = async () => {
      const { view } = setup({ "access.roles": async () => ({ ok: true, result: roles({ users }) }) });
      await view.refresh();
      return view;
    };

    it("mostra só os estados marcados, um ou mais, e Todos limpa", async () => {
      await open();
      expect(names()).toEqual(["ana", "bia", "root"]);
      chip("inactive")?.click();
      expect(names()).toEqual(["bia"]);
      expect(chip("inactive")?.getAttribute("aria-pressed")).toBe("true");
      chip("superuser")?.click();
      expect(names()).toEqual(["bia", "root"]);
      document.querySelector<HTMLButtonElement>('[data-filter="access-state"] [data-state-preset="all"]')?.click();
      expect(names()).toEqual(["ana", "bia", "root"]);
      chip("active")?.click();
      expect(names()).toEqual(["ana", "root"]);
    });

    it("soma com a busca e com Mostrar contas do sistema, e as contagens acompanham", async () => {
      await open();
      expect(chip("active")?.textContent).toBe("Ativo (2)");
      document.querySelector<HTMLInputElement>('input[name="access-show-system"]')?.click();
      expect(chip("active")?.textContent).toBe("Ativo (3)");
      chip("active")?.click();
      const search = document.querySelector<HTMLInputElement>('input[name="access-search"]') as HTMLInputElement;
      search.value = "a";
      search.dispatchEvent(new Event("input"));
      expect(names()).toEqual(["ana"]);
      expect(chip("inactive")?.textContent).toBe("Inativo (1)");
      expect(document.querySelector('[data-tab="users"]')?.textContent).toContain("(1)");
    });

    it("não aparece em Grupos, continua ao voltar e depois de Atualizar, e guarda o foco", async () => {
      const view = await open();
      chip("inactive")?.focus();
      chip("inactive")?.click();
      expect(document.activeElement).toBe(chip("inactive"));
      goGroups();
      expect(document.querySelector('[data-filter="access-state"]')).toBeNull();
      expect(rows("group")).toHaveLength(1);
      document.querySelector<HTMLButtonElement>('[data-tab="users"]')?.click();
      expect(names()).toEqual(["bia"]);
      await view.refresh();
      expect(names()).toEqual(["bia"]);
    });
  });

  describe("uso das contas na mesma tela", () => {
    const seen = (user: string, change: object = {}) => ({
      user, hosts: ["10.0.0.7"], account_hosts: ["%"], state: "active", registered: true, connected_now: 0,
      interactions: 1500, connections: 4, last_active_at: null, last_active_source: "connected", never_seen: false, databases: null, ...change,
    });
    const users = [
      role({ name: "ana", host: "%", groups: ["vendas"] }),
      role({ name: "bia", host: "%", inactive: true, can_login: false, password: { state: "expired", expires_at: null } }),
      role({ name: "caio", host: "%", groups: ["rh"] }),
    ];
    const usageResult = {
      engine: "mysql", source: "performance_schema", counted_since: null, limit_days: 60, warnings: ["few_data"], snapshots: 0, observed_since: null,
      counts: { active: 1, idle: 0, inactive: 2, unknown: 0 }, howto: null,
      users: [seen("ana"), seen("bia", { state: "inactive" }), seen("caio", { state: "inactive" }), seen("antigo", { registered: false, state: "idle" }), seen("event_scheduler", { registered: false })],
    };
    const log = { engine: "mysql", available: true, reason: null, source: "x", entries: [], aborted: 3, by_user: [{ user: "ana", aborted: 3, reasons: { net_read: 3 } }], truncated: false };
    const open = async (extra: Record<string, Handler> = {}) => {
      const made = setup({
        "access.roles": async () => ({ ok: true, result: roles({ engine: "mysql", users }) }),
        "users.list": (() => ({ ok: true, result: { connection: record, read_at: "2026-12-23T12:00:00+00:00", users: usageResult } })) as never,
        "users.error_log": (() => ({ ok: true, result: log })) as never,
        ...extra,
      });
      await made.view.refresh();
      return made;
    };
    const names = () => rows("user").map((r) => r.dataset.name).filter((n) => n !== undefined);
    const pick = (name: string, value: string) => {
      const select = document.querySelector<HTMLSelectElement>(`[name="access-filter-${name}"]`) as HTMLSelectElement;
      select.value = value;
      select.dispatchEvent(new Event("change"));
    };

    it("cada usuário mostra estado, atividade, interações e quedas na mesma linha", async () => {
      await open();
      expect(names()).toEqual(["ana", "bia", "caio", "antigo"]);
      const text = rows("user")[0]?.textContent ?? "";
      for (const part of ["ana@%", "Ativo", "Em uso", "vendas", "1.500", "3"]) expect(text).toContain(part);
      const bia = rows("user").find((r) => r.dataset.name === "bia")?.textContent ?? "";
      expect(bia).toContain("Inativo");
      expect(bia).toContain("Expirada");
      expect(bia).not.toContain("Expirada em");
      expect(bia).toContain("Sem uso");
      expect(document.querySelector(".access-about summary")?.textContent).toContain("1 em uso · 1 parados · 2 sem uso");
    });

    it("quem só aparece no uso entra como Não cadastrado, sem ações nem caixa", async () => {
      const { inspected } = await open();
      const row = rows("user").find((r) => r.dataset.name === "antigo");
      expect(row?.textContent).toContain("Não cadastrado");
      expect(row?.querySelector("input")).toBeNull();
      row?.click();
      expect((inspected.at(-1) as InspectionItem).actions?.querySelector('[data-action="drop-user"], [data-action="am-grant"]')).toBeNull();
      document.querySelector<HTMLButtonElement>('[data-filter="access-state"] [data-state="unregistered"]')?.click();
      expect(names()).toEqual(["antigo"]);
    });

    it("filtra por atividade, grupo e senha, somando, e Limpar filtros volta tudo", async () => {
      await open();
      pick("usage", "inactive");
      expect(names()).toEqual(["bia", "caio"]);
      pick("group", "=rh");
      expect(names()).toEqual(["caio"]);
      pick("group", "-");
      expect(names()).toEqual(["bia"]);
      pick("password", "no_expiry");
      expect(names()).toEqual([]);
      document.querySelector<HTMLButtonElement>('[data-action="clear-access-filters"]')?.click();
      expect(names()).toHaveLength(4);
      pick("password", "expired");
      expect(names()).toEqual(["bia"]);
    });

    it("a Inspeção junta uso, permissões e limites da conta; quedas têm subaba", async () => {
      const { inspected, calls } = await open();
      rows("user")[0]?.click();
      const item = inspected.at(-1) as InspectionItem;
      expect(item.fields.map((f) => f.label)).toEqual(expect.arrayContaining(["Estado", "Atividade", "Grupos", "Interações", "Derrubadas"]));
      expect(item.actions?.querySelector('.user-limits[data-user="ana"]')).not.toBeNull();
      await flush();
      expect(calls.filter(([c]) => c === "users.limits").map(([, p]) => p)).toEqual([{ id: 1, user: "ana", host: "%" }]);
      tabBtn("aborted").click();
      expect(document.querySelector(".users-aborted-section")).not.toBeNull();
      expect(rows("user")).toHaveLength(0);
    });

    it("sem conseguir ler o uso, as contas aparecem assim mesmo", async () => {
      await open({ "users.list": () => ({ ok: false, error: { code: "x", message: "x" } }) });
      expect(names()).toEqual(["ana", "bia", "caio"]);
      expect(document.querySelector('[data-tab="aborted"]')).toBeNull();
      expect(document.querySelector('[data-warning="usage_error"]')?.textContent).toContain("Não deu para ler o uso");
    });

    it("sem poder ler as contas, quem foi visto no uso aparece, sem dizer que não é cadastrado", async () => {
      await open({
        "access.roles": async () => ({ ok: true, result: roles({ engine: "mysql", readable: false, groups_available: false, users: [], groups: [], warnings: [] }) }),
        "users.list": (() => ({
          ok: true,
          result: { connection: record, read_at: "2026-12-23T12:00:00+00:00", users: { ...usageResult, users: [seen("ana", { registered: null })] } },
        })) as never,
      });
      expect(names()).toEqual(["ana"]);
      expect(rows("user")[0]?.textContent).toContain("Em uso");
      expect(rows("user")[0]?.textContent).not.toContain("Não cadastrado");
      expect(rows("user")[0]?.querySelector("input")).toBeNull();
    });
  });

  describe("remover e vários usuários", () => {
    const users = [
      role({ name: "ana", host: "%", groups: ["vendas"] }),
      role({ name: "bia", host: "%", inactive: true, can_login: false }),
      role({ name: "dba", host: "%", own: true }),
      role({ name: "root", host: "%", superuser: true }),
    ];
    const open = async (extra: Partial<InterventionPreview> = {}) => {
      const made = setup({
        "access.roles": async () => ({ ok: true, result: roles({ engine: "mysql", users }) }),
        "interventions.preview": () => ({ ok: true, result: preview("DROP USER x", extra) }),
      });
      await made.view.refresh();
      await flush();
      return made;
    };
    const mark = (name: string) => rows("user").find((r) => r.dataset.name === name)?.querySelector<HTMLInputElement>("input[data-mark-user]");
    const bar = () => document.querySelector<HTMLElement>(".access-bulk") as HTMLElement;
    const bulk = (action: string) => bar().querySelector<HTMLButtonElement>(`[data-action="bulk-${action}"]`) as HTMLButtonElement;
    const previews = (calls: [string, unknown][]) => calls.filter(([c]) => c === "interventions.preview").map(([, p]) => p as { intervention: string; params: Record<string, unknown> });

    it("Remover usuário pede a prévia de uma conta; na própria conta o botão diz por que não pode", async () => {
      const { calls, inspected } = await open();
      rows("user").find((r) => r.dataset.name === "ana")?.click();
      const button = () => (inspected.at(-1) as InspectionItem).actions?.querySelector<HTMLButtonElement>('[data-action="drop-user"]');
      button()?.click();
      await flush();
      expect(previews(calls as never).at(-1)).toMatchObject({ intervention: "mysql.access.user.drop", params: { accounts: [["ana", "%"]] } });
      press("cancel");
      const before = previews(calls as never).length;
      rows("user").find((r) => r.dataset.name === "dba")?.click();
      expect(button()?.getAttribute("aria-disabled")).toBe("true");
      button()?.click();
      await flush();
      expect(previews(calls as never)).toHaveLength(before);
    });

    it("a confirmação avisa o que depende da conta", async () => {
      const { inspected } = await open({ account_impact: [{ name: "ana", host: "%", sessions: 2, owned_objects: null, privileges: null, definers: 3 }] });
      rows("user").find((r) => r.dataset.name === "ana")?.click();
      (inspected.at(-1) as InspectionItem).actions?.querySelector<HTMLButtonElement>('[data-action="drop-user"]')?.click();
      await flush();
      const text = dialog()?.querySelector(".intervention-account-impact")?.textContent ?? "";
      expect(text).toContain("ana@%");
      expect(text).toContain("3 view(s)");
      expect(text).toContain("2 sessão(ões)");
    });

    it("marca vários, menos a própria conta e superusuários, e a barra aparece", async () => {
      await open();
      expect(mark("dba")).toBeNull();
      expect(mark("root")).toBeNull();
      expect(bar().hidden).toBe(true);
      document.querySelector<HTMLInputElement>('input[name="access-select-all"]')?.click();
      expect(mark("ana")?.checked).toBe(true);
      expect(mark("bia")?.checked).toBe(true);
      expect(bar().hidden).toBe(false);
      expect(bar().textContent).toContain("2 usuários marcados");
      // quem o filtro esconde sai da marcação: nada roda em quem não está à vista
      document.querySelector<HTMLButtonElement>('[data-filter="access-state"] [data-state="active"]')?.click();
      expect(bar().textContent).toContain("1 usuário marcado");
      document.querySelector<HTMLButtonElement>('[data-filter="access-state"] [data-state-preset="all"]')?.click();
      expect(mark("bia")?.checked).toBe(false);
    });

    it("cada ação roda uma intervenção só, com quem ela muda", async () => {
      const { calls } = await open();
      document.querySelector<HTMLInputElement>('input[name="access-select-all"]')?.click();
      const sent = async (action: string) => {
        bulk(action).click();
        await flush();
        await flush();
        const last = previews(calls as never).at(-1);
        press("cancel");
        await flush();
        return last;
      };
      const all = [["ana", "%"], ["bia", "%"]];
      expect(await sent("drop")).toMatchObject({ intervention: "mysql.access.user.drop", params: { accounts: all } });
      expect(await sent("disable")).toMatchObject({ intervention: "mysql.access.user.disable_many", params: { accounts: [["ana", "%"]] } });
      expect(await sent("enable")).toMatchObject({ intervention: "mysql.access.user.enable_many", params: { accounts: [["bia", "%"]] } });
      expect(await sent("clear-expiry")).toMatchObject({ intervention: "mysql.access.user.password_expiry_clear_many", params: { accounts: all } });
      bulk("add-to-group").click();
      await flush();
      press("confirm");
      await flush();
      await flush();
      expect(previews(calls as never).at(-1)).toMatchObject({ intervention: "mysql.access.user.add_to_group_default_many", params: { group: "vendas", accounts: all } });
    });
  });

  it("a subaba escolhida continua depois de Atualizar", async () => {
    const { view } = setup({});
    await view.refresh();
    goGroups();
    await view.refresh();
    expect(tabBtn("groups").getAttribute("aria-selected")).toBe("true");
    expect(rows("group")).toHaveLength(1);
    view.reset();
    await view.refresh();
    expect(tabBtn("groups").getAttribute("aria-selected")).toBe("true");
  });

  it("Selecionar linha de usuário e de grupo abre a Inspeção com a matriz; trocar de subaba fecha", async () => {
    const { view, inspected } = setup({});
    await view.refresh();
    rows("user")[0]?.click();
    expect(document.querySelector('.inspection-mount [data-subject]')?.getAttribute("data-subject") ?? "").toContain("ana");
    goGroups();
    expect(inspected.at(-1)).toBeNull();
    expect(document.querySelector(".inspection-mount")).toBeNull();
    rows("group")[0]?.click();
    expect(document.querySelector('.inspection-mount [data-subject]')?.getAttribute("data-subject") ?? "").toContain("vendas");
    tabBtn("users").click();
    expect(inspected.at(-1)).toBeNull();
  });

  it("Criar grupo leva para a subaba Grupos e Criar usuário para Usuários", async () => {
    const { view } = setup({
      "interventions.preview": () => ({ ok: true, result: preview("SELECT 1") }),
      "interventions.run": () => ({
        ok: true,
        result: { status: "ok", result: "ok", entry: {}, steps: [{ sql: "SELECT 1", result: "ok", duration_ms: 1 }], duration_ms: 1 },
      }),
    });
    await view.refresh();
    click("create-group");
    (dialog()?.querySelector("input") as HTMLInputElement).value = "novo";
    press("confirm");
    await flush();
    press("confirm");
    await flush();
    await flush();
    expect(tabBtn("groups").getAttribute("aria-selected")).toBe("true");
    document.querySelector<HTMLElement>('.dialog [data-action="cancel"], .dialog [data-action="confirm"]')?.click();
    await flush();
    click("create-user");
    (dialog()?.querySelector("input") as HTMLInputElement).value = "carla";
    press("confirm");
    await flush();
    (dialog()?.querySelector("input") as HTMLInputElement).value = "S3gredo!";
    press("confirm");
    await flush();
    press("confirm");
    await flush();
    await flush();
    expect(tabBtn("users").getAttribute("aria-selected")).toBe("true");
  });

  describe("grupo já ativo no login do MySQL", () => {
    const my = roles({
      engine: "mysql",
      users: [role({ name: "ana", host: "%" })],
      groups: [role({ name: "vendas", host: "%", kind: "group", can_login: false })],
    });
    const open = async () => {
      const made = setup({
        "access.roles": async () => ({ ok: true, result: my }),
        "interventions.run": () => ({
          ok: true,
          result: { status: "ok", result: "ok", entry: {}, steps: [{ sql: "SELECT 1", result: "ok", duration_ms: 1 }], duration_ms: 1 },
        }),
      });
      await made.view.refresh();
      return { ...made, last: () => made.calls.filter(([c]) => c === "interventions.preview").at(-1)?.[1] };
    };
    const settle = async () => {
      for (let i = 0; i < 4; i++) await flush();
    };
    const pick = (name: string, value: string) => {
      (dialog()?.querySelector(`select[name="${name}"]`) as HTMLSelectElement).value = value;
    };
    const box = () => dialog()?.querySelector<HTMLInputElement>('input[name="default"]') as HTMLInputElement;

    it("criar o usuário e escolher o grupo em seguida já ativa o grupo", async () => {
      const { last } = await open();
      click("create-user");
      (dialog()?.querySelector('input[name="name"]') as HTMLInputElement).value = "carla";
      press("confirm");
      await settle();
      (dialog()?.querySelector("input") as HTMLInputElement).value = "S3gredo!";
      press("confirm");
      await settle();
      press("confirm");
      await vi.waitFor(() => {
        if (!box()) document.querySelector<HTMLElement>('.dialog [data-action="confirm"]')?.click();
        expect(box()).toBeTruthy();
      });
      expect(box().checked).toBe(true);
      pick("group", "vendas");
      press("confirm");
      await settle();
      expect(last()).toEqual({ id: 1, intervention: "mysql.access.group.add_member_default", params: { group: "vendas", user: "carla", host: "%" } });
    });

    it("pela Inspeção do usuário e pela do grupo a caixa também vem marcada; desmarcar só dá o grupo", async () => {
      const { last } = await open();
      rows("user")[0]?.click();
      click("add-to-group");
      await settle();
      expect(box().checked).toBe(true);
      pick("group", "vendas");
      press("confirm");
      await settle();
      expect(last()).toMatchObject({ intervention: "mysql.access.group.add_member_default", params: { group: "vendas", user: "ana", host: "%" } });
      press("cancel");
      await settle();
      goGroups();
      rows("group")[0]?.click();
      click("add-member");
      await settle();
      expect(box().checked).toBe(true);
      pick("user", dialog()?.querySelector<HTMLOptionElement>("option")?.value ?? "");
      press("confirm");
      await settle();
      expect(last()).toMatchObject({ intervention: "mysql.access.group.add_member_default", params: { group: "vendas", user: "ana", host: "%" } });
      press("cancel");
      await settle();
      click("add-member");
      await settle();
      box().checked = false;
      pick("user", dialog()?.querySelector<HTMLOptionElement>("option")?.value ?? "");
      press("confirm");
      await settle();
      expect(last()).toMatchObject({ intervention: "mysql.access.group.add_member" });
    });

    it("a confirmação não mostra contagem de grupo que não foi lida", () => {
      const check = { engine: "mysql", supported: true, server: "MySQL 8.0", group: null, exists: null, members: null, owned_objects: null, privileges: null, blocked: false, reason: null, message: null };
      expect(groupCheckNote(check as never).textContent).toBe("");
      const unread = groupCheckNote({ ...check, group: "vendas" } as never).textContent;
      expect(unread).toContain("? membro(s)");
      expect(unread).toContain("? permissão(ões)");
    });

    it("no PostgreSQL o grupo já vale no login: não há caixa", async () => {
      const { view } = setup({});
      await view.refresh();
      rows("user")[1]?.click();
      click("add-to-group");
      await settle();
      expect(dialog()?.querySelector('select[name="group"]')).not.toBeNull();
      expect(box()).toBeNull();
    });
  });

  it("divide o rótulo usuário@host do MySQL", () => {
    expect(splitLabel("ana@%")).toEqual({ name: "ana", host: "%" });
    expect(splitLabel("ana")).toEqual({ name: "ana", host: "" });
  });
});
