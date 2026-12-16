import { afterEach, describe, expect, it, vi } from "vitest";
import type { FindingPreview, FindingRun } from "../bridge/commands";
import { setLanguage } from "../i18n";
import { diagnosticsResult, finding } from "../test/fixtures";
import { fakeClient, type Handler } from "../test/helpers";
import { createFinding } from "./finding";
import { executeFinding, setFindingExecutor, type FindingExecutor } from "./finding-actions";

const record = diagnosticsResult().connection;
const DROP = 'DROP INDEX CONCURRENTLY "public"."idx_copy";';
const flush = () => new Promise((resolve) => setTimeout(resolve, 0));
const press = (action: string) =>
  document.querySelector<HTMLButtonElement>(`.dialog [data-action="${action}"]`)?.click();

function preview(change: Partial<FindingPreview> = {}): FindingPreview {
  return { connection: { ...record, safe_mode: false }, statements: [DROP], kind: "write", safe_mode: false, blocked: false, ...change };
}

function run(change: Partial<FindingRun> = {}): FindingRun {
  return {
    kind: "write",
    results: [{ sql: DROP, columns: [], rows: [], row_count: 0, truncated: false, duration_ms: 4, error: null }],
    steps: [{ sql: DROP, result: "ok", duration_ms: 4 }],
    duration_ms: 5,
    max_rows: 500,
    entry: null,
    ...change,
  };
}

function setup(handlers: Record<string, Handler>, sql = DROP, onDone = vi.fn()) {
  const { client, calls } = fakeClient(handlers);
  const deps: FindingExecutor = {
    client,
    connectionId: () => record.id,
    connection: () => record,
    askPassword: vi.fn(),
    onDone,
  };
  const done = executeFinding(finding({ suggested_sql: sql, rule_id: "pg-index-duplicate" }), deps);
  return { done, calls, onDone, deps };
}

afterEach(() => {
  document.body.replaceChildren();
  setFindingExecutor(null);
  setLanguage("pt");
});

describe("executeFinding", () => {
  it("mostra o comando exato e só roda depois do sim", async () => {
    const { done, calls, onDone } = setup({
      "findings.preview": () => ({ ok: true, result: preview() }),
      "findings.run": () => ({ ok: true, result: run() }),
    });
    await flush();
    expect(document.querySelector(".dialog .intervention-sql")?.getAttribute("data-sql")).toBe(DROP);
    expect(calls.map(([c]) => c)).toEqual(["findings.preview"]);
    press("confirm");
    expect(await done).toBe("done");
    expect(calls[1]).toEqual([
      "findings.run",
      { id: record.id, statements: [DROP], rule_id: "pg-index-duplicate", confirmed: true },
    ]);
    expect(document.querySelector(".intervention-answer")?.textContent).toContain("4 ms");
    expect(onDone).toHaveBeenCalledOnce();
  });

  it("o não não roda nada", async () => {
    const { done, calls } = setup({ "findings.preview": () => ({ ok: true, result: preview() }) });
    await flush();
    press("cancel");
    expect(await done).toBe("cancelled");
    expect(calls.map(([c]) => c)).toEqual(["findings.preview"]);
  });

  it("com o modo seguro ligado, escrita só explica como desligar", async () => {
    const { done, calls } = setup({
      "findings.preview": () => ({ ok: true, result: preview({ blocked: true, safe_mode: true }) }),
    });
    await flush();
    expect(document.querySelector(".dialog")?.textContent).toContain("Modo seguro ligado");
    press("confirm");
    expect(await done).toBe("blocked");
    expect(calls.map(([c]) => c)).toEqual(["findings.preview"]);
  });

  it("consulta de leitura mostra o resultado em grade e não relê a tela", async () => {
    const sql = "SELECT pid FROM pg_stat_activity;";
    const { done, onDone } = setup(
      {
        "findings.preview": () => ({ ok: true, result: preview({ kind: "read", statements: ["SELECT pid FROM pg_stat_activity"] }) }),
        "findings.run": () => ({
          ok: true,
          result: run({
            kind: "read",
            results: [{ sql, columns: ["pid"], rows: [[7]], row_count: 1, truncated: false, duration_ms: 2, error: null }],
          }),
        }),
      },
      sql,
    );
    await flush();
    press("confirm");
    expect(await done).toBe("done");
    expect(document.querySelector(".finding-run-grid table")?.textContent).toContain("7");
    expect(onDone).not.toHaveBeenCalled();
  });

  it("erro do banco aparece com a mensagem dele", async () => {
    const { done } = setup({
      "findings.preview": () => ({ ok: true, result: preview() }),
      "findings.run": () => ({
        ok: true,
        result: run({
          results: [{ sql: DROP, columns: [], rows: [], row_count: 0, truncated: false, duration_ms: 1, error: { code: "query_failed", message: "x", detail: "índice em uso" } }],
        }),
      }),
    });
    await flush();
    press("confirm");
    expect(await done).toBe("failed");
    expect(document.querySelector(".intervention-error")?.textContent).toBe("índice em uso");
    expect(document.querySelector(".dialog h2")?.textContent).toContain("o banco recusou");
  });
});

describe("botão Executar no achado", () => {
  const exec = (): FindingExecutor => ({
    client: fakeClient({}).client,
    connectionId: () => record.id,
    connection: () => record,
    askPassword: vi.fn(),
    onDone: vi.fn(),
  });

  it("não aparece sem a tela de diagnóstico, nem com trecho por preencher", () => {
    expect(createFinding(finding({ suggested_sql: DROP }), { expanded: true }).querySelector('[data-action="run-finding"]')).toBeNull();
    setFindingExecutor(exec());
    const incomplete = finding({ suggested_sql: "ALTER TABLE t ADD PRIMARY KEY (<column>);" });
    expect(createFinding(incomplete, { expanded: true }).querySelector('[data-action="run-finding"]')).toBeNull();
  });

  it("aparece ao lado de Copiar quando há comando sugerido", () => {
    setFindingExecutor(exec());
    const node = createFinding(finding({ suggested_sql: DROP }), { expanded: true });
    expect(node.querySelector('[data-action="run-finding"]')?.textContent).toBe("Executar");
    expect(node.querySelector('[data-action="copy-sql"]')).not.toBeNull();
  });
});
