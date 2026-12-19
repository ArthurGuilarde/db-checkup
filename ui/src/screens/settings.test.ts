import { afterEach, describe, expect, it, vi } from "vitest";
import type { ActionsList, ConnectionRecord, HistoryStats, LimitItem, LimitsResult } from "../bridge/commands";
import { createLayout } from "../components/layout";
import { setLanguage } from "../i18n";
import { expectOnlyLanguageTexts, fakeClient } from "../test/helpers";
import { createSettingsScreen } from "./settings";

afterEach(() => {
  setLanguage("pt");
  document.body.replaceChildren();
});

const item = (change: Partial<LimitItem> = {}): LimitItem => ({
  id: "inactivity_days",
  group: "use",
  label: { pt: "Inatividade (dias sem uso)", en: "Inactivity (days without use)" },
  explanation: { pt: "Sem uso há mais que isso, é inativa.", en: "No use for longer than this: inactive." },
  unit: "days",
  default: 60,
  min: 7,
  max: 3650,
  source_kind: "app",
  global_value: null,
  override_value: null,
  value: 60,
  source: "default",
  ...change,
});

const actionsList = (): ActionsList => ({
  entries: [],
  limit: 30,
  keep_days: 90,
  limit_range: [10, 500],
  keep_days_range: [7, 3650],
  kinds: ["intervention", "finding", "grid_edit", "editor_write", "safe_mode", "setting"],
  total: 0,
});

const connection = { id: 7, name: "producao" } as ConnectionRecord;

const historyStats = (rows = 1500): HistoryStats => ({
  rows,
  estimated_bytes: rows * 200,
  db_bytes: 3 * 1024 * 1024,
  reclaimable_bytes: 0,
  max_rows: 500000,
  connections: rows
    ? [{ connection_id: 7, rows, estimated_bytes: rows * 200, oldest: "2026-12-10T10:00:00+00:00", newest: "2026-12-16T10:00:00+00:00" }]
    : [],
  names: { "7": "producao" },
});

function setup(limits: LimitItem[] = [item()], confirm: () => Promise<boolean> = () => Promise.resolve(true)) {
  let current: LimitsResult = { connection_id: null, limits };
  const { client, calls } = fakeClient({
    "limits.list": (p) => ({ ok: true, result: { ...current, connection_id: (p as { connection_id: number | null }).connection_id } }),
    "limits.set": (p) => {
      const { value, connection_id } = p as { value: number | null; connection_id: number | null };
      if (value !== null && value < 7) return { ok: false, error: { code: "invalid_params", message: "aceita de 7 a 3650" } };
      current = {
        connection_id,
        limits: [
          connection_id === null
            ? item({ global_value: value, value: value ?? 60, source: value === null ? "default" : "global" })
            : item({ override_value: value, value: value ?? 60, source: value === null ? "default" : "connection" }),
        ],
      };
      return { ok: true, result: current };
    },
    "sampling.settings": () => ({
      ok: true,
      result: { interval_seconds: 30, retention_days: 7, max_rows: 500000, interval_range: [5, 3600], retention_range: [1, 90], max_rows_range: [10000, 5000000] },
    }),
    "history.stats": () => ({ ok: true, result: historyStats() }),
    "actions.list": () => ({ ok: true, result: actionsList() }),
    "actions.set_settings": (p) => ({
      ok: true,
      result: { ...actionsList(), ...(p as { limit: number; keep_days: number }) },
    }),
    "history.clear": () => ({ ok: true, result: { deleted: 1500, stats: historyStats(0) } }),
    "history.compact": () => ({
      ok: true,
      result: { expired: 2, compacted: 900, trimmed: 0, vacuumed: true, stats: historyStats(600) },
    }),
    "sampling.set_settings": () => ({
      ok: true,
      result: { interval_seconds: 10, retention_days: 7, max_rows: 500000, interval_range: [5, 3600], retention_range: [1, 90], max_rows_range: [10000, 5000000] },
    }),
  });
  const layout = createLayout();
  document.body.append(layout.root);
  const screen = createSettingsScreen(layout, client, () => [connection], { confirm });
  return { layout, screen, calls };
}

