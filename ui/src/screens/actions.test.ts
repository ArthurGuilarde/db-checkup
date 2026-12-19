import { afterEach, describe, expect, it, vi } from "vitest";
import type { ActionsList, ConnectionRecord, InterventionLogEntry } from "../bridge/commands";
import { createLayout } from "../components/layout";
import { setLanguage } from "../i18n";
import { expectOnlyLanguageTexts, fakeClient } from "../test/helpers";
import { createActionsScreen } from "./actions";

afterEach(() => {
  setLanguage("pt");
  document.body.replaceChildren();
});

const entry = (change: Partial<InterventionLogEntry> = {}): InterventionLogEntry => ({
  id: 1,
  executed_at: "2026-12-16T13:00:00+00:00",
  connection_id: 7,
  connection_name: "producao",
  intervention_id: "pg.vacuum",
  kind: "intervention",
  sql: "VACUUM public.orders",
  status: "ok",
  result: "ok",
  duration_ms: 1234,
  ...change,
});

const list = (entries: InterventionLogEntry[], total = entries.length): ActionsList => ({
  entries,
  limit: 30,
  keep_days: 90,
  limit_range: [10, 500],
  keep_days_range: [7, 3650],
  kinds: ["intervention", "finding", "grid_edit", "editor_write", "safe_mode", "setting"],
  total,
});

function setup(entries: InterventionLogEntry[] = [entry()], total?: number) {
  const { client, calls } = fakeClient({
    "actions.list": () => ({ ok: true, result: list(entries, total) }),
    "actions.export": () => ({ ok: true, result: { filename: "historico-de-acoes-x.md", markdown: "# Histórico" } }),
    "report.save": () => ({ ok: true, result: { path: "C:/x/historico-de-acoes-x.md", cancelled: false } }),
  });
  const layout = createLayout();
  document.body.append(layout.root);
  const screen = createActionsScreen(layout, client, () => [{ id: 7, name: "producao" } as ConnectionRecord]);
  return { layout, screen, calls };
}

describe("tela Histórico de ações", () => {
  it("lista data, conexão, tipo, SQL exato, resultado e duração", async () => {
    const { layout, screen } = setup();
    await screen.show();
    const row = layout.main.querySelector(".action");
    expect(row?.textContent).toContain("producao");
    expect(row?.textContent).toContain("Intervenção");
    expect(row?.textContent).toContain("VACUUM public.orders");
    expect(row?.textContent).toContain("1234 ms");
    expect(row?.querySelector(".action-ok")?.textContent).toBe("ok");
  });

  it("mostra erro como erro e ações que não são SQL", async () => {
    const { layout, screen } = setup([
      entry({ status: "error", result: "query_failed: boom", kind: "finding" }),
      entry({ id: 2, kind: "safe_mode", sql: "Modo seguro desligado", duration_ms: null, intervention_id: "safe_mode:off" }),
    ]);
    await screen.show();
    const rows = layout.main.querySelectorAll(".action");
    expect(rows).toHaveLength(2);
    expect(rows[0]?.querySelector(".action-error")).not.toBeNull();
    expect(rows[0]?.textContent).toContain("query_failed: boom");
    expect(rows[1]?.textContent).toContain("Modo seguro");
    expect(rows[1]?.textContent).not.toContain(" ms");
  });

  it("diz quantas mostra do total e manda ajustar em Configurações", async () => {
    const { layout, screen } = setup([entry()], 80);
    await screen.show();
    expect(layout.main.querySelector(".action-note")?.textContent).toBe(
      "Mostrando as últimas 1 de 80. A quantidade se ajusta em Configurações.",
    );
  });

  it("filtra por conexão e por tipo", async () => {
    const { layout, screen, calls } = setup();
    await screen.show();
    const connection = layout.main.querySelector('select[name="actions-connection"]') as HTMLSelectElement;
    const kind = layout.main.querySelector('select[name="actions-kind"]') as HTMLSelectElement;
    connection.value = "7";
    connection.dispatchEvent(new Event("change"));
    kind.value = "finding";
    kind.dispatchEvent(new Event("change"));
    await vi.waitFor(() => expect(calls.at(-1)).toEqual(["actions.list", { connection_id: 7, kind: "finding" }]));
  });

  it("exporta o .md com o mesmo filtro", async () => {
    const { layout, screen, calls } = setup();
    await screen.show();
    (layout.main.querySelector('[data-action="export-actions"]') as HTMLElement).click();
    await vi.waitFor(() => expect(calls.at(-1)?.[0]).toBe("report.save"));
    expect(calls.at(-1)).toEqual(["report.save", { filename: "historico-de-acoes-x.md", content: "# Histórico" }]);
  });

  it("sem ações mostra a mensagem vazia e os textos existem nos dois idiomas", async () => {
    const { layout, screen } = setup([]);
    await screen.show();
    expect(layout.main.textContent).toContain("Nenhuma ação registrada ainda.");
    expectOnlyLanguageTexts(layout.main);
  });
});

describe("Grade única", () => {
  it("O histórico de ações usa a grade única", async () => {
    const { layout, screen } = setup();
    await screen.show();
    const main = layout.main;
    expect(main.querySelector('[data-grid="actions"] [data-action="choose-columns"]')).not.toBeNull();
    expect(main.querySelector('[data-grid="actions"] [data-action="page-size"]')).not.toBeNull();
  });
});