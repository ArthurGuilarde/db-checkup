import { afterEach, describe, expect, it, vi } from "vitest";
import { setLanguage } from "../i18n";
import { diagnosticsResult } from "../test/fixtures";
import { expectOnlyLanguageTexts, fakeClient, type Handler } from "../test/helpers";
import { detail, list, summary, version } from "../test/tracking-fixtures";
import { changeText, createTrackingView, gainText } from "./tracking";

function must<T>(value: T | null | undefined): T {
  if (value === null || value === undefined) throw new Error("valor ausente");
  return value;
}

const record = diagnosticsResult().connection;
const okSource = { engine: "mysql", available: true, missing: [], notes: [], howto: null, intervention: null, history: true, session_digest: true };

function setup(handlers: Record<string, Handler> = {}, extra: { openQueries?: (table: string | null) => void } = {}) {
  const { client, calls } = fakeClient({
    "tracking.list": () => ({ ok: true, result: list() }),
    "tracking.detail": () => ({ ok: true, result: detail() }),
    "tracking.sources": () => ({ ok: true, result: okSource }),
    ...handlers,
  });
  const view = createTrackingView(client, { connectionId: () => 1, connection: () => record, askPassword: vi.fn(), ...extra });
  document.body.append(view.root);
  return { view, calls };
}

afterEach(() => {
  setLanguage("pt");
  document.body.replaceChildren();
});

const q = <T extends Element>(selector: string): T => document.querySelector(selector) as T;
const click = (selector: string): void => q<HTMLElement>(selector).click();

