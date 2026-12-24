import { readFileSync } from "node:fs";
import { join } from "node:path";
import { afterEach, describe, expect, it } from "vitest";
import type {
  AccessRolesResult,
  GrantObject,
  GrantsResult,
  InterventionPreview,
  ReconcilePlan,
} from "../bridge/commands";
import { setLanguage } from "../i18n";
import { diagnosticsResult } from "../test/fixtures";
import { expectOnlyLanguageTexts, fakeClient, type Handler } from "../test/helpers";
import {
  actionCovers,
  cellOf,
  createAccessMatrix,
  exportTable,
  grantSteps,
  levelsFor,
  adminOptions,
  grantablePrivileges,
  modelPrivileges,
  permissionColumns,
  selectedActions,
  type AccessMatrixSubject,
} from "./access-matrix";

const record = { ...diagnosticsResult().connection, safe_mode: false };
const subject: AccessMatrixSubject = { name: "ana", kind: "user" };
const group: AccessMatrixSubject = { name: "leitores", kind: "group" };

function pick<T extends Element>(selector: string, root: ParentNode = document): T {
  const found = root.querySelector<T>(selector);
  if (!found) throw new Error(`não achei ${selector}`);
  return found;
}
function at<T>(list: T[], index: number): T {
  const found = list[index];
  if (found === undefined) throw new Error(`sem item ${index}`);
  return found;
}

const flush = () => new Promise((resolve) => setTimeout(resolve, 0));
const press = (selector: string) => document.querySelector<HTMLElement>(selector)?.click();

afterEach(() => {
  document.body.replaceChildren();
  setLanguage("pt");
});

function source(origin: "direct" | "inherited", via: string[] = [], active = true) {
  return { origin, via, grantable: false, grantor: "postgres", active, level: "" };
}

function object(change: Partial<GrantObject> & Pick<GrantObject, "name">): GrantObject {
  return {
    kind: "table",
    database: "shop",
    schema: "public",
    owner: "postgres",
    relkind: "r",
    columns: [],
    privileges: [],
    ...change,
  };
}

function grants(change: Partial<GrantsResult> = {}): GrantsResult {
  const objects = [
    object({
      name: "orders",
      privileges: [
        { privilege: "SELECT", effective: true, sources: [source("inherited", ["leitores"])] },
        { privilege: "INSERT", effective: true, sources: [source("direct")] },
      ],
    }),
    object({ name: "items", privileges: [{ privilege: "SELECT", effective: true, sources: [source("direct")] }] }),
    object({
      name: "logs",
      schema: "audit",
      privileges: [{ privilege: "SELECT", effective: false, sources: [source("inherited", ["g1"], false)] }],
    }),
  ];
  return {
    engine: "postgresql",
    subject: { name: "ana", host: "", kind: "user", inherit: true, superuser: false, login: true, locked: null },
    memberships: [],
    objects,
    default_privileges: [],
    total_objects: objects.length,
    returned: objects.length,
    omitted: 0,
    limit: 1000,
    offset: 0,
    filters: { database: null, schema: null, table: null },
    warnings: [],
    grants_sql: [],
    ...change,
  };
}

function preview(id: string): InterventionPreview {
  return {
    connection: record,
    intervention: {
      id,
      engine: "postgresql",
      title: { pt: "Conceder", en: "Grant" },
      description: { pt: "d", en: "d" },
      effect: { pt: "e", en: "e" },
      sql_template: "",
      params: [],
      docs: [],
      session_param: null,
      applies: null,
    },
    sql: `-- ${id}`,
    safe_mode: false,
    blocked: false,
  };
}

const runOk = {
  ok: true,
  result: {
    status: "ok",
    result: "ok",
    entry: { id: 1, executed_at: "", connection_id: 1, connection_name: "c", intervention_id: "x", sql: "", status: "ok", result: "ok" },
    steps: [],
    duration_ms: 1,
  },
};

function setup(handlers: Record<string, Handler> = {}, who = subject, engine: "postgresql" | "mysql" = "postgresql") {
  const changes: number[] = [];
  const inspected: string[] = [];
  const bridge = fakeClient({
    "access.grants": () => ({ ok: true, result: grants({ engine }) }),
    "access.roles": () => ({ ok: true, result: roles() }),
    "interventions.preview": (p: unknown) => ({ ok: true, result: preview((p as { intervention: string }).intervention) }),
    "interventions.run": () => runOk,
    "report.save_table": () => ({ ok: true, result: { path: "/tmp/x.csv", cancelled: false } }),
    ...handlers,
  } as never);
  const matrix = createAccessMatrix(bridge.client, {
    connection: record,
    subject: who,
    engine,
    inspect: (build) => {
      if (build) inspected.push(build().title);
    },
    onChange: () => changes.push(1),
  });
  document.body.append(matrix.root);
  return { matrix, ...bridge, changes, inspected };
}

