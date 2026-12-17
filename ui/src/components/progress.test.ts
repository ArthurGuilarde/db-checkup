import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import type { ProgressInfo } from "../bridge/commands";
import { setLanguage } from "../i18n";
import { expectOnlyLanguageTexts, fakeClient } from "../test/helpers";
import { PROGRESS_POLL_MS, showProgress, withProgress } from "./progress";

const info = (change: Partial<ProgressInfo> = {}): ProgressInfo => ({
  run_id: "r",
  total: 4,
  done: 1,
  percent: 25,
  rule_id: "postgresql.tables.no_primary_key",
  title: { pt: "Tabela sem chave primária", en: "Table without a primary key" },
  technical_term: "pg_constraint",
  elapsed_ms: 2100,
  finished: false,
  cancelled: false,
  ...change,
});

beforeEach(() => {
  vi.useFakeTimers();
});
afterEach(() => {
  vi.useRealTimers();
  setLanguage("pt");
  document.body.replaceChildren();
});

describe("andamento do diagnóstico", () => {
  it("mostra barra em %, indicador girando, nome da regra com o termo técnico e o tempo", async () => {
    const { client, calls } = fakeClient({ "progress.get": () => ({ ok: true, result: info() }) });
    const host = document.createElement("div");
    document.body.append(host);
    const handle = showProgress(client, host, "r");
    await vi.advanceTimersByTimeAsync(PROGRESS_POLL_MS);
    expect(calls[0]).toEqual(["progress.get", { run_id: "r" }]);
    expect(host.querySelector(".progress-spinner")).not.toBeNull();
    expect(host.querySelector(".progress-title")?.textContent).toContain("Tabela sem chave primária");
    expect(host.querySelector(".progress-title .tech")?.textContent).toBe("pg_constraint");
    expect(host.querySelector(".progress-percent")?.textContent).toBe("25%");
    expect(host.querySelector('[role="progressbar"]')?.getAttribute("aria-valuenow")).toBe("25");
    expect(host.querySelector(".progress-detail")?.textContent).toBe("1 de 4 regras · 2,1 s");
    handle.stop();
    expect(host.querySelector(".progress-panel")).toBeNull();
    expect(host.hidden).toBe(true);
  });

  it("cancelar pede o cancelamento e desabilita o botão", async () => {
    const { client, calls } = fakeClient({
      "progress.get": () => ({ ok: true, result: info() }),
      "progress.cancel": () => ({ ok: true, result: true }),
    });
    const host = document.createElement("div");
    document.body.append(host);
    showProgress(client, host, "r");
    const button = host.querySelector<HTMLButtonElement>("button");
    button?.click();
    await vi.advanceTimersByTimeAsync(0);
    expect(calls).toContainEqual(["progress.cancel", { run_id: "r" }]);
    expect(button?.disabled).toBe(true);
    expect(button?.textContent).toBe("Cancelando…");
  });

  it("withProgress manda o run_id ao comando, devolve o resultado e remove o painel", async () => {
    const { client } = fakeClient({ "progress.get": () => ({ ok: true, result: null }) });
    const host = document.createElement("div");
    document.body.append(host);
    let seen = "";
    const value = await withProgress(client, host, async (runId) => {
      seen = runId;
      expect(host.querySelector(".progress-panel")?.getAttribute("data-run")).toBe(runId);
      return 42;
    });
    expect(value).toBe(42);
    expect(seen).toMatch(/^run-/);
    expect(host.querySelector(".progress-panel")).toBeNull();
  });

  it("troca de idioma: só textos do idioma", async () => {
    setLanguage("en");
    const { client } = fakeClient({
      "progress.get": () => ({ ok: true, result: info() }),
    });
    const host = document.createElement("div");
    document.body.append(host);
    showProgress(client, host, "r");
    await vi.advanceTimersByTimeAsync(PROGRESS_POLL_MS);
    expect(host.querySelector(".progress-title")?.textContent).toContain("Table without a primary key");
    expect(host.querySelector(".progress-detail")?.textContent).toBe("1 of 4 rules · 2.1 s");
    expectOnlyLanguageTexts(host);
  });
});
