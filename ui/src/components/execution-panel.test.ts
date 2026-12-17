import { afterEach, describe, expect, it } from "vitest";
import type { ProgressInfo } from "../bridge/commands";
import { setLanguage } from "../i18n";
import { expectOnlyLanguageTexts, fakeClient } from "../test/helpers";
import { showExecution, withExecution } from "./execution-panel";

afterEach(() => {
  setLanguage("pt");
  document.body.replaceChildren();
});

const info = (change: Partial<ProgressInfo> = {}): ProgressInfo => ({
  run_id: "x",
  total: 0,
  done: 0,
  percent: 0,
  rule_id: null,
  title: null,
  technical_term: null,
  elapsed_ms: 1500,
  finished: false,
  cancelled: false,
  stage: null,
  command: "VACUUM public.orders",
  command_index: 1,
  command_total: 2,
  db: null,
  ...change,
});

const wait = (ms: number) => new Promise((resolve) => setTimeout(resolve, ms));

describe("janela de executando", () => {
  it("mostra indicador, tempo, o comando atual e o aviso sobre fechar", async () => {
    const { client } = fakeClient({ "progress.get": () => ({ ok: true, result: info() }) });
    const handle = showExecution(client, "Executando em Loja", "x");
    await wait(20);
    const panel = document.querySelector(".execution-panel");
    expect(panel?.querySelector(".progress-spinner")).not.toBeNull();
    expect(panel?.textContent).toContain("Executando há");
    expect(panel?.textContent).toContain("VACUUM public.orders");
    expect(panel?.textContent).toContain("Comando 1 de 2");
    expect(panel?.textContent).toContain("não interrompe o comando");
    handle.stop();
    expect(document.querySelector(".execution-panel")).toBeNull();
  });

  it("com andamento do banco mostra barra, fase e contagem", async () => {
    const db = { source: "pg_stat_progress_vacuum", phase: "scanning heap", done: 250, total: 1000, percent: 25 };
    const { client } = fakeClient({ "progress.get": () => ({ ok: true, result: info({ db }) }) });
    showExecution(client, "t", "x");
    await wait(20);
    const bar = document.querySelector<HTMLElement>(".execution-panel .progress-bar");
    expect(bar?.hidden).toBe(false);
    expect(bar?.getAttribute("aria-valuenow")).toBe("25");
    expect(document.querySelector(".execution-db")?.textContent).toContain("scanning heap");
    expect(document.querySelector(".execution-db")?.textContent).toContain("250 de 1000");
  });

  it("sem andamento do banco não há barra, só o tempo e o aviso", async () => {
    const { client } = fakeClient({ "progress.get": () => ({ ok: true, result: info() }) });
    showExecution(client, "t", "x");
    await wait(20);
    expect(document.querySelector<HTMLElement>(".execution-panel .progress-bar")?.hidden).toBe(true);
    expect(document.querySelector(".execution-db")?.textContent).toContain("só o tempo decorrido");
  });

  it("MySQL sem medição de estágios explica o motivo", async () => {
    const db = { source: "events_stages_current", phase: null, done: null, total: null, percent: null, unavailable: "stages_off" };
    const { client } = fakeClient({ "progress.get": () => ({ ok: true, result: info({ db }) }) });
    showExecution(client, "t", "x");
    await wait(20);
    expect(document.querySelector(".execution-db")?.textContent).toContain("events_stages_current");
  });

  it("esconder a janela não para o comando; a troca de idioma refaz os textos", async () => {
    const { client } = fakeClient({ "progress.get": () => ({ ok: true, result: info() }) });
    const handle = showExecution(client, "t", "x");
    await wait(20);
    setLanguage("en");
    expect(document.querySelector(".execution-panel")?.textContent).toContain("Running for");
    expectOnlyLanguageTexts(document.body);
    document.querySelector<HTMLButtonElement>('[data-action="hide-execution"]')?.click();
    expect(document.querySelector(".execution-panel")).toBeNull();
    handle.stop();
  });

  it("withExecution fecha a janela quando o comando termina", async () => {
    const { client } = fakeClient({});
    let seen = false;
    const result = await withExecution(client, "t", async () => {
      seen = document.querySelector(".execution-panel") !== null;
      return 7;
    });
    expect(result).toBe(7);
    expect(seen).toBe(true);
    expect(document.querySelector(".execution-panel")).toBeNull();
  });
});
