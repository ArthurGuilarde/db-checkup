import { afterEach, describe, expect, it, vi } from "vitest";
import type { InterventionPreview } from "../bridge/commands";
import { setLanguage } from "../i18n";
import { diagnosticsResult } from "../test/fixtures";
import { fakeClient, type Handler } from "../test/helpers";
import { interventionDetails, runIntervention } from "./intervention";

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
