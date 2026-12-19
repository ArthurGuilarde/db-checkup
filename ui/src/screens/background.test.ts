import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import type { ConnectionRecord } from "../bridge/commands";
import { createBackgroundTasks } from "../components/background";
import { createLayout } from "../components/layout";
import { setLanguage } from "../i18n";
import { clientsResult, diagnosticsResult, tablesIndexesResult } from "../test/fixtures";
import { fakeClient, type Handler } from "../test/helpers";
import { createDiagnosticsScreen } from "./diagnostics";

const base: ConnectionRecord = diagnosticsResult().connection;
const records: ConnectionRecord[] = [base, { ...base, id: 2, name: "Conn 2" }];

beforeEach(() => vi.useFakeTimers());
afterEach(() => {
  vi.useRealTimers();
  setLanguage("pt");
  document.body.replaceChildren();
  window.localStorage.clear();
});

function setup() {
  const { client, calls } = fakeClient({
    "clients.list": () => ({ ok: true, result: clientsResult() }),
    "inventory.tables_indexes": () => ({ ok: true, result: tablesIndexesResult() }),
  } as Record<string, Handler>);
  const layout = createLayout();
  document.body.append(layout.root);
  const screen = createDiagnosticsScreen(layout, client, () => records, { askPassword: vi.fn() });
  const reads = (id: number) => calls.filter(([c, p]) => c === "clients.list" && (p as { id: number }).id === id).length;
  return { layout, screen, calls, reads };
}

describe("registro de leituras em segundo plano", () => {
  it("Lista, pausa uma, pausa tudo e avisa quem escuta", () => {
    const tasks = createBackgroundTasks();
    const paused: string[] = [];
    const seen = vi.fn();
    tasks.subscribe(seen);
    const add = (key: string, connectionId: number) =>
      tasks.register({ key, connectionId, label: "Clientes", connectionName: "x", intervalSeconds: 5, pause: () => { paused.push(key); tasks.unregister(key); } });
    add("a", 1);
    add("b", 2);
    expect(tasks.list()).toHaveLength(2);
    tasks.pauseExcept(2);
    expect(paused).toEqual(["a"]);
    tasks.pauseAll();
    expect(tasks.list()).toHaveLength(0);
    expect(seen).toHaveBeenCalled();
  });
});

describe("Leituras periódicas com a tela fechada", () => {
  it("Clientes segue lendo com outra tela na frente e a hora da leitura está lá ao voltar", async () => {
    const { layout, screen, reads } = setup();
    screen.show(1, "clients");
    await vi.advanceTimersByTimeAsync(0);
    const first = reads(1);
    layout.main.replaceChildren(document.createElement("p"));
    await vi.advanceTimersByTimeAsync(10_000);
    expect(reads(1)).toBeGreaterThan(first);
    screen.show(1);
    expect(screen.clients()?.root.querySelector(".ti-read-at")?.textContent).toMatch(/\d/);
    screen.clients()?.stop();
  });

  it("O indicador mostra a leitura e o botão Pausar para o relógio", async () => {
    const { layout, screen, reads } = setup();
    screen.show(1, "clients");
    await vi.advanceTimersByTimeAsync(0);
    const indicator = layout.root.querySelector<HTMLElement>(".bg-indicator");
    expect(indicator?.hidden).toBe(false);
    layout.root.querySelector<HTMLElement>('[data-action="background-toggle"]')?.click();
    // A aba Clientes passou a se chamar Sessões
    expect(layout.root.querySelector(".bg-item")?.textContent).toContain("Sessões");
    expect(layout.root.querySelector(".bg-item")?.textContent).toContain("Conn 1");
    layout.root.querySelector<HTMLElement>('[data-action="background-pause"]')?.click();
    expect(indicator?.hidden).toBe(true);
    const before = reads(1);
    await vi.advanceTimersByTimeAsync(30_000);
    expect(reads(1)).toBe(before);
  });

  it("Trocar a conexão ativa para as leituras da anterior", async () => {
    const { layout, screen, reads } = setup();
    screen.show(1, "clients");
    await vi.advanceTimersByTimeAsync(0);
    layout.active.set(2);
    expect(layout.background.list()).toHaveLength(0);
    const before = reads(1);
    await vi.advanceTimersByTimeAsync(30_000);
    expect(reads(1)).toBe(before);
  });

  it("Ir e voltar entre telas não duplica as leituras", async () => {
    const { layout, screen, reads } = setup();
    screen.show(1, "clients");
    await vi.advanceTimersByTimeAsync(0);
    for (let i = 0; i < 4; i += 1) {
      layout.main.replaceChildren(document.createElement("p"));
      screen.show(1);
    }
    await vi.advanceTimersByTimeAsync(0);
    const before = reads(1);
    await vi.advanceTimersByTimeAsync(5_000);
    expect(reads(1) - before).toBe(1);
    expect(layout.background.list()).toHaveLength(1);
    screen.clients()?.stop();
  });
});