function roles(): AccessRolesResult {
  const role = (name: string, members: string[] = []) => ({
    name,
    host: "",
    kind: "user" as const,
    can_login: true,
    inactive: false,
    superuser: false,
    system: false,
    password: { has_password: true, expires_at: null, expired: false } as never,
    groups: [],
    members,
  });
  return {
    engine: "postgresql",
    readable: true,
    groups_available: true,
    users: [role("ana"), { ...role("bob"), inactive: true }],
    groups: [{ ...role("leitores", ["ana", "bob"]), kind: "group" }],
    warnings: [],
  };
}

describe("Matriz objeto x permissão com a origem", () => {
  it("monta as colunas de permissão e distingue direta, herdada e herança desligada", async () => {
    const { matrix } = setup();
    await matrix.refresh();
    const columns = [...document.querySelectorAll(".am-table thead th")].map((th) => th.textContent);
    expect(columns).toEqual(["Tipo", "Objeto", "SELECT", "INSERT", "GRANT OPTION"]);
    const row = (name: string) => [...document.querySelectorAll<HTMLElement>(".am-row")].find((r) => r.querySelector(".am-object")?.textContent?.endsWith(name)) ?? document.body;
    const orders = row("orders").querySelectorAll<HTMLElement>(".am-cell");
    expect(orders[0]?.dataset.origin).toBe("inherited");
    expect(orders[0]?.title).toBe("Herdada de leitores");
    expect(orders[1]?.dataset.origin).toBe("direct");
    expect(row("items").querySelectorAll<HTMLElement>(".am-cell")[0]?.dataset.origin).toBe("direct");
    expect(row("logs").querySelectorAll<HTMLElement>(".am-cell")[0]?.dataset.origin).toBe("inactive");
  });

  it("a cadeia aparece inteira e vai para a Inspeção ao clicar na linha", async () => {
    const cadeia = grants({
      objects: [object({ name: "t", privileges: [{ privilege: "SELECT", effective: true, sources: [source("inherited", ["a", "b"])] }] })],
    });
    const { matrix, inspected } = setup({ "access.grants": () => ({ ok: true, result: cadeia }) });
    await matrix.refresh();
    expect(document.querySelector<HTMLElement>(".am-cell")?.title).toBe("Herdada de a > b");
    press(".am-row");
    expect(inspected).toEqual(["public.t"]);
  });

  it("filtra por banco, schema e tabela sem nova leitura", async () => {
    const { matrix, calls } = setup();
    await matrix.refresh();
    const rows = () => document.querySelectorAll(".am-row").length;
    expect(rows()).toBe(3);
    const schema = pick<HTMLSelectElement>('[name="am-schema"]');
    schema.value = "audit";
    schema.dispatchEvent(new Event("change"));
    expect(rows()).toBe(1);
    schema.value = "";
    schema.dispatchEvent(new Event("change"));
    const table = pick<HTMLInputElement>('[name="am-table"]');
    table.value = "ORD";
    table.dispatchEvent(new Event("input"));
    expect(rows()).toBe(1);
    const database = pick<HTMLSelectElement>('[name="am-database"]');
    database.value = "outro";
    expect(calls.filter(([c]) => c === "access.grants")).toHaveLength(1);
  });

  it("cellOf escolhe a direta antes da herdada", () => {
    expect(cellOf({ privilege: "SELECT", effective: true, sources: [source("inherited", ["g"]), source("direct")] })?.origin).toBe("direct");
    expect(cellOf(undefined)).toBeNull();
  });

  it("permissionColumns segue a ordem fixa", () => {
    expect(permissionColumns(grants().objects)).toEqual(["SELECT", "INSERT"]);
  });
});

