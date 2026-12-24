import { afterEach, describe, expect, it, vi } from "vitest";
import type { InterventionPreview, InterventionRun } from "../bridge/commands";
import { setLanguage } from "../i18n";
import { diagnosticsResult } from "../test/fixtures";
import { fakeClient, type Handler } from "../test/helpers";
import { doneReport, failureReport, interventionDetails, runIntervention } from "./intervention";

const record = diagnosticsResult().connection;
const SQL = "SELECT pg_cancel_backend(91)";

function preview(change: Partial<InterventionPreview> = {}): InterventionPreview {
  return {
    connection: { ...record, safe_mode: false },
    intervention: {
      id: "postgresql.sessions.cancel",
      engine: "postgresql",
      title: { pt: "Cancelar a consulta", en: "Cancel the query" },
      description: { pt: "Interrompe a consulta da sessão 91.", en: "Stops the query of session 91." },
      effect: { pt: "A consulta para; a conexão continua.", en: "The query stops; the connection stays." },
      sql_template: "SELECT pg_cancel_backend({pid:int})",
      params: [{ name: "pid", kind: "int" }],
      docs: [],
      session_param: "pid",
      applies: null,
    },
    sql: SQL,
    safe_mode: false,
    blocked: false,
    ...change,
  };
}

const entry = {
  id: 1,
  executed_at: "2026-12-15T12:00:00+00:00",
  connection_id: record.id,
  connection_name: record.name,
  intervention_id: "postgresql.sessions.cancel",
  sql: SQL,
  status: "ok" as const,
  result: "True",
};

function setup(handlers: Record<string, Handler>, askPassword = vi.fn()) {
  const { client, calls } = fakeClient(handlers);
  const done = runIntervention(client, record.id, "postgresql.sessions.cancel", { pid: 91 }, { askPassword });
  return { done, calls, askPassword };
}

const flush = () => new Promise((resolve) => setTimeout(resolve, 0));
const dialog = () => document.querySelector<HTMLElement>(".dialog");
const press = (action: string) =>
  document.querySelector<HTMLButtonElement>(`.dialog [data-action="${action}"]`)?.click();

afterEach(() => {
  document.body.replaceChildren();
  setLanguage("pt");
});

