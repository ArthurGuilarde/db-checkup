import { afterEach, describe, expect, it } from "vitest";
import type { AccessRole, AccessRolesResult, ClonePlan, InterventionPreview } from "../bridge/commands";
import { setLanguage } from "../i18n";
import { diagnosticsResult } from "../test/fixtures";
import { fakeClient, type Handler } from "../test/helpers";
import { cloneTargets, planSql, stepParams, warningText } from "./access-clone";
import { createAccessMatrix, type AccessMatrixSubject } from "./access-matrix";

const record = { ...diagnosticsResult().connection, safe_mode: false };
const flush = () => new Promise((resolve) => setTimeout(resolve, 0));
const press = (selector: string) => document.querySelector<HTMLElement>(selector)?.click();

afterEach(() => {
  document.body.replaceChildren();
  setLanguage("pt");
});

function role(name: string, change: Partial<AccessRole> = {}): AccessRole {
  return {
    name,
    host: "",
    kind: "user",
    can_login: true,
    inactive: false,
    superuser: false,
    system: false,
    password: { has_password: true, expires_at: null, expired: false } as never,
    groups: [],
    members: [],
    ...change,
  };
}

function roles(engine: "postgresql" | "mysql" = "postgresql"): AccessRolesResult {
  const host = engine === "mysql" ? "%" : "";
  return {
    engine,
    readable: true,
    groups_available: true,
    users: [role("ana", { host }), role("bob", { host }), role("carla", { host: engine === "mysql" ? "10.0.0.1" : "" })],
    groups: [role("leitores", { host, kind: "group" }), role("pg_monitor", { host, kind: "group", system: true })],
    warnings: [],
  } as AccessRolesResult;
}

const plan: ClonePlan = {
  engine: "postgresql",
  source: "ana",
  target: "bob",
  items: [
    { kind: "join", type: "group", object: "leitores", owner: "", privileges: [], action: 0 },
    { kind: "grant", type: "table", object: "public.orders", owner: "", privileges: ["SELECT", "INSERT"], action: 1 },
    { kind: "revoke", type: "schema", object: "audit", owner: "", privileges: ["CREATE"], action: 2 },
    { kind: "leave", type: "group", object: "velho", owner: "", privileges: [], action: 3 },
  ],
  actions: [
    { intervention: "postgresql.access.group.add_member", params: { group: "leitores", user: "bob" }, summary: 'GRANT "leitores" TO "bob"' },
    { intervention: "postgresql.access.grant_table", params: { schema: "public", table: "orders", privs: ["SELECT", "INSERT"], grantee: "bob" }, summary: 'GRANT SELECT, INSERT ON TABLE "public"."orders" TO "bob"' },
    { intervention: "postgresql.access.revoke_schema", params: { schema: "audit", privs: ["CREATE"], grantee: "bob" }, summary: 'REVOKE CREATE ON SCHEMA "audit" FROM "bob"' },
    { intervention: "postgresql.access.group.remove_member", params: { group: "velho", user: "bob" }, summary: 'REVOKE "velho" FROM "bob"' },
  ],
  warnings: [
    { code: "attributes_not_cloned", count: 0, details: {} },
    { code: "grant_option", count: 3, details: { source: 2, target: 1 } },
    { code: "unknown_privilege", count: 1, details: { privileges: ["public.t: NOVA"] } },
    { code: "other_database", count: 0, details: {} },
  ],
  counts: { grant: 1, revoke: 1, join: 1, leave: 1 },
};