describe("Conceder e revogar pelas intervenções com modelos", () => {
  it("expande o modelo em privs", () => {
    expect(modelPrivileges("postgresql", "read_write", "table")).toEqual(["SELECT", "INSERT", "UPDATE", "DELETE"]);
    expect(modelPrivileges("mysql", "all", "database")).toEqual(["ALL PRIVILEGES"]);
  });

  it("no PostgreSQL todas as tabelas leva sequências e roda `default` uma vez por dono", () => {
    const steps = grantSteps({ engine: "postgresql", action: "grant", level: "all_tables", model: "read", subject, schema: "public", defaults: true, owners: ["dono1", "dono2"] });
    expect(steps.map((s) => s.intervention)).toEqual([
      "postgresql.access.grant_all_tables",
      "postgresql.access.grant_default",
      "postgresql.access.grant_default",
    ]);
    expect(steps[0]?.params).toEqual({ schema: "public", privs: "SELECT", seq_privs: "SELECT", grantee: "ana" });
    expect(steps.slice(1).map((s) => s.params.owner)).toEqual(["dono1", "dono2"]);
  });

  it("sem a opção de padrão não roda `default`; revogar usa revoke_*", () => {
    const steps = grantSteps({ engine: "postgresql", action: "revoke", level: "schema", model: "all", subject, schema: "s", defaults: false, owners: ["x"] });
    expect(steps.map((s) => s.intervention)).toEqual(["postgresql.access.revoke_schema"]);
  });

  it("MySQL usa user e host e não tem schema", () => {
    const steps = grantSteps({ engine: "mysql", action: "grant", level: "table", model: "read", subject: { name: "ana", host: "%", kind: "user" }, database: "shop", table: "orders" });
    expect(steps).toEqual([
      { intervention: "mysql.access.grant_table", params: { database: "shop", privs: "SELECT,SHOW VIEW", user: "ana", host: "%", table: "orders" } },
    ]);
  });

  it("o diálogo vem com o padrão ligado e roda as intervenções em ordem", async () => {
    const { matrix, calls, changes } = setup();
    await matrix.refresh();
    press('[data-action="am-grant"]');
    const dialog = pick<HTMLElement>(".dialog");
    expect([...dialog.querySelectorAll<HTMLOptionElement>('[name="am-model"] option')].map((o) => o.textContent)).toEqual(["Leitura", "Leitura e escrita", "Todas"]);
    const level = pick<HTMLSelectElement>('[name="am-level"]', dialog);
    level.value = "all_tables";
    level.dispatchEvent(new Event("change"));
    expect(dialog.querySelector<HTMLInputElement>('[name="am-defaults"]')?.checked).toBe(true);
    pick<HTMLInputElement>('[name="am-sch"]', dialog).value = "public";
    pick<HTMLInputElement>('[name="am-sch"]', dialog).dispatchEvent(new Event("input"));
    const owners = [...dialog.querySelectorAll<HTMLInputElement>(".am-owner input")].map((b) => b.value);
    expect(owners.length).toBeGreaterThan(0);
    press('.dialog [data-action="confirm"]');
    await flush();
    expect(calls.filter(([c]) => c === "interventions.preview")).toHaveLength(1);
    press('.dialog [data-action="confirm"]'); // confirma o comando exato
    await flush();
    await flush();
    const dialogs = [...document.querySelectorAll<HTMLElement>(".dialog [data-action=confirm]")];
    for (const d of dialogs) d.click();
    for (let i = 0; i < 12; i++) {
      await flush();
      for (const d of document.querySelectorAll<HTMLElement>(".dialog [data-action=confirm]")) d.click();
    }
    const ran = calls.filter(([c]) => c === "interventions.run").map(([, p]) => (p as { intervention: string }).intervention);
    expect(ran[0]).toBe("postgresql.access.grant_all_tables");
    expect(ran.slice(1).every((id) => id === "postgresql.access.grant_default")).toBe(true);
    expect(ran).toHaveLength(1 + owners.length);
    expect(changes.length).toBe(1);
  });

  it("no MySQL não há schema nem opção de padrão", async () => {
    const { matrix } = setup({}, { name: "ana", host: "%", kind: "user" }, "mysql");
    await matrix.refresh();
    press('[data-action="am-grant"]');
    const dialog = pick<HTMLElement>(".dialog");
    expect([...dialog.querySelectorAll<HTMLOptionElement>('[name="am-level"] option')].map((o) => o.value)).toEqual(["database", "table"]);
    expect(dialog.querySelector<HTMLElement>(".am-defaults")?.hidden).toBe(true);
  });
});