describe("tela de configurações", () => {
  it("lista os limites com padrão, unidade e origem do valor", async () => {
    const { layout, screen } = setup();
    await screen.show();
    const row = layout.main.querySelector('[data-limit="inactivity_days"]');
    expect(row?.textContent).toContain("Inatividade (dias sem uso)");
    expect(row?.textContent).toContain("Padrão: 60 dias");
    expect(row?.textContent).toContain("padrão");
    expect(layout.main.querySelector('input[name="sampling-interval"]')).not.toBeNull();
  });

  it("salva o valor global e restaura o padrão", async () => {
    const { layout, screen, calls } = setup();
    await screen.show();
    const input = layout.main.querySelector('input[name="limit-inactivity_days"]') as HTMLInputElement;
    input.value = "90";
    (layout.main.querySelector('[data-action="save-limit"]') as HTMLElement).click();
    await new Promise((r) => setTimeout(r, 0));
    expect(calls.at(-1)).toEqual(["limits.set", { id: "inactivity_days", value: 90, connection_id: null }]);
    expect(layout.main.querySelector('[data-limit="inactivity_days"]')?.textContent).toContain("global");
    (layout.main.querySelector('[data-action="restore-limit"]') as HTMLElement).click();
    await new Promise((r) => setTimeout(r, 0));
    expect(calls.at(-1)).toEqual(["limits.set", { id: "inactivity_days", value: null, connection_id: null }]);
  });

  it("Enter no campo salva, mas não o Enter que confirma a composição de um IME", async () => {
    const { layout, screen, calls } = setup();
    await screen.show();
    const input = layout.main.querySelector('input[name="limit-inactivity_days"]') as HTMLInputElement;
    input.value = "90";
    const before = calls.length;
    input.dispatchEvent(new KeyboardEvent("keydown", { key: "Enter", isComposing: true, bubbles: true }));
    await new Promise((r) => setTimeout(r, 0));
    expect(calls.length).toBe(before);
    input.dispatchEvent(new KeyboardEvent("keydown", { key: "Enter", bubbles: true }));
    await new Promise((r) => setTimeout(r, 0));
    expect(calls.at(-1)).toEqual(["limits.set", { id: "inactivity_days", value: 90, connection_id: null }]);
  });

  it("sobrescreve por conexão e mostra a mensagem de valor inválido", async () => {
    const { layout, screen, calls } = setup();
    await screen.show();
    await screen.chooseScope(7);
    expect(calls.at(-1)).toEqual(["limits.list", { connection_id: 7 }]);
    const input = layout.main.querySelector('input[name="limit-inactivity_days"]') as HTMLInputElement;
    input.value = "120";
    (layout.main.querySelector('[data-action="save-limit"]') as HTMLElement).click();
    await new Promise((r) => setTimeout(r, 0));
    expect(calls.at(-1)).toEqual(["limits.set", { id: "inactivity_days", value: 120, connection_id: 7 }]);
    expect(layout.main.querySelector('[data-limit="inactivity_days"]')?.textContent).toContain("desta conexão");
    const again = layout.main.querySelector('input[name="limit-inactivity_days"]') as HTMLInputElement;
    again.value = "1";
    (layout.main.querySelector('[data-action="save-limit"]') as HTMLElement).click();
    await new Promise((r) => setTimeout(r, 0));
    expect(document.body.textContent).toContain("aceita de 7 a 3650");
  });

  it("Aberta pelo botão de Clientes, já fica na conexão e volta para Clientes ao salvar", async () => {
    const returnTo = vi.fn();
    const { layout, screen, calls } = setup();
    await screen.show({ connectionId: 7, returnTo });
    expect(calls).toContainEqual(["limits.list", { connection_id: 7 }]);
    expect((layout.main.querySelector('select[name="limit-scope"]') as HTMLSelectElement).value).toBe("7");
    (layout.main.querySelector('[data-action="back-to-clients"]') as HTMLElement).click();
    expect(returnTo).toHaveBeenCalledOnce();
    (layout.main.querySelector('input[name="sampling-interval"]') as HTMLInputElement).value = "10";
    (layout.main.querySelector('[data-action="save-sampling"]') as HTMLElement).click();
    await vi.waitFor(() => expect(returnTo).toHaveBeenCalledTimes(2));
  });

  it("muda o intervalo do histórico e troca de idioma sem misturar textos", async () => {
    const { layout, screen, calls } = setup();
    await screen.show();
    (layout.main.querySelector('input[name="sampling-interval"]') as HTMLInputElement).value = "10";
    (layout.main.querySelector('[data-action="save-sampling"]') as HTMLElement).click();
    await new Promise((r) => setTimeout(r, 0));
    expect(calls.at(-1)?.[0]).toBe("sampling.set_settings");
    setLanguage("en");
    expect(layout.main.querySelector('[data-limit="inactivity_days"]')?.textContent).toContain("Inactivity (days without use)");
    expect(layout.main.textContent).toContain("Session history");
    expectOnlyLanguageTexts(layout.main);
  });

  it("mostra o tamanho do histórico e limpa o de uma conexão depois de confirmar", async () => {
    const { layout, screen, calls } = setup();
    await screen.show();
    expect(layout.main.querySelector(".history-total")?.textContent).toContain("1.500 linhas");
    expect(layout.main.textContent).toContain("producao");
    (layout.main.querySelector('[data-action="clear-history"]') as HTMLElement).click();
    await vi.waitFor(() => expect(calls.at(-1)).toEqual(["history.clear", { connection_id: 7 }]));
    await vi.waitFor(() => expect(layout.main.querySelector(".history-total")?.textContent).toContain("Nenhum histórico"));
  });

  it("sem confirmação, nada é apagado", async () => {
    const { layout, screen, calls } = setup([item()], () => Promise.resolve(false));
    await screen.show();
    (layout.main.querySelector('[data-action="clear-history-all"]') as HTMLElement).click();
    await new Promise((r) => setTimeout(r, 0));
    expect(calls.some(([c]) => c === "history.clear")).toBe(false);
  });

  it("compacta agora e salva o limite de linhas", async () => {
    const { layout, screen, calls } = setup();
    await screen.show();
    (layout.main.querySelector('[data-action="compact-history"]') as HTMLElement).click();
    await vi.waitFor(() => expect(calls.at(-1)?.[0]).toBe("history.compact"));
    await vi.waitFor(() => expect(layout.main.querySelector(".history-total")?.textContent).toContain("600"));
    (layout.main.querySelector('input[name="sampling-max-rows"]') as HTMLInputElement).value = "20000";
    (layout.main.querySelector('[data-action="save-sampling"]') as HTMLElement).click();
    await vi.waitFor(() => expect(calls.at(-1)?.[0]).toBe("sampling.set_settings"));
    expect(calls.at(-1)?.[1]).toMatchObject({ max_rows: 20000 });
    setLanguage("en");
    expectOnlyLanguageTexts(layout.main);
  });

  it("ajusta quantas ações o histórico mostra e por quantos dias guarda", async () => {
    const { layout, screen, calls } = setup();
    await screen.show();
    const limit = layout.main.querySelector('input[name="actions-limit"]') as HTMLInputElement;
    const keep = layout.main.querySelector('input[name="actions-keep-days"]') as HTMLInputElement;
    expect(limit.value).toBe("30");
    expect(keep.value).toBe("90");
    limit.value = "100";
    keep.value = "30";
    (layout.main.querySelector('[data-action="save-actions"]') as HTMLElement).click();
    await new Promise((r) => setTimeout(r, 0));
    expect(calls.at(-1)).toEqual(["actions.set_settings", { limit: 100, keep_days: 30 }]);
  });
});