describe("runIntervention", () => {
  it("mostra o comando exato e só roda depois de confirmar", async () => {
    const { done, calls } = setup({
      "interventions.preview": () => ({ ok: true, result: preview() }),
      "interventions.run": () => ({ ok: true, result: { status: "ok", result: "True", entry, steps: [{ sql: "SELECT pg_cancel_backend(91)", result: "True", duration_ms: 2 }], duration_ms: 3 } }),
    });
    await flush();
    expect(dialog()?.textContent).toContain("Cancelar a consulta em Conn 1?");
    expect(dialog()?.querySelector(".intervention-sql")?.textContent).toBe(SQL);
    expect(dialog()?.textContent).toContain("A consulta para; a conexão continua.");
    expect(calls.map(([c]) => c)).toEqual(["interventions.preview"]);
    press("confirm");
    expect(await done).toBe("done");
    expect(calls[1]).toEqual([
      "interventions.run",
      { id: record.id, intervention: "postgresql.sessions.cancel", params: { pid: 91 }, confirmed: true },
    ]);
    expect(document.querySelector(".toast-success")?.textContent).toContain("Resultado: True");
    // o que aconteceu no banco fica num diálogo: cada comando com a resposta e o tempo
    const report = document.querySelector<HTMLElement>(".intervention-report");
    expect(report?.querySelector(".intervention-summary")?.textContent).toBe("O banco aceitou 1 comando(s) em 3 ms.");
    expect(report?.querySelector(".intervention-answer")?.textContent).toContain("True");
    expect(report?.querySelector(".intervention-step")?.getAttribute("data-status")).toBe("ok");
  });

  it("cancelar não roda nada", async () => {
    const { done, calls } = setup({ "interventions.preview": () => ({ ok: true, result: preview() }) });
    await flush();
    press("cancel");
    expect(await done).toBe("cancelled");
    expect(calls.map(([c]) => c)).toEqual(["interventions.preview"]);
  });

  it("com o modo seguro ligado só explica como desligar", async () => {
    const { done, calls } = setup({
      "interventions.preview": () => ({ ok: true, result: preview({ blocked: true, safe_mode: true }) }),
    });
    await flush();
    expect(dialog()?.textContent).toContain("Modo seguro ligado em Conn 1");
    expect(dialog()?.textContent).toContain("clique em Desligar");
    expect(dialog()?.querySelector('[data-action="cancel"]')).toBeNull();
    press("confirm");
    expect(await done).toBe("blocked");
    expect(calls.map(([c]) => c)).toEqual(["interventions.preview"]);
  });

  it("pede a senha quando ela não está guardada", async () => {
    let runs = 0;
    const askPassword = vi.fn().mockResolvedValue("segredo");
    const { done, calls } = setup(
      {
        "interventions.preview": () => ({ ok: true, result: preview() }),
        "interventions.run": () =>
          ++runs === 1
            ? { ok: false, error: { code: "password_required", message: "senha" } }
            : { ok: true, result: { status: "ok", result: "True", entry, steps: [{ sql: "SELECT pg_cancel_backend(91)", result: "True", duration_ms: 2 }], duration_ms: 3 } },
      },
      askPassword,
    );
    await flush();
    press("confirm");
    expect(await done).toBe("done");
    expect(askPassword).toHaveBeenCalledOnce();
    expect((calls[2]?.[1] as { password: string }).password).toBe("segredo");
  });

  it("falha aparece num aviso de erro", async () => {
    const { done } = setup({
      "interventions.preview": () => ({ ok: true, result: preview() }),
      "interventions.run": () => ({ ok: false, error: { code: "query_failed", message: "permission denied" } }),
    });
    await flush();
    press("confirm");
    expect(await done).toBe("failed");
    expect(document.querySelector(".toast-error")?.textContent).toContain("Cancelar a consulta falhou");
    expect(document.querySelector(".intervention-report")?.textContent).toContain("Nada foi alterado no banco.");
  });

  it("recusa no meio mostra o que já rodou e o comando recusado", async () => {
    const { done } = setup({
      "interventions.preview": () => ({ ok: true, result: preview() }),
      "interventions.run": () => ({
        ok: false,
        error: {
          code: "permission_denied",
          message: "sem permissão",
          details: {
            detail: "permission denied to reload",
            steps: [{ sql: "ALTER SYSTEM SET log_connections = on", result: "ok", duration_ms: 4 }],
            failed_sql: "SELECT pg_reload_conf()",
          },
        },
      }),
    });
    await flush();
    press("confirm");
    expect(await done).toBe("failed");
    const report = document.querySelector<HTMLElement>(".intervention-report");
    const steps = report?.querySelectorAll<HTMLElement>(".intervention-step");
    expect([...(steps ?? [])].map((s) => s.dataset.status)).toEqual(["ok", "error"]);
    expect(report?.querySelector(".intervention-error")?.textContent).toBe("permission denied to reload");
    expect(report?.textContent).toContain("já valeram");
  });

  it("erro no preview não abre diálogo", async () => {
    const { done } = setup({
      "interventions.preview": () => ({ ok: false, error: { code: "invalid_params", message: "pid precisa ser inteiro." } }),
    });
    expect(await done).toBe("failed");
    expect(dialog()).toBeNull();
    expect(document.querySelector(".toast-error")?.textContent).toContain("pid precisa ser inteiro.");
  });
});

describe("interventionDetails", () => {
  it("usa os textos do idioma atual", () => {
    setLanguage("en");
    const node = interventionDetails(preview());
    expect(node.textContent).toContain("Expected effect");
    expect(node.textContent).toContain("The query stops");
    expect(node.textContent).not.toContain("Efeito esperado");
    setLanguage("pt");
    expect(interventionDetails(preview()).textContent).toContain("Efeito esperado");
  });
});