describe("Reconciliar (PostgreSQL)", () => {
  const plan: ReconcilePlan = {
    engine: "postgresql",
    applicable: true,
    items: [
      { kind: "missing_grant", object: "public.orders", type: "table", owner: "dono1", missing: ["SELECT"] },
      { kind: "missing_default", object: "public", type: "schema", owner: "dono1", missing: ["SELECT"] },
      { kind: "missing_grant", object: "audit.logs", type: "table", owner: "dono2", missing: ["SELECT"] },
    ],
    actions: [
      { intervention: "postgresql.access.grant_all_tables", params: { schema: "public", privs: "SELECT", seq_privs: "SELECT", grantee: "leitores" }, summary: "a" },
      { intervention: "postgresql.access.grant_default", params: { owner: "dono1", schema: "public", privs: "SELECT", seq_privs: "SELECT", grantee: "leitores" }, summary: "b" },
      { intervention: "postgresql.access.grant_table", params: { schema: "audit", table: "logs", privs: "SELECT", grantee: "leitores" }, summary: "c" },
    ],
    warnings: [],
    group: "leitores",
    schema: null,
    model: "read",
    explanation: {},
  };

  it("A visão fica em faixas: vista com Atualizar, ações, filtros e exportação depois da tabela", async () => {
    const { matrix } = setup({}, group);
    await matrix.refresh();
    const bands = [...pick(".am-section-current", matrix.root).children].map((node) => node.className);
    expect(bands[1]).toBe("am-toolbar");
    expect(bands[2]).toBe("am-filters");
    expect(bands.at(-1)).toBe("am-export");
    expect(matrix.root.querySelector(".am-tabs [data-action='am-tab-permissions']")).not.toBeNull();
    expect(matrix.root.querySelector(".am-toolbar [data-action='am-refresh']")).not.toBeNull();
    expect([...matrix.root.querySelectorAll(".am-actions [data-action]")].map((b) => (b as HTMLElement).dataset.action)).toEqual(["am-grant", "am-revoke", "am-reconcile", "am-clone"]);
    expect([...matrix.root.querySelectorAll(".am-export [data-action]")].map((b) => (b as HTMLElement).dataset.action)).toEqual(["am-export-csv", "am-export-xlsx"]);
  });

  it("some no MySQL", async () => {
    const { matrix } = setup({}, group, "mysql");
    await matrix.refresh();
    expect(document.querySelector<HTMLElement>('[data-action="am-reconcile"]')?.hidden).toBe(true);
  });

  it("casa ações com itens e descarta a ação cujos itens foram todos desmarcados", () => {
    expect(actionCovers(at(plan.actions, 0), at(plan.items, 0))).toBe(true);
    expect(actionCovers(at(plan.actions, 0), at(plan.items, 1))).toBe(false);
    expect(actionCovers(at(plan.actions, 1), at(plan.items, 1))).toBe(true);
    expect(actionCovers(at(plan.actions, 2), at(plan.items, 2))).toBe(true);
    expect(selectedActions(plan, new Set([2])).map((a) => a.intervention)).toEqual([
      "postgresql.access.grant_all_tables",
      "postgresql.access.grant_default",
    ]);
    expect(selectedActions(plan, new Set())).toHaveLength(3);
  });

  it("lista os itens, deixa desmarcar e roda as ações marcadas em ordem", async () => {
    const { matrix, calls } = setup({ "access.reconcile_plan": () => ({ ok: true, result: plan }) }, group);
    await matrix.refresh();
    press('[data-action="am-reconcile"]');
    press('.dialog [data-action="confirm"]');
    await flush();
    expect(calls.find(([c]) => c === "access.reconcile_plan")?.[1]).toEqual({ id: record.id, group: "leitores", model: "read" });
    const items = document.querySelectorAll<HTMLInputElement>(".am-reconcile-item input");
    expect(items).toHaveLength(3);
    const third = at([...items], 2);
    third.checked = false;
    third.dispatchEvent(new Event("change"));
    press('.dialog [data-action="confirm"]');
    for (let i = 0; i < 12; i++) {
      await flush();
      for (const d of document.querySelectorAll<HTMLElement>(".dialog [data-action=confirm]")) d.click();
    }
    const ran = calls.filter(([c]) => c === "interventions.run").map(([, p]) => (p as { intervention: string }).intervention);
    expect(ran).toEqual(["postgresql.access.grant_all_tables", "postgresql.access.grant_default"]);
  });

  it("sem itens avisa que nada falta e não roda nada", async () => {
    const { matrix, calls } = setup({ "access.reconcile_plan": () => ({ ok: true, result: { ...plan, items: [], actions: [] } }) }, group);
    await matrix.refresh();
    press('[data-action="am-reconcile"]');
    press('.dialog [data-action="confirm"]');
    await flush();
    expect(document.querySelector(".dialog")?.textContent).toContain("Nenhum objeto está sem a permissão esperada.");
    expect(calls.some(([c]) => c === "interventions.run")).toBe(false);
  });
});

