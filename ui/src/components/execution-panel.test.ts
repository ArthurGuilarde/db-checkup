import { afterEach, describe, expect, it } from "vitest";
import type { ProgressInfo } from "../bridge/commands";
import { setLanguage } from "../i18n";
import { expectOnlyLanguageTexts, fakeClient } from "../test/helpers";
import { runExecution, showExecution, withExecution } from "./execution-panel";
import { showToast } from "./toast";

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

describe("janela de executando minimizável", () => {
  const click = (selector: string) => document.querySelector<HTMLElement>(selector)?.click();

  it("minimizar (botão ou Esc) leva para a bandeja com o nome e o tempo; Abrir devolve a janela", async () => {
    const { client } = fakeClient({ "progress.get": () => ({ ok: true, result: info() }) });
    const handle = showExecution(client, "Executando VACUUM em Loja", "x");
    await wait(20);
    click('[data-action="hide-execution"]');
    expect(handle.minimized).toBe(true);
    expect(document.querySelector("dialog[open]")).toBeNull();
    const item = document.querySelector(".task-dock-item");
    expect(item?.querySelector(".task-dock-title")?.textContent).toBe("Executando VACUUM em Loja");
    expect(item?.querySelector(".task-dock-detail")?.textContent).toMatch(/\d s$/);
    expect(item?.querySelector(".progress-spinner")).not.toBeNull();
    click('[data-action="task-dock-open"]');
    expect(document.querySelector("dialog[open] .execution-panel")).not.toBeNull();
    expect(document.querySelector(".task-dock")).toBeNull(); // bandeja vazia some
    // Esc (pedido de fechar do navegador) também minimiza
    document.querySelector("dialog[open]")?.dispatchEvent(new Event("close"));
    expect(document.querySelector(".task-dock-item")).not.toBeNull();
    handle.stop();
    expect(document.querySelector(".task-dock")).toBeNull();
  });

  it("com andamento do banco, a bandeja mostra a barra e o comando atual", async () => {
    const db = { source: "pg_stat_progress_vacuum", phase: "scanning heap", done: 250, total: 1000, percent: 25 };
    const { client } = fakeClient({ "progress.get": () => ({ ok: true, result: info({ db }) }) });
    const handle = showExecution(client, "t", "x");
    await wait(20);
    click('[data-action="hide-execution"]');
    await wait(400);
    const item = document.querySelector(".task-dock-item");
    expect(item?.querySelector(".progress-bar")?.getAttribute("aria-valuenow")).toBe("25");
    expect(item?.querySelector(".task-dock-detail")?.textContent).toContain("Comando 1 de 2");
    handle.stop();
  });

  it("terminou minimizada: o item vira Concluído/Terminou com erro e o resultado abre só pelo Ver resultado", async () => {
    const { client } = fakeClient({});
    let opened = 0;
    const run = await runExecution(client, "t", async () => {
      click('[data-action="hide-execution"]');
      return 1;
    });
    expect(run.minimized).toBe(true);
    run.show(false, () => opened++);
    expect(opened).toBe(0);
    const item = document.querySelector<HTMLElement>(".task-dock-item");
    expect(item?.dataset.status).toBe("failed");
    expect(item?.textContent).toContain("Terminou com erro");
    expect(item?.querySelector(".progress-spinner")?.hasAttribute("hidden")).toBe(true);
    click('[data-action="task-dock-open"]');
    expect(opened).toBe(1);
    expect(document.querySelector(".task-dock")).toBeNull();
  });

  it("aberta, o resultado aparece na hora e nada fica na bandeja", async () => {
    const { client } = fakeClient({});
    let opened = 0;
    const run = await runExecution(client, "t", async () => 1);
    run.show(true, () => opened++);
    expect(opened).toBe(1);
    expect(document.querySelector(".task-dock")).toBeNull();
  });

  it("o item concluído pode ser tirado da lista", async () => {
    const { client } = fakeClient({});
    const run = await runExecution(client, "t", async () => {
      click('[data-action="hide-execution"]');
      return 1;
    });
    run.show(true, () => undefined);
    expect(document.querySelector(".task-dock-item")?.textContent).toContain("Concluído");
    click('[data-action="task-dock-close"]');
    expect(document.querySelector(".task-dock")).toBeNull();
  });

  it("um passo seguinte pode começar já minimizado; withExecution não deixa nada na bandeja", async () => {
    const { client } = fakeClient({});
    let open: boolean | null = null;
    await withExecution(
      client,
      "t",
      async () => {
        open = document.querySelector("dialog[open]") !== null;
        expect(document.querySelector(".task-dock-item")).not.toBeNull();
        return 1;
      },
      undefined,
      { startMinimized: true },
    );
    expect(open).toBe(false);
    expect(document.querySelector(".task-dock")).toBeNull();
  });

  it("textos da bandeja só no idioma da tela", async () => {
    const { client } = fakeClient({ "progress.get": () => ({ ok: true, result: info() }) });
    const handle = showExecution(client, "t", "x");
    await wait(20);
    click('[data-action="hide-execution"]');
    setLanguage("en");
    expect(document.querySelector(".task-dock-open")?.textContent).toBe("Open");
    expectOnlyLanguageTexts(document.querySelector(".task-dock") as Element);
    handle.stop();
  });

  it("os avisos sobem para ficar acima da bandeja", async () => {
    const { client } = fakeClient({});
    const handle = showExecution(client, "t", null);
    click('[data-action="hide-execution"]');
    const dock = document.querySelector<HTMLElement>(".task-dock");
    if (dock) dock.getBoundingClientRect = () => ({ height: 90 }) as DOMRect;
    const close = showToast("oi");
    const toast = document.querySelector<HTMLElement>(".toast");
    expect(toast?.style.getPropertyValue("--toast-bottom")).toBe("114px"); // 16 + 90 + 8
    close();
    handle.stop();
  });
});

describe("Parar na janela de execução", () => {
  it("só aparece quando pedido", () => {
    const { client } = fakeClient({});
    const handle = showExecution(client, "t", "x");
    expect(document.querySelector<HTMLElement>('[data-action="stop-execution"]')?.hidden).toBe(true);
    handle.stop();
  });

  it("chama commands.cancel com o run_id, também pela bandeja", async () => {
    const asked: unknown[] = [];
    const { client, calls } = fakeClient({
      "commands.cancel": (p) => {
        asked.push(p);
        return { ok: true, result: { sent: 1 } };
      },
    });
    const handle = showExecution(client, "t", "x", document.body, { stoppable: true });
    const button = document.querySelector<HTMLButtonElement>('[data-action="stop-execution"]');
    expect(button?.textContent).toContain("Parar");
    button?.click();
    await wait(10);
    expect(asked).toEqual([{ run_id: "x" }]);
    expect(button?.disabled).toBe(true);
    handle.stop();

    const minimized = showExecution(client, "t", "y", document.body, { stoppable: true, startMinimized: true });
    document.querySelector<HTMLButtonElement>('[data-action="task-dock-stop"]')?.click();
    await wait(10);
    expect(calls.filter(([name]) => name === "commands.cancel")).toHaveLength(2);
    minimized.stop();
  });
});