function preview(id: string, blocked = false): InterventionPreview {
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
    safe_mode: blocked,
    blocked,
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

function grantsResult(engine: "postgresql" | "mysql") {
  return {
    engine,
    subject: { name: "ana", host: "", kind: "user", inherit: true, superuser: false, login: true, locked: null },
    memberships: [],
    objects: [],
    default_privileges: [],
    total_objects: 0,
    returned: 0,
    omitted: 0,
    limit: 1000,
    offset: 0,
    filters: { database: null, schema: null, table: null },
    warnings: [],
    grants_sql: [],
  };
}

function setup(handlers: Record<string, Handler> = {}, engine: "postgresql" | "mysql" = "postgresql") {
  const changes: number[] = [];
  const subject: AccessMatrixSubject = engine === "mysql" ? { name: "ana", host: "%", kind: "user" } : { name: "ana", kind: "user" };
  const bridge = fakeClient({
    "access.grants": () => ({ ok: true, result: grantsResult(engine) }),
    "access.roles": () => ({ ok: true, result: roles(engine) }),
    "access.clone_plan": () => ({ ok: true, result: plan }),
    "interventions.preview": (p: unknown) => ({ ok: true, result: preview((p as { intervention: string }).intervention) }),
    "interventions.run": () => runOk,
    ...handlers,
  } as never);
  const matrix = createAccessMatrix(bridge.client, {
    connection: record,
    subject,
    engine,
    onChange: () => changes.push(1),
  });
  document.body.append(matrix.root);
  return { matrix, ...bridge, changes };
}

async function settle(times = 8): Promise<void> {
  for (let i = 0; i < times; i++) await flush();
}

/** Abre o diálogo do clone e confirma o destino (o primeiro da lista, ou o escolhido). */
async function chooseTarget(label?: string): Promise<void> {
  press('[data-action="am-clone"]');
  await settle(3);
  const select = document.querySelector<HTMLSelectElement>(".am-clone-target");
  if (label && select) {
    const option = [...select.options].find((o) => o.textContent === label);
    if (option) select.value = option.value;
  }
  press('.dialog [data-action="confirm"]');
  await settle();
}

describe("Botão Clonar para… e o diálogo do destino", () => {
  it("o botão fica na área Alterar permissões nos dois motores", async () => {
    for (const engine of ["postgresql", "mysql"] as const) {
      document.body.replaceChildren();
      const { matrix } = setup({}, engine);
      await matrix.refresh();
      const button = document.querySelector<HTMLButtonElement>('.am-actions [data-action="am-clone"]');
      expect(button?.hidden).toBe(false);
      expect(button?.textContent).toBe("Clonar para…");
    }
  });

  it("lista usuários e grupos sem a origem e sem papéis de sistema, e explica o resultado", async () => {
    const { matrix } = setup();
    await matrix.refresh();
    press('[data-action="am-clone"]');
    await settle(3);
    const options = [...document.querySelectorAll<HTMLOptionElement>(".am-clone-target option")].map((o) => o.textContent);
    expect(options).toEqual(["bob", "carla", "leitores"]);
    const text = document.querySelector(".dialog")?.textContent ?? "";
    expect(text).toContain("ganha o que falta e perde o que tem a mais");
  });

  it("no MySQL o destino aparece como usuário@host e a origem de mesmo nome e host sai", async () => {
    const { matrix, calls } = setup({}, "mysql");
    await matrix.refresh();
    press('[data-action="am-clone"]');
    await settle(3);
    expect([...document.querySelectorAll<HTMLOptionElement>(".am-clone-target option")].map((o) => o.textContent)).toEqual([
      "bob@%",
      "carla@10.0.0.1",
      "leitores@%",
    ]);
    const select = document.querySelector<HTMLSelectElement>(".am-clone-target");
    if (select) select.value = "1";
    press('.dialog [data-action="confirm"]');
    await settle();
    expect(calls.find(([c]) => c === "access.clone_plan")?.[1]).toEqual({
      id: record.id,
      source: "ana",
      target: "carla",
      source_host: "%",
      target_host: "10.0.0.1",
    });
  });

  it("cloneTargets exclui só a própria origem (no MySQL, mesmo nome com outro host fica)", () => {
    const both = {
      users: [role("ana", { host: "%" }), role("ana", { host: "10.0.0.1" })],
      groups: [],
    };
    expect(cloneTargets(both, { name: "ana", host: "%" }, "mysql").map((t) => t.label)).toEqual(["ana@10.0.0.1"]);
  });
});

describe("O plano vem de access.clone_plan", () => {
  it("pede o plano com origem e destino (PostgreSQL, sem host)", async () => {
    const { matrix, calls } = setup();
    await matrix.refresh();
    await chooseTarget("bob");
    expect(calls.find(([c]) => c === "access.clone_plan")?.[1]).toEqual({ id: record.id, source: "ana", target: "bob" });
  });

  it("erro do plano vira aviso e nada roda", async () => {
    const { matrix, calls } = setup({ "access.clone_plan": () => ({ ok: false, error: { code: "role_not_found", message: "O papel bob não existe." } }) });
    await matrix.refresh();
    await chooseTarget("bob");
    expect(document.querySelector(".toast")?.textContent).toContain("O papel bob não existe.");
    expect(calls.some(([c]) => c === "interventions.run")).toBe(false);
  });

  it("destino protegido (superusuário, admin ou usuário da conexão) explica o motivo e nada roda", async () => {
    const { matrix, calls } = setup({
      "access.clone_plan": () => ({ ok: false, error: { code: "protected_target", message: "x", details: { name: "bob", reason: "superuser" } } }),
    });
    await matrix.refresh();
    await chooseTarget("bob");
    const text = document.querySelector(".dialog")?.textContent ?? "";
    expect(text).toContain("Destino protegido");
    expect(text).toContain("bob é superusuário e a origem não é");
    expect(calls.some(([c]) => c === "interventions.run" || c === "interventions.preview")).toBe(false);
  });

  it("origem superusuário e destino comum: pede dar o SUPERUSER antes, por fora do clone", async () => {
    const { matrix, calls } = setup({
      "access.clone_plan": () => ({ ok: false, error: { code: "protected_target", message: "x", details: { name: "bob", reason: "source_superuser" } } }),
    });
    await matrix.refresh();
    await chooseTarget("bob");
    expect(document.querySelector(".dialog")?.textContent).toContain("dê antes o SUPERUSER a bob");
    expect(calls.some(([c]) => c === "interventions.run")).toBe(false);
  });
});

describe("Plano vazio", () => {
  it("diz que já são iguais e não roda nada", async () => {
    const empty: ClonePlan = { ...plan, items: [], actions: [], counts: { grant: 0, revoke: 0, join: 0, leave: 0 } };
    const { matrix, calls } = setup({ "access.clone_plan": () => ({ ok: true, result: empty }) });
    await matrix.refresh();
    await chooseTarget("bob");
    expect(document.querySelector(".dialog")?.textContent).toContain("bob já tem as mesmas permissões diretas de ana");
    expect(calls.some(([c]) => c === "interventions.run" || c === "interventions.preview")).toBe(false);
  });
});

describe("Prévia única, confirmação única e execução passo a passo", () => {
  it("mostra resumo, avisos e todos os comandos na ordem, com Copiar", async () => {
    const { matrix } = setup();
    await matrix.refresh();
    await chooseTarget("bob");
    const dialog = document.querySelector(".dialog");
    expect(dialog?.querySelector(".am-clone-summary")?.textContent).toBe("Concessões: 1 · revogações: 1 · entradas em grupo: 1 · saídas de grupo: 1.");
    const sql = dialog?.querySelector(".am-clone-sql")?.textContent ?? "";
    const order = plan.actions.map((a) => sql.indexOf(a.summary));
    expect(order.every((n) => n >= 0)).toBe(true);
    expect([...order].sort((a, b) => a - b)).toEqual(order);
    expect(dialog?.querySelector('[data-action="copy-sql"]')).not.toBeNull();
    expect([...document.querySelectorAll(".am-clone-warning")].map((w) => w.textContent)).toEqual([
      "Atributos do papel (LOGIN, SUPERUSER, CREATEDB, CREATEROLE…) e a senha não são clonados.",
      "O ADMIN OPTION de grupos (administrar o grupo) não é clonado: 3 no total. O GRANT OPTION das permissões é clonado.",
      "Permissões que o app não conhece ficaram fora, sem comando: public.t: NOVA.",
      "Só o banco da conexão é lido: permissões em tabelas e schemas de outros bancos não entram. Conecte-se a cada banco para clonar lá.",
    ]);
  });

  it("uma confirmação roda todos os passos em ordem, com 'passo N de M', e relê no fim", async () => {
    const seen: string[] = [];
    const { matrix, calls, changes } = setup({
      "interventions.run": () => {
        seen.push(document.querySelector(".execution-panel .execution-command-label")?.textContent ?? "");
        return runOk;
      },
    });
    await matrix.refresh();
    await chooseTarget("bob");
    expect(document.querySelectorAll(".dialog")).toHaveLength(1); // só a prévia
    press('.dialog [data-action="confirm"]');
    await settle();
    const runs = calls.filter(([c]) => c === "interventions.run").map(([, p]) => p as { intervention: string; confirmed: boolean; params: Record<string, unknown> });
    expect(runs.map((r) => r.intervention)).toEqual(plan.actions.map((a) => a.intervention));
    expect(runs.every((r) => r.confirmed)).toBe(true);
    expect(runs[1]?.params.privs).toBe("SELECT,INSERT");
    expect(seen).toEqual(["Passo 1 de 4", "Passo 2 de 4", "Passo 3 de 4", "Passo 4 de 4"]);
    // sem diálogo por passo: só o resultado
    expect(document.querySelectorAll(".dialog")).toHaveLength(1);
    expect(document.querySelector(".dialog")?.textContent).toContain("Os 4 comandos rodaram");
    expect(document.querySelector(".execution-panel")).toBeNull();
    expect(changes).toHaveLength(1);
    expect(calls.filter(([c]) => c === "access.grants").length).toBeGreaterThanOrEqual(2); // releu
  });

  it("um passo que falha para os seguintes e o resultado diz quantos rodaram e qual falhou", async () => {
    let n = 0;
    const { matrix, calls, changes } = setup({
      "interventions.run": () => (++n === 3 ? { ok: false, error: { code: "sql_failed", message: "permission denied for schema audit" } } : runOk),
    });
    await matrix.refresh();
    await chooseTarget("bob");
    press('.dialog [data-action="confirm"]');
    await settle();
    expect(calls.filter(([c]) => c === "interventions.run")).toHaveLength(3);
    const text = document.querySelector(".dialog")?.textContent ?? "";
    expect(text).toContain("Rodaram 2 de 4 comandos. O passo 3 falhou");
    expect(text).toContain("permission denied for schema audit");
    expect(text).toContain('REVOKE CREATE ON SCHEMA "audit" FROM "bob"');
    expect(changes).toHaveLength(1); // 2 passos rodaram: relê
  });

  it("modo seguro ligado bloqueia sem rodar nada", async () => {
    const { matrix, calls } = setup({ "interventions.preview": (p: unknown) => ({ ok: true, result: preview((p as { intervention: string }).intervention, true) }) });
    await matrix.refresh();
    await chooseTarget("bob");
    expect(document.querySelector(".dialog")?.textContent).toContain("Modo seguro ligado");
    expect(calls.some(([c]) => c === "interventions.run")).toBe(false);
  });

  it("cancelar a prévia não roda nada", async () => {
    const { matrix, calls } = setup();
    await matrix.refresh();
    await chooseTarget("bob");
    press('.dialog [data-action="cancel"]');
    await settle();
    expect(calls.some(([c]) => c === "interventions.run")).toBe(false);
  });
});

describe("Avisos e textos nos dois idiomas", () => {
  it("cada aviso tem texto com as contagens, sem sobra de marcador", () => {
    const codes = [
      "attributes_not_cloned",
      "owned_objects",
      "grant_option",
      "column_privileges",
      "routine_privileges",
      "other_database",
      "superuser",
      "global_defaults",
      "unknown_privilege",
      "self_membership",
      "role_host",
      "no_roles",
    ];
    for (const language of ["pt", "en"] as const) {
      setLanguage(language);
      for (const code of codes) {
        const text = warningText({ code, count: 7, details: { source: 4, target: 3, privileges: ["X"] } });
        expect(text, `${language} ${code}`).not.toMatch(/\{|accessMatrix\./);
      }
    }
    setLanguage("pt");
    expect(warningText({ code: "owned_objects", count: 6, details: { source: 4, target: 2 } })).toContain("6 objetos");
    expect(warningText({ code: "column_privileges", count: 1, details: { source: 0, target: 1 } })).toContain("0 na origem e 1 no destino");
  });

  it("a prévia fica só em inglês quando o idioma é inglês", async () => {
    setLanguage("en");
    const { matrix } = setup();
    await matrix.refresh();
    await chooseTarget("bob");
    expect(document.querySelector(".am-clone-summary")?.textContent).toBe("Grants: 1 · revokes: 1 · group joins: 1 · group leaves: 1.");
    expect(document.querySelector(".dialog h2")?.textContent).toBe("Clone ana to bob");
    expect(document.querySelector(".am-clone-warning")?.textContent).toBe(
      "Role attributes (LOGIN, SUPERUSER, CREATEDB, CREATEROLE…) and the password are not cloned.",
    );
    expect(document.querySelector(".dialog")?.textContent).not.toMatch(/Clonar|comandos|permissões/);
  });

  it("planSql junta os comandos e stepParams vira lista em texto", () => {
    expect(planSql(plan).split("\n")).toHaveLength(4);
    expect(planSql(plan).split("\n")[1]).toBe('GRANT SELECT, INSERT ON TABLE "public"."orders" TO "bob";');
    expect(stepParams({ privs: ["A", "B"], table: "t", n: 2 })).toEqual({ privs: "A,B", table: "t", n: 2 });
  });
});

describe("andamento do clone visível e minimizável", () => {
  it("durante a execução a janela de executando aparece com passo, comando e barra", async () => {
    const seen: { open: boolean; sql: string; bar: string | null }[] = [];
    const { matrix } = setup({
      "interventions.run": () => {
        const panel = document.querySelector("dialog[open] .execution-panel");
        seen.push({
          open: panel !== null,
          sql: panel?.querySelector(".execution-command")?.textContent ?? "",
          bar: panel?.querySelector(".progress-bar")?.getAttribute("aria-valuenow") ?? null,
        });
        return runOk;
      },
    });
    await matrix.refresh();
    await chooseTarget("bob");
    press('.dialog [data-action="confirm"]');
    await settle();
    expect(seen.every((s) => s.open)).toBe(true);
    expect(seen[1]?.sql).toContain('GRANT SELECT, INSERT ON TABLE "public"."orders" TO "bob"');
    expect(seen.map((s) => s.bar)).toEqual(["0", "25", "50", "75"]);
  });

  it("minimizar leva para a bandeja, que mostra o passo; o resultado só abre pelo Ver resultado", async () => {
    const dock: string[] = [];
    let n = 0;
    const { matrix } = setup({
      "interventions.run": () => {
        if (++n === 1) press('[data-action="hide-execution"]');
        dock.push(document.querySelector(".task-dock-item .task-dock-detail")?.textContent ?? "");
        return runOk;
      },
    });
    await matrix.refresh();
    await chooseTarget("bob");
    press('.dialog [data-action="confirm"]');
    await settle();
    expect(document.querySelector("dialog[open]")).toBeNull(); // nada abriu por cima do que o usuário faz
    expect(dock[1]).toContain("Passo 2 de 4");
    const item = document.querySelector<HTMLElement>(".task-dock-item");
    expect(item?.dataset.status).toBe("done");
    expect(item?.textContent).toContain("Concluído");
    press('[data-action="task-dock-open"]');
    await settle(2);
    expect(document.querySelector(".dialog")?.textContent).toContain("Os 4 comandos rodaram");
    expect(document.querySelector(".task-dock-item")).toBeNull();
  });

  it("ler o plano mostra a janela de andamento antes da prévia", async () => {
    let during = "";
    const { matrix } = setup({
      "access.clone_plan": () => {
        during = document.querySelector("dialog[open] .execution-panel h2")?.textContent ?? "";
        return { ok: true, result: plan };
      },
    });
    await matrix.refresh();
    await chooseTarget("bob");
    expect(during).toBe("Comparando as permissões de ana e bob");
    expect(document.querySelector(".execution-panel")).toBeNull();
    expect(document.querySelector(".am-clone-summary")).not.toBeNull();
  });
});