describe("relatório pós-manutenção", () => {
  it("o diálogo de uma manutenção traz o antes e o depois da tabela; as outras intervenções não", () => {
    const run = {
      status: "ok" as const,
      result: "ok",
      entry: { ...entry, kind: "intervention" as const, duration_ms: 5 },
      steps: [],
      duration_ms: 5,
    };
    expect(doneReport(preview(), run).querySelector(".maintenance-report")).toBeNull();
    const withReport = doneReport(preview(), {
      ...run,
      maintenance: {
        kind: "vacuum" as const,
        engine: "postgresql",
        schema: "public",
        table: "orders",
        available: true,
        changed: 1,
        changes: [{ field: "n_dead_tup", before: 2500, after: 0, changed: true }],
      },
    });
    const box = withReport.querySelector(".maintenance-report");
    expect(box?.querySelector(".maintenance-does")?.textContent).toContain("VACUUM");
    expect(box?.querySelector('tr[data-field="n_dead_tup"] .maintenance-after')?.textContent).toBe("0");
  });

  it("mostra o limite antes e depois e avisa quando só vale depois do reinício", () => {
    const run = (change: NonNullable<InterventionRun["change"]>): InterventionRun => ({
      status: "ok",
      result: "ok",
      entry: {} as InterventionRun["entry"],
      steps: [],
      duration_ms: 4,
      change,
    });
    const done = doneReport(preview(), run({ name: "wait_timeout", unit: "s", before: "28800", after: "600", pending_restart: false, scope: "server" }));
    expect(done.querySelector(".change-before")?.textContent).toBe("wait_timeout = 8 h");
    expect(done.querySelector(".change-after")?.textContent).toBe("wait_timeout = 10 min");
    expect(done.querySelector(".intervention-change .rules-warning")).toBeNull();
    const pending = doneReport(preview(), run({ name: "max_connections", unit: "count", before: "100", after: "100", pending_restart: true, scope: "server" }));
    expect(pending.querySelector<HTMLElement>(".intervention-change")?.dataset.pending).toBe("true");
    expect(pending.querySelector(".intervention-change .rules-warning")?.textContent).toContain("só vale depois de reiniciar");
    const same = doneReport(preview(), run({ name: "statement_timeout", unit: "ms", before: "0", after: "0", pending_restart: false, scope: "server" }));
    expect(same.querySelector(".intervention-change .muted")?.textContent).toContain("o mesmo de antes");
    expect(same.querySelector(".change-after")?.textContent).toBe("statement_timeout = sem limite");
  });

  it("limite de usuário sem valor próprio mostra que segue o do servidor", () => {
    const run = (change: NonNullable<InterventionRun["change"]>): InterventionRun => ({
      status: "ok",
      result: "ok",
      entry: {} as InterventionRun["entry"],
      steps: [],
      duration_ms: 4,
      change,
    });
    const own = doneReport(preview(), run({ name: "statement_timeout", unit: "ms", before: "", after: "5000", pending_restart: false, scope: "user" }));
    expect(own.querySelector(".change-before")?.textContent).toBe("statement_timeout = segue o do servidor");
    expect(own.querySelector(".change-after")?.textContent).toBe("statement_timeout = 5 s");
    const back = doneReport(preview(), run({ name: "statement_timeout", unit: "ms", before: "5000", after: "", pending_restart: false, scope: "user" }));
    expect(back.querySelector(".change-after")?.textContent).toBe("statement_timeout = segue o do servidor");
  });
});