describe("aba Acompanhar", () => {
  it("Lista os acompanhamentos com versões, execuções e estado, e abre o detalhe do escolhido", async () => {
    const other = summary({ id: 8, name: "Baixa de estoque", versions: 3, executions: 48, active: false });
    const { view, calls } = setup({
      "tracking.list": () => ({ ok: true, result: list({ trackings: [summary(), other] }) }),
      "tracking.detail": (p) => ({ ok: true, result: detail({ tracking: { ...detail().tracking, id: (p as { tracking_id: number }).tracking_id, name: (p as { tracking_id: number }).tracking_id === 8 ? "Baixa de estoque" : "Carga CartaoICP" } }) }),
    });
    await view.refresh();
    const items = [...document.querySelectorAll(".tracking-item")];
    expect(items).toHaveLength(2);
    expect(items[0]?.textContent).toContain("Carga CartaoICP");
    expect(items[0]?.textContent).toContain("2 versões · 7 execuções");
    expect(items[0]?.textContent).toContain("gravando");
    expect(items[1]?.textContent).toContain("pausado");
    expect(q(".tracking-head h3").textContent).toBe("Carga CartaoICP");
    click('[data-tracking-id="8"]');
    await vi.waitFor(() => expect(q(".tracking-head h3").textContent).toBe("Baixa de estoque"));
    expect(calls.filter(([c]) => c === "tracking.detail").at(-1)?.[1]).toEqual({ id: 1, tracking_id: 8, hours: 168 });
  });

  it("Pausar e Retomar trocam o estado; Renomear pede o nome", async () => {
    const pause = vi.fn<Handler>(() => ({ ok: true, result: list({ trackings: [summary({ active: false })] }) }));
    const resume = vi.fn<Handler>(() => ({ ok: true, result: list() }));
    const rename = vi.fn<Handler>(() => ({ ok: true, result: list({ trackings: [summary({ name: "Nova" })] }) }));
    const { view } = setup({ "tracking.pause": pause, "tracking.resume": resume, "tracking.rename": rename });
    await view.refresh();
    click('[data-action="pause-tracking"]');
    await vi.waitFor(() => expect(pause).toHaveBeenCalledWith({ id: 1, tracking_id: 7 }));
    await vi.waitFor(() => expect(q(".tracking-head").textContent).toContain("pausado"));
    click('[data-action="resume-tracking"]');
    await vi.waitFor(() => expect(resume).toHaveBeenCalled());
    click('[data-action="rename-tracking"]');
    await vi.waitFor(() => expect(q('[data-action="confirm"]')).not.toBeNull());
    q<HTMLInputElement>("dialog input").value = "Nova";
    click('[data-action="confirm"]');
    await vi.waitFor(() => expect(rename).toHaveBeenCalledWith({ id: 1, tracking_id: 7, name: "Nova" }));
    await vi.waitFor(() => expect(q(".tracking-head h3").textContent).toBe("Nova"));
  });

  it("Parar de acompanhar pede confirmação e apaga", async () => {
    const del = vi.fn<Handler>(() => ({ ok: true, result: list({ trackings: [] }) }));
    const { view } = setup({ "tracking.delete": del });
    await view.refresh();
    click('[data-action="stop-tracking"]');
    await vi.waitFor(() => expect(q('dialog [data-action="confirm"]')).not.toBeNull());
    expect(del).not.toHaveBeenCalled();
    expect(q("dialog").textContent).toContain("Carga CartaoICP");
    click('dialog [data-action="cancel"]');
    await vi.waitFor(() => expect(q("dialog")).toBeNull());
    expect(del).not.toHaveBeenCalled();
    click('[data-action="stop-tracking"]');
    await vi.waitFor(() => expect(q('dialog [data-action="confirm"]')).not.toBeNull());
    click('dialog [data-action="confirm"]');
    await vi.waitFor(() => expect(del).toHaveBeenCalledWith({ id: 1, tracking_id: 7 }));
    await vi.waitFor(() => expect(q(".tracking-empty")).not.toBeNull());
    expect(q(".tracking-empty").textContent).toContain("Consultas");
  });

  it("Exportar grava as execuções do período em CSV", async () => {
    const exported = vi.fn<Handler>(() => ({ ok: true, result: { path: "/tmp/a.csv", cancelled: false, rows: 3 } }));
    const { view } = setup({ "tracking.export": exported });
    await view.refresh();
    click('[data-action="export-tracking"]');
    await vi.waitFor(() => expect(exported).toHaveBeenCalledWith({ id: 1, tracking_id: 7, hours: 168 }));
  });

  it("Cartões lado a lado da anterior e da atual, e o cartão de quanto melhorou, com aviso de poucas execuções", async () => {
    const { view } = setup();
    await view.refresh();
    const cards = [...document.querySelectorAll(".tracking-cmp .tracking-card")];
    expect(cards).toHaveLength(3);
    expect(cards[0]?.getAttribute("data-version")).toBe("1");
    expect(cards[0]?.textContent).toContain("v1 · anterior");
    expect(cards[0]?.textContent).toContain("5 h 1 min");
    expect(cards[0]?.textContent).toContain("9.021.043");
    expect(cards[0]?.textContent).toContain("2 tabelas");
    expect(cards[1]?.textContent).toContain("v2 · atual");
    expect(cards[1]?.textContent).toContain("884.223");
    expect(cards[1]?.textContent).toContain("884 mil");
    const gain = must(cards[2]);
    expect(gain.textContent).toContain("3.620× mais rápida");
    expect(gain.textContent).toContain("98% menos linhas lidas");
    expect(gain.textContent).toContain("90% menos linhas travadas");
    expect(gain.textContent).toContain("só 1 execução(ões) da v2");
  });

  it("Sem aviso quando a atual tem 3 execuções ou mais; mais lenta aparece como piora", () => {
    const d = detail({ comparison: { ...detail().comparison, low_sample: false, ratio: 0.5, direction: "slower", rows_read_pct: 40, rows_locked_pct: null } });
    const g = gainText(d);
    expect(g.warning).toBeNull();
    expect(g.big).toBe("2× mais lenta");
    expect(g.lines).toEqual(["40% mais linhas lidas"]);
    expect(changeText(-0.2, "tracking.gain.lessRows", "tracking.gain.moreRows")).toBeNull();
    expect(gainText(detail({ comparison: { ...detail().comparison, available: false, ratio: null, direction: null } })).big).toBe("Sem como comparar ainda");
  });

  it("O gráfico tem escolha de métrica e de período, e legenda diz que a escala é logarítmica", async () => {
    const { view, calls } = setup();
    await view.refresh();
    expect(q(".tracking-legend").textContent).toContain("escala logarítmica");
    expect(document.querySelectorAll(".tracking-point")).toHaveLength(3);
    click('[data-group="metric"] [data-value="rows_locked"]');
    expect(q('[data-group="metric"] [data-value="rows_locked"]').getAttribute("aria-pressed")).toBe("true");
    expect(q(".tracking-legend").textContent).not.toContain("logarítmica");
    click('[data-group="period"] [data-value="720"]');
    await vi.waitFor(() => expect(calls.filter(([c]) => c === "tracking.detail").at(-1)?.[1]).toEqual({ id: 1, tracking_id: 7, hours: 720 }));
    click('[data-group="period"] [data-value="24"]');
    await vi.waitFor(() => expect(calls.filter(([c]) => c === "tracking.detail").at(-1)?.[1]).toEqual({ id: 1, tracking_id: 7, hours: 24 }));
    // a escolha continua depois de ler de novo
    await view.refresh();
    expect(q('[data-group="period"] [data-value="24"]').getAttribute("aria-pressed")).toBe("true");
    expect(q('[data-group="metric"] [data-value="rows_locked"]').getAttribute("aria-pressed")).toBe("true");
  });

  it("Mostra o que mudou da versão anterior para a atual, com as partes novas destacadas", async () => {
    const { view } = setup();
    await view.refresh();
    const diff = q(".tracking-diff");
    expect(diff.querySelector("h3")?.textContent).toBe("O que mudou da v1 para a v2");
    const added = [...diff.querySelectorAll(".tracking-diff-col:last-child mark")].map((m) => m.textContent?.trim()).join(" ");
    expect(added).toContain("FORCE INDEX");
    expect(added).toContain("AND m.Ano_Mes = c.Ano_Mes");
  });

  it("Lista de versões e lista de execuções na grade, mais recente primeiro, com exportação", async () => {
    const openQueries = vi.fn();
    const { view } = setup({}, { openQueries });
    await view.refresh();
    const versionRows = [...document.querySelectorAll(".tracking-versions tbody tr")];
    expect(versionRows).toHaveLength(2);
    expect(versionRows[0]?.textContent).toContain("v2 · atual");
    expect(versionRows[0]?.textContent).toContain("agora");
    expect(versionRows[1]?.textContent).toContain("9f3c1a7e");
    expect(versionRows[1]?.textContent).toContain("6");
    (must(versionRows[0]).querySelector('[data-action="see-in-queries"]') as HTMLElement).click();
    expect(openQueries).toHaveBeenCalledWith("f_CartaoICP");
    const rows = [...document.querySelectorAll(".tracking-executions tbody tr")];
    expect(rows).toHaveLength(3);
    expect(rows[0]?.textContent).toContain("v2");
    expect(rows[0]?.textContent).toContain("884.223");
    expect(rows[0]?.textContent).toContain("7571647");
    expect(rows[2]?.textContent).toContain("v1");
    expect(document.querySelectorAll('.tracking-executions [data-action="export-grid"], .tracking-versions [data-action="export-grid"]')).toHaveLength(2);
  });

  it("Execução de lote diz quantas soma", async () => {
    const d = detail();
    d.executions = [{ ...must(d.executions[0]), origin: "batch", batch_count: 12 }];
    const { view } = setup({ "tracking.detail": () => ({ ok: true, result: d }) });
    await view.refresh();
    expect(q(".tracking-executions tbody").textContent).toContain("Lote de 12");
  });

  it("Sugestões de versão nova aparecem com Aceitar e Ignorar", async () => {
    const suggestion = { id: 4, tracking_id: 7, digest: "c".repeat(64), key: "k", schema: "", sql: "INSERT INTO f_CartaoICP SELECT 1", tables: [], calls: 2, mean_ms: 10, max_ms: 20, rows_read: 5, status: "pending", seen_at: "2026-12-18T20:00:00+00:00" };
    const accept = vi.fn<Handler>(() => ({ ok: true, result: detail() }));
    const ignore = vi.fn<Handler>(() => ({ ok: true, result: detail() }));
    const { view } = setup({
      "tracking.detail": () => ({ ok: true, result: detail({ suggestions: [suggestion] }) }),
      "tracking.accept_suggestion": accept,
      "tracking.ignore_suggestion": ignore,
    });
    await view.refresh();
    expect(q(".tracking-suggestions").textContent).toContain("INSERT INTO f_CartaoICP SELECT 1");
    click('[data-action="ignore-suggestion"]');
    await vi.waitFor(() => expect(ignore).toHaveBeenCalledWith({ id: 1, tracking_id: 7, suggestion_id: 4 }));
    await vi.waitFor(() => expect(q(".tracking-suggestions")).toBeNull());
    expect(accept).not.toHaveBeenCalled();
  });

  it("Aceitar manda a sugestão", async () => {
    const suggestion = { id: 4, tracking_id: 7, digest: "c".repeat(64), key: "k", schema: "", sql: "INSERT INTO t SELECT 1", tables: [], calls: 0, mean_ms: 0, max_ms: 0, rows_read: 0, status: "pending", seen_at: "2026-12-18T20:00:00+00:00" };
    const accept = vi.fn<Handler>(() => ({ ok: true, result: detail() }));
    const { view } = setup({ "tracking.detail": () => ({ ok: true, result: detail({ suggestions: [suggestion] }) }), "tracking.accept_suggestion": accept });
    await view.refresh();
    click('[data-action="accept-suggestion"]');
    await vi.waitFor(() => expect(accept).toHaveBeenCalledWith({ id: 1, tracking_id: 7, suggestion_id: 4 }));
    expect(q(".tracking-list").textContent).not.toContain("sugestão");
  });

  it("Sem fonte no servidor, diz o que falta como a aba Consultas", async () => {
    const { view } = setup({
      "tracking.sources": () => ({ ok: true, result: { ...okSource, available: false, missing: ["digest_off", "history_off"], howto: "UPDATE performance_schema.setup_consumers ..." } }),
    });
    await view.refresh();
    const missing = [...document.querySelectorAll(".tracking-missing")];
    expect(missing.map((n) => n.getAttribute("data-reason"))).toEqual(["digest_off", "history_off"]);
    expect(missing[0]?.textContent).toContain("digest de consultas está desligado");
    expect(q(".tracking-notes").textContent).toContain("UPDATE performance_schema");
  });

  it("Sem acompanhamentos, explica como começar a partir de Consultas ou Sessões", async () => {
    const { view } = setup({ "tracking.list": () => ({ ok: true, result: list({ trackings: [] }) }) });
    await view.refresh();
    expect(q(".tracking-main").textContent).toContain("aba Consultas");
    expect(q(".tracking-main").textContent).toContain("aba Sessões");
    expect(document.querySelectorAll(".tracking-item")).toHaveLength(0);
  });

  it("Avisa quando a coleta não está rodando (banco não conectado)", async () => {
    const { view } = setup({ "tracking.list": () => ({ ok: true, result: list({ collecting: false }) }) });
    await view.refresh();
    expect(q(".tracking-not-collecting").textContent).toContain("conecte");
  });

  it("Os textos seguem o idioma escolhido, sem misturar", async () => {
    const { view } = setup();
    await view.refresh();
    expectOnlyLanguageTexts(view.root);
    setLanguage("en");
    expect(q(".tracking-head").textContent).toContain("Stop tracking");
    expect(q(".tracking-cmp").textContent).toContain("faster");
    expect(q(".tracking-chart-bar h3").textContent).toBe("Each run over time");
    expectOnlyLanguageTexts(view.root);
  }, 30_000);

  it("O estado (escolha, métrica) fica guardado enquanto a tela existe e reset limpa", async () => {
    const { view } = setup();
    await view.refresh();
    expect(view.selected()).toBe(7);
    expect(view.list()?.trackings).toHaveLength(1);
    view.reset();
    expect(view.selected()).toBeNull();
    expect(view.detail()).toBeNull();
  });

  it("Funciona com o teclado: botões e escolhas são controles nativos", async () => {
    const { view } = setup();
    await view.refresh();
    for (const node of document.querySelectorAll(".tracking-head-actions button, .tracking-seg-btn, .tracking-item")) {
      expect(node.tagName).toBe("BUTTON");
      expect((node as HTMLButtonElement).tabIndex).toBeGreaterThanOrEqual(0);
    }
    expect(document.querySelector(".tracking-svg")?.getAttribute("role")).toBe("group");
    expect(document.querySelector(".tracking-svg")?.getAttribute("aria-label")).toContain("setas");
  });

  it("No PostgreSQL, linhas lidas são blocos (aproximado)", async () => {
    const d = detail({ rows_read_kind: "blocks", versions: [version({ id: 1, number: 1, role: "previous" }), version({ id: 2, number: 2, role: "current" })] });
    const { view } = setup({ "tracking.detail": () => ({ ok: true, result: d }) });
    await view.refresh();
    expect(q(".tracking-cmp").textContent).toContain("Blocos lidos");
  });
});
