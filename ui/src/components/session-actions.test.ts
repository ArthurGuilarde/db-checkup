import { afterEach, describe, expect, it, vi } from "vitest";
import type { InterventionPreview } from "../bridge/commands";
import { setLanguage } from "../i18n";
import { diagnosticsResult } from "../test/fixtures";
import { expectOnlyLanguageTexts, fakeClient, type Handler } from "../test/helpers";
import { sessionActions } from "./session-actions";

const record = { ...diagnosticsResult().connection, safe_mode: false };

function preview(intervention: string, sql: string): InterventionPreview {
  const texts = { pt: "Encerrar a sessão", en: "Terminate the session" };
  return {
    connection: record,
    intervention: {
      id: intervention,
      engine: "postgresql",
      title: texts,
      description: texts,
      effect: texts,
      sql_template: sql,
      params: [{ name: "pid", kind: "int" }],
      docs: [],
      session_param: "pid",
      applies: null,
    },
    sql,
    safe_mode: false,
    blocked: false,
  };
}

function setup(handlers: Record<string, Handler>, own = false) {
  const { client, calls } = fakeClient(handlers);
  const onDone = vi.fn();
  const node = sessionActions(client, { connectionId: () => record.id, connection: () => record, askPassword: vi.fn(), onDone }, 4242, own);
  document.body.append(node);
  return { node, calls, onDone };
}

const flush = () => new Promise((resolve) => setTimeout(resolve, 0));

afterEach(() => {
  document.body.replaceChildren();
  setLanguage("pt");
});

describe("sessionActions", () => {
  it("Encerrar sessão usa a intervenção do banco da conexão e relê depois de rodar", async () => {
    const sql = "SELECT pg_terminate_backend(4242)";
    const { node, calls, onDone } = setup({
      "interventions.preview": () => ({ ok: true, result: preview("postgresql.sessions.terminate", sql) }),
      "interventions.run": () => ({ ok: true, result: { status: "ok", result: "True", entry: {}, steps: [], duration_ms: 1 } }),
    });
    expect([...node.querySelectorAll("button")].map((b) => b.textContent)).toEqual(["Cancelar consulta", "Encerrar sessão"]);
    node.querySelector<HTMLButtonElement>('[data-action="terminate-session"]')?.click();
    await flush();
    expect(calls[0]).toEqual([
      "interventions.preview",
      { id: record.id, intervention: "postgresql.sessions.terminate", params: { pid: 4242 } },
    ]);
    expect(document.querySelector(".intervention-sql")?.textContent).toBe(sql);
    document.querySelector<HTMLButtonElement>('.dialog [data-action="confirm"]')?.click();
    await flush();
    await flush();
    expect(calls[1]?.[0]).toBe("interventions.run");
    expect(onDone).toHaveBeenCalledTimes(1);
  });

  it("cancelar no diálogo não relê", async () => {
    const { node, calls, onDone } = setup({
      "interventions.preview": () => ({ ok: true, result: preview("postgresql.sessions.cancel", "SELECT pg_cancel_backend(4242)") }),
    });
    node.querySelector<HTMLButtonElement>('[data-action="cancel-query"]')?.click();
    await flush();
    expect(calls[0]?.[1]).toMatchObject({ intervention: "postgresql.sessions.cancel" });
    document.querySelector<HTMLButtonElement>('.dialog [data-action="cancel"]')?.click();
    await flush();
    expect(onDone).not.toHaveBeenCalled();
  });

  it("a sessão do próprio app não tem ações", () => {
    const { node } = setup({}, true);
    expect(node.querySelector("button")).toBeNull();
    expect(node.textContent).toBe("sessão do app");
    expectOnlyLanguageTexts(node);
  });

  it("recusa da ponte por ser a sessão do app aparece no idioma", async () => {
    const { node } = setup({
      "interventions.preview": () => ({ ok: false, error: { code: "own_session", message: "x", details: { pid: 4242 } } }),
    });
    node.querySelector<HTMLButtonElement>('[data-action="cancel-query"]')?.click();
    await flush();
    expect(document.body.textContent).toContain("Essa sessão é do próprio app");
  });
});