describe("RunIntervention com parâmetro secreto", () => {
  const secretPreview = (engine: "postgresql" | "mysql") =>
    preview({
      sql: "ALTER ROLE \"app\" PASSWORD '***'",
      intervention: { ...preview().intervention, engine, params: [{ name: "password", kind: "secret" }], session_param: null },
    });

  it("Pede a senha, manda no comando e apaga ao fechar; a prévia mostra '***'", async () => {
    const sent: unknown[] = [];
    const { client } = fakeClient({
      "interventions.preview": (p) => {
        sent.push((p as { params: { password: string } }).params.password);
        return { ok: true, result: secretPreview("postgresql") };
      },
      "interventions.run": (p) => {
        sent.push((p as { params: { password: string } }).params.password);
        return { ok: true, result: { status: "ok", result: "ok", entry, steps: [{ sql: "ALTER ROLE \"app\" PASSWORD '***'", result: "ok", duration_ms: 1 }], duration_ms: 1 } };
      },
    });
    const done = runIntervention(client, record.id, "x", { role: "app" }, { askPassword: vi.fn(), secret: { name: "password", subject: "app" } });
    await flush();
    expect(dialog()?.textContent).toContain("Senha de app");
    const input = document.querySelector<HTMLInputElement>(".dialog input") as HTMLInputElement;
    expect(input.type).toBe("password");
    input.value = "S3gredo'\\%";
    press("confirm");
    await flush();
    expect(dialog()?.querySelector(".intervention-sql")?.textContent).toBe("ALTER ROLE \"app\" PASSWORD '***'");
    expect(dialog()?.textContent).not.toContain("S3gredo");
    press("confirm");
    expect(await done).toBe("done");
    expect(sent).toEqual(["S3gredo'\\%", "S3gredo'\\%"]);
    expect(document.body.textContent).not.toContain("S3gredo");
    expect(document.querySelectorAll("input")).toHaveLength(0);
  });

  it("No MySQL a confirmação avisa do log geral do servidor", async () => {
    const { client } = fakeClient({ "interventions.preview": () => ({ ok: true, result: secretPreview("mysql") }) });
    const done = runIntervention(client, record.id, "x", {}, { askPassword: vi.fn(), secret: { name: "password" } });
    await flush();
    (document.querySelector(".dialog input") as HTMLInputElement).value = "abc";
    press("confirm");
    await flush();
    expect(dialog()?.textContent).toContain("log geral");
    press("cancel");
    expect(await done).toBe("cancelled");
  });

  it("cancelar a senha não chama o banco", async () => {
    const { client, calls } = fakeClient({});
    const done = runIntervention(client, record.id, "x", {}, { askPassword: vi.fn(), secret: { name: "password" } });
    await flush();
    press("cancel");
    expect(await done).toBe("cancelled");
    expect(calls).toHaveLength(0);
  });
});

describe("Lote com passo que falhou", () => {
  it("O passo com erro aparece marcado com a mensagem do banco e os outros como ok", () => {
    const run = {
      status: "ok",
      result: "1/2 ok; KILL 13: Unknown thread id: 13",
      entry: {},
      steps: [
        { sql: "KILL 11", result: "ok", duration_ms: 1 },
        { sql: "KILL 13", result: "", duration_ms: 1, error: "Unknown thread id: 13" },
      ],
      duration_ms: 2,
      maintenance: null,
      change: null,
    } as unknown as InterventionRun;
    const report = doneReport(preview(), run);
    const steps = [...report.querySelectorAll<HTMLElement>(".intervention-step")];
    expect(steps.map((s) => s.dataset.status)).toEqual(["ok", "error"]);
    expect(steps[1]?.textContent).toContain("Erro");
    expect(steps[1]?.textContent).toContain("Unknown thread id: 13");
  });
});

describe("resultado de um lote grande", () => {
  it("mostra os erros à vista e recolhe os que deram certo até abrir", () => {
    const steps = Array.from({ length: 12 }, (_, i) => ({ sql: `GRANT ${i}`, result: "ok", duration_ms: 1, ...(i === 5 ? { error: "negado" } : {}) }));
    const run = { status: "ok", result: "", entry: {}, steps, duration_ms: 2, maintenance: null, change: null } as unknown as InterventionRun;
    const report = doneReport(preview(), run);
    expect([...report.querySelectorAll<HTMLElement>(".intervention-step")].map((n) => n.dataset.status)).toEqual(["error"]);
    const more = report.querySelector("details");
    expect(more?.textContent).toContain("Ver os 11 comandos que deram certo");
    more?.dispatchEvent(new Event("toggle"));
    expect(report.querySelectorAll(".intervention-step")).toHaveLength(12);
  });
});

describe("recusa por falta de ROLE_ADMIN", () => {
  const error = { code: "permission_denied", message: "negado", details: { detail: "1227 Access denied; you need (at least one of) the WITH ADMIN, ROLE_ADMIN, SUPER privilege(s)" } };
  const mysql = { ...record, engine: "mysql" as const, username: "dba" };

  it("mostra o comando que um administrador precisa rodar", () => {
    const report = failureReport(error, mysql, { group: "lei'tura", user: "ana", host: "%" });
    expect(report.textContent).toContain("Como resolver");
    expect(report.textContent).toContain("GRANT 'lei''tura' TO 'dba'@'%' WITH ADMIN OPTION;");
  });

  it("não aparece em outros erros nem no PostgreSQL", () => {
    expect(failureReport({ ...error, details: { detail: "outro" } }, mysql, { group: "g" }).textContent).not.toContain("Como resolver");
    expect(failureReport(error, record, { group: "g" }).textContent).not.toContain("Como resolver");
  });
});