describe("Membros do grupo e exportação", () => {
  it("só o grupo tem a aba Membros, com membros e permissões próprias", async () => {
    const user = setup();
    await user.matrix.refresh();
    expect(document.querySelector<HTMLElement>('[data-action="am-tab-members"]')?.hidden).toBe(true);
    document.body.replaceChildren();
    const { matrix } = setup({}, group);
    await matrix.refresh();
    press('[data-action="am-tab-members"]');
    expect([...document.querySelectorAll(".am-member td:first-child")].map((td) => td.textContent)).toEqual(["ana", "bob"]);
    expect(document.querySelector(".am-members")?.textContent).toContain("Inativo");
    expect(document.querySelector(".am-group-perms")?.textContent).toContain("orders");
  });

  it("exporta CSV e xlsx pelo report.save_table com a origem por extenso", async () => {
    const { matrix, calls } = setup();
    await matrix.refresh();
    press('[data-action="am-export-csv"]');
    await flush();
    press('[data-action="am-export-xlsx"]');
    await flush();
    const saves = calls.filter(([c]) => c === "report.save_table").map(([, p]) => p as { format: string; headers: string[]; rows: string[][]; filename: string });
    expect(saves.map((s) => s.format)).toEqual(["csv", "xlsx"]);
    expect(saves[0]?.headers).toEqual(["Tipo", "Banco", "Schema", "Objeto", "Dono", "SELECT", "INSERT", "GRANT OPTION"]);
    expect(saves[0]?.rows[0]).toEqual(["table", "shop", "public", "orders", "postgres", "Herdada de leitores", "Direta", ""]);
    expect(saves[0]?.filename).toMatch(/_permissoes_ana_\d{4}-\d{2}-\d{2}$/);
  });

  it("exportTable deixa vazio o que o objeto não tem", () => {
    const { rows } = exportTable(grants().objects, ["SELECT", "INSERT"]);
    expect(rows[1]).toEqual(["table", "shop", "public", "items", "postgres", "Direta", "", ""]);
  });
});

