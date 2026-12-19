import { afterEach, describe, expect, it, vi } from "vitest";
import type { AccessRole, AccessRolesResult, InterventionPreview, UsersResult } from "../bridge/commands";
import type { InspectionItem } from "../components/inspection";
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

  it("A subaba escolhida continua depois de Atualizar", async () => {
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

  it("divide o rótulo usuário@host do MySQL", () => {
    expect(splitLabel("ana@%")).toEqual({ name: "ana", host: "%" });
    expect(splitLabel("ana")).toEqual({ name: "ana", host: "" });
  });
});