describe("Permissões claras", () => {
  it("Duas áreas com título, cada uma com os botões certos", async () => {
    const { matrix } = setup({}, group);
    await matrix.refresh();
    const areas = [...matrix.root.children] as HTMLElement[];
    expect(areas.map((a) => a.querySelector(".am-section-title")?.textContent)).toEqual(["Alterar permissões", "Permissões atuais"]);
    const [change, current] = areas as [HTMLElement, HTMLElement];
    expect(change.textContent).toContain("Cada ação mostra o comando exato antes de aplicar.");
    const actions = (area: HTMLElement) => [...area.querySelectorAll<HTMLElement>("[data-action]")].map((b) => b.dataset.action);
    expect(actions(change)).toEqual(["am-grant", "am-revoke", "am-reconcile", "am-clone"]);
    expect(actions(current)).toEqual(["am-tab-permissions", "am-tab-members", "am-refresh", "retry-loading", "am-export-csv", "am-export-xlsx"]);
    expect(current.querySelector(".am-filters")).not.toBeNull();
    expect(current.querySelector(".am-table")).not.toBeNull();
    press('[data-action="am-tab-members"]');
    expect(actions(change)).toEqual(["am-grant", "am-revoke", "am-reconcile", "am-clone"]);
    setLanguage("en");
    expect(areas.map((a) => a.querySelector(".am-section-title")?.textContent)).toEqual(["Change permissions", "Current permissions"]);
    expect(change.textContent).toContain("Each action shows the exact command before applying.");
  });

  it("A regra de CSS faz o atributo hidden valer dentro do diálogo", () => {
    const css = readFileSync(join(__dirname, "../styles/access-matrix.css"), "utf8");
    expect(css).toMatch(/\.am-dialog \.am-field\[hidden\][^{]*\{\s*display:\s*none;?\s*\}/);
    expect(css).toMatch(/\.am-dialog \.am-defaults\[hidden\]/);
  });

  it("No MySQL só aparece Banco (schema), preenchido, em todos os níveis", async () => {
    const { matrix } = setup({}, { name: "ana", host: "%", kind: "user" }, "mysql");
    await matrix.refresh();
    press('[data-action="am-grant"]');
    const dialog = pick<HTMLElement>(".dialog");
    const level = pick<HTMLSelectElement>('[name="am-level"]', dialog);
    const rowOf = (name: string) => pick<HTMLElement>(`[name="${name}"]`, dialog).closest<HTMLElement>(".am-field") as HTMLElement;
    expect(rowOf("am-db").querySelector(".field-label")?.textContent).toBe("Banco (schema)");
    expect(rowOf("am-db").textContent).toContain("No MySQL, banco e schema são a mesma coisa.");
    for (const value of ["database", "table"]) {
      level.value = value;
      level.dispatchEvent(new Event("change"));
      expect(rowOf("am-db").hidden).toBe(false);
      expect(rowOf("am-sch").hidden).toBe(true);
      expect(pick<HTMLInputElement>('[name="am-db"]', dialog).value).toBe(record.database);
    }
    expect(rowOf("am-tbl").hidden).toBe(false);
  });

  it("MySQL usa o banco do filtro e manda `database` na intervenção", () => {
    const [step] = grantSteps({ engine: "mysql", action: "grant", level: "database", model: "read", subject: { name: "ana", host: "%", kind: "user" }, database: "shop" });
    expect(step?.params).toMatchObject({ database: "shop", user: "ana", host: "%" });
  });

  it("No PostgreSQL Banco e Schema seguem separados", async () => {
    const { matrix } = setup();
    await matrix.refresh();
    press('[data-action="am-grant"]');
    const dialog = pick<HTMLElement>(".dialog");
    const level = pick<HTMLSelectElement>('[name="am-level"]', dialog);
    const rowOf = (name: string) => pick<HTMLElement>(`[name="${name}"]`, dialog).closest<HTMLElement>(".am-field") as HTMLElement;
    expect(rowOf("am-db").querySelector(".field-label")?.textContent).toBe("Banco");
    level.value = "database";
    level.dispatchEvent(new Event("change"));
    expect([rowOf("am-db").hidden, rowOf("am-sch").hidden, rowOf("am-tbl").hidden]).toEqual([false, true, true]);
    level.value = "table";
    level.dispatchEvent(new Event("change"));
    expect([rowOf("am-db").hidden, rowOf("am-sch").hidden, rowOf("am-tbl").hidden]).toEqual([true, false, false]);
    level.value = "schema";
    level.dispatchEvent(new Event("change"));
    expect([rowOf("am-db").hidden, rowOf("am-sch").hidden, rowOf("am-tbl").hidden]).toEqual([true, false, true]);
  });
});

describe("Estado preservado e textos em PT e EN", () => {
  it("atualizar mantém filtros e linha selecionada", async () => {
    const { matrix } = setup();
    await matrix.refresh();
    const table = pick<HTMLInputElement>('[name="am-table"]');
    table.value = "items";
    table.dispatchEvent(new Event("input"));
    press(".am-row");
    await matrix.refresh();
    expect(document.querySelectorAll(".am-row")).toHaveLength(1);
    expect(document.querySelector(".am-row")?.classList.contains("row-selected")).toBe(true);
    expect(document.querySelector<HTMLInputElement>('[name="am-table"]')?.value).toBe("items");
  });

  it("troca de idioma sem misturar textos", async () => {
    const { matrix } = setup({}, group);
    await matrix.refresh();
    expectOnlyLanguageTexts(matrix.root);
    setLanguage("en");
    expect(matrix.root.textContent).toContain("Grant");
    expect(document.querySelector<HTMLElement>(".am-cell")?.title).toBe("Inherited from leitores");
    press('[data-action="am-tab-members"]');
    expect(matrix.root.textContent).toContain("Members (2)");
    expectOnlyLanguageTexts(matrix.root);
  });
});

describe("GRANT OPTION e SUPER entre administradores", () => {
  const mysqlSubject = { name: "ana", host: "%", kind: "user" } as const;

  it("só oferece as opções quando a conexão e o escolhido são administradores", () => {
    expect(adminOptions({ superuser: true }, true, "postgresql")).toBe(true);
    expect(adminOptions({ superuser: true }, false, "postgresql")).toBe(false);
    expect(adminOptions({ superuser: false }, true, "postgresql")).toBe(false);
    expect(adminOptions({ super: true }, true, "mysql")).toBe(true);
    expect(adminOptions(undefined, true, "mysql")).toBe(false);
  });

  it("conceder com a opção liga with_option; revogar só a opção usa option_only (PG) ou GRANT OPTION (MySQL)", () => {
    const grant = grantSteps({ engine: "postgresql", action: "grant", level: "schema", model: "read", subject, schema: "s", option: true });
    expect(grant[0]?.params).toMatchObject({ with_option: true });
    const revoke = grantSteps({ engine: "postgresql", action: "revoke", level: "schema", model: "read", subject, schema: "s", option: true });
    expect(revoke[0]?.params).toMatchObject({ option_only: true, privs: "USAGE" });
    const my = grantSteps({ engine: "mysql", action: "revoke", level: "database", model: "read", subject: mysqlSubject, database: "d", option: true });
    expect(my[0]?.params).toMatchObject({ privs: "GRANT OPTION" });
    const off = grantSteps({ engine: "postgresql", action: "grant", level: "schema", model: "read", subject, schema: "s" });
    expect(off[0]?.params).not.toHaveProperty("with_option");
  });

  it("o nível global do MySQL só existe para administradores e leva SUPER", () => {
    expect(levelsFor("mysql")).toEqual(["database", "table"]);
    expect(levelsFor("mysql", true)).toEqual(["global", "database", "table"]);
    expect(levelsFor("postgresql", true)).toEqual(["database", "schema", "table", "all_tables"]);
    const steps = grantSteps({ engine: "mysql", action: "grant", level: "global", model: "admin", subject: mysqlSubject, option: true });
    expect(steps).toEqual([{ intervention: "mysql.access.grant_global", params: { privs: "SUPER", user: "ana", host: "%", with_option: true } }]);
  });
});

describe("revogar o nível global e a origem das células", () => {
  it("revoga uma a uma as permissões globais escolhidas, para usuário comum também", () => {
    const steps = grantSteps({ engine: "mysql", action: "revoke", level: "global", model: "all", subject: { name: "zabbix", host: "%", kind: "user" }, globalPrivs: ["SELECT", "PROCESS"] });
    expect(steps).toEqual([{ intervention: "mysql.access.revoke_global", params: { privs: "SELECT,PROCESS", user: "zabbix", host: "%" } }]);
    expect(levelsFor("mysql", true)).toContain("global");
  });

  it("permissão guardada no global aparece nos bancos como 'coberta', não como direta do objeto", () => {
    const fromGlobal = { privilege: "PROCESS", effective: true, sources: [{ origin: "direct" as const, via: [], grantable: false, grantor: "", active: true, level: "global" }] };
    expect(cellOf(fromGlobal, "database")?.origin).toBe("covered");
    expect(cellOf(fromGlobal, "global")?.origin).toBe("direct");
    const both = { ...fromGlobal, sources: [...fromGlobal.sources, { origin: "direct" as const, via: [], grantable: false, grantor: "", active: true, level: "database" }] };
    expect(cellOf(both, "database")?.origin).toBe("direct");
  });
});

describe("GRANT OPTION na tabela", () => {
  it("lista as permissões que o objeto pode repassar e ignora as de nível acima", () => {
    const src = (level: string, grantable: boolean) => ({ origin: "direct" as const, via: [], grantable, grantor: "", active: true, level });
    const obj = {
      kind: "database", database: "d", schema: "d", name: "d", owner: "", relkind: "", columns: [],
      privileges: [
        { privilege: "SELECT", effective: true, sources: [src("database", true)] },
        { privilege: "INSERT", effective: true, sources: [src("database", false)] },
        { privilege: "PROCESS", effective: true, sources: [src("global", true)] },
      ],
    } as unknown as GrantObject;
    expect(grantablePrivileges(obj)).toEqual(["SELECT"]);
  });
});

describe("várias tabelas de uma vez", () => {
  const names = { database: "shop", schemas: [{ name: "public", tables: ["items", "orders", "users"] }, { name: "rh", tables: ["folha"] }] };
  const namesOk = () => ({ ok: true, result: { connection: record, read_at: "", names } });
  const boxOf = (key: string) => pick<HTMLInputElement>(`[data-key="${key}"]`);
  const openTree = (schema: string) => press(`[data-node="s:${schema}"]`);
  const runParams = (calls: [string, unknown][]) => calls.filter(([c]) => c === "interventions.run").map(([, p]) => p as { intervention: string; params: Record<string, unknown> });

  it("a árvore mostra todos os schemas, e a caixa do schema marca as tabelas dele", async () => {
    const { matrix, calls } = setup({ "schema.names": namesOk });
    await matrix.refresh();
    press('[data-action="am-grant"]');
    await flush();
    expect(pick<HTMLSelectElement>('[name="am-level"]').value).toBe("table");
    // o usuário não tem nada em `rh`, e mesmo assim o schema aparece
    expect([...document.querySelectorAll('.am-tree [data-node^="s:"]')].map((n) => (n as HTMLElement).dataset.node)).toEqual(["s:public", "s:rh"]);
    pick<HTMLInputElement>('.am-tree [aria-label="Marcar tudo em public"]').click();
    expect(pick<HTMLElement>(".am-whole-hint").textContent).toContain("public");
    openTree("rh");
    boxOf("rh.folha").click();
    press('.dialog [data-action="confirm"]');
    for (let i = 0; i < 6; i++) {
      await flush();
      press('.dialog [data-action="confirm"]');
    }
    const ran = runParams(calls as never);
    expect(ran).toHaveLength(1);
    expect(ran[0]?.intervention).toBe("postgresql.access.grant_tables");
    expect(ran[0]?.params).toEqual({
      tables: [["public", "items"], ["public", "orders"], ["public", "users"], ["rh", "folha"]],
      privs: "SELECT",
      with_usage: true,
      grantee: "ana",
    });
  });

  it("sem nada marcado nem digitado o diálogo não segue; Enter na busca não envia", async () => {
    const { matrix, calls } = setup({ "schema.names": namesOk });
    await matrix.refresh();
    press('[data-action="am-grant"]');
    await flush();
    press('.dialog [data-action="confirm"]');
    await flush();
    expect(document.querySelector(".am-table-picker")).not.toBeNull();
    const enter = new KeyboardEvent("keydown", { key: "Enter", cancelable: true });
    pick<HTMLInputElement>(".table-tree-search").dispatchEvent(enter);
    expect(enter.defaultPrevented).toBe(true);
    expect(calls.some(([c]) => c === "interventions.preview")).toBe(false);
  });

  it("a tabela escolhida na matriz começa marcada, e desmarcá-la a tira do pedido", async () => {
    const { matrix, calls } = setup({ "schema.names": namesOk });
    await matrix.refresh();
    press(".am-row");
    press('[data-action="am-grant"]');
    await flush();
    openTree("public");
    expect(boxOf("public.orders").checked).toBe(true);
    boxOf("public.orders").click();
    press('.dialog [data-action="confirm"]');
    await flush();
    expect(calls.some(([c]) => c === "interventions.preview")).toBe(false);
  });

  it("revogar só oferece as tabelas com permissão guardada nelas", async () => {
    const { matrix } = setup({ "schema.names": namesOk });
    await matrix.refresh();
    press('[data-action="am-revoke"]');
    await flush();
    openTree("public");
    // orders tem INSERT direto e items SELECT direto; audit.logs é só herdada
    expect([...document.querySelectorAll<HTMLElement>(".am-tree [data-key]")].map((n) => n.dataset.key)).toEqual(["public.items", "public.orders"]);
    expect(document.querySelector('[data-node="s:audit"]')).toBeNull();
    expect(pick<HTMLElement>(".am-usage").hidden).toBe(true);
  });

  it("se os nomes não puderem ser lidos, dá para digitar", async () => {
    const { matrix, calls } = setup({ "schema.names": () => ({ ok: false, error: { code: "x", message: "sem rede" } }) });
    await matrix.refresh();
    press('[data-action="am-grant"]');
    await flush();
    expect(pick<HTMLElement>(".am-tree-error").textContent).toContain("sem rede");
    expect(pick<HTMLDetailsElement>(".am-manual").open).toBe(true);
    pick<HTMLInputElement>('[name="am-sch"]').value = "public";
    pick<HTMLInputElement>('[name="am-tbl"]').value = "v_total";
    press('.dialog [data-action="confirm"]');
    await flush();
    expect((calls.find(([c]) => c === "interventions.preview")?.[1] as { intervention: string }).intervention).toBe("postgresql.access.grant_table");
  });

  it("MySQL manda banco e tabela, sem USAGE", () => {
    const steps = grantSteps({ engine: "mysql", action: "grant", level: "table", model: "read", subject: { name: "ana", host: "%", kind: "user" }, tables: [["shop", "orders"], ["crm", "leads"]], usage: true });
    expect(steps).toEqual([{ intervention: "mysql.access.grant_tables", params: { tables: [["shop", "orders"], ["crm", "leads"]], privs: "SELECT,SHOW VIEW", user: "ana", host: "%" } }]);
  });
});
