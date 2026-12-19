import { afterEach, describe, expect, it } from "vitest";
import { setLanguage } from "../i18n";
import { detail, execution } from "../test/tracking-fixtures";
import { buildChartModel, createTrackingChart, CURRENT_COLOR, PREVIOUS_COLOR, versionColor } from "./tracking-chart";

function must<T>(value: T | null | undefined): T {
  if (value === null || value === undefined) throw new Error("valor ausente");
  return value;
}

afterEach(() => {
  setLanguage("pt");
  document.body.replaceChildren();
});

describe("gráfico do Acompanhar consulta", () => {
  it("Uma cor por versão, a mesma nos pontos e nas médias", () => {
    const model = buildChartModel(detail(), "duration");
    const colors = new Map(model.points.map((p) => [p.execution.version_number, p.color]));
    expect(colors.get(1)).toBe(PREVIOUS_COLOR);
    expect(colors.get(2)).toBe(CURRENT_COLOR);
    expect(model.means.map((m) => [m.version, m.color])).toEqual([
      [1, PREVIOUS_COLOR],
      [2, CURRENT_COLOR],
    ]);
  });

  it("Com tudo na última hora, o eixo começa perto da primeira execução e marca horas, não dias", () => {
    const d = detail({
      since: "2026-12-11T20:00:00+00:00",
      until: "2026-12-18T20:12:00+00:00",
      executions: [
        execution({ id: 1, version_number: 1, started_at: "2026-12-18T20:08:40+00:00", ended_at: "2026-12-18T20:09:10+00:00", duration_ms: 29000 }),
        execution({ id: 2, version_number: 2, started_at: "2026-12-18T20:11:40+00:00", ended_at: "2026-12-18T20:11:40+00:00", duration_ms: 104 }),
      ],
    });
    const model = buildChartModel(d, "duration");
    const xs = model.points.map((p) => p.x);
    // os dois pontos não ficam colados: a distância entre eles ocupa boa parte da largura
    expect(Math.abs(must(xs[1]) - must(xs[0]))).toBeGreaterThan(100);
    expect(model.xTicks.length).toBeGreaterThan(1);
    expect(model.xTicks.every((t) => /^\d{2}:\d{2}$/.test(t.label))).toBe(true);
  });

  it("Mais de duas versões: as antigas ficam em cinza e a anterior e a atual mantêm a cor", () => {
    const d = detail();
    d.versions = [
      { ...must(d.versions[0]), id: 9, number: 1, role: "older" },
      { ...must(d.versions[0]), id: 1, number: 2, role: "previous" },
      { ...must(d.versions[1]), id: 2, number: 3, role: "current" },
    ];
    expect(versionColor(must(d.versions[0]), d.versions)).not.toBe(PREVIOUS_COLOR);
    expect(versionColor(must(d.versions[0]), d.versions)).not.toBe(CURRENT_COLOR);
    expect(versionColor(must(d.versions[1]), d.versions)).toBe(PREVIOUS_COLOR);
    expect(versionColor(must(d.versions[2]), d.versions)).toBe(CURRENT_COLOR);
  });

  it("A duração usa escala logarítmica (5 s e 5 h cabem juntos, com marcas de década)", () => {
    const model = buildChartModel(detail(), "duration");
    expect(model.log).toBe(true);
    const fast = must(model.points.find((p) => p.execution.version_number === 2));
    const slow = must(model.points.find((p) => p.execution.version_number === 1));
    expect(fast.y).toBeGreaterThan(slow.y);
    // as marcas são potências de 10 em segundos, em intervalos iguais
    const gaps = model.yTicks.slice(1).map((tick, i) => must(model.yTicks[i]).y - tick.y);
    expect(gaps.length).toBeGreaterThan(2);
    for (const gap of gaps) expect(gap).toBeCloseTo(must(gaps[0]), 5);
    // linhas lidas não usam log
    expect(buildChartModel(detail(), "rows_read").log).toBe(false);
  });

  it("Média tracejada de cada versão e marca de mudança entre elas", () => {
    const model = buildChartModel(detail(), "duration");
    const first = must(model.means.find((m) => m.version === 1));
    expect(first.value).toBeCloseTo(18_000, 0);
    expect(model.changes).toHaveLength(1);
    expect(must(model.changes[0]).version).toBe(2);
    const second = must(model.means.find((m) => m.version === 2));
    expect(second.x1).toBeLessThanOrEqual(must(model.changes[0]).x + 0.001);
    // a linha da anterior vai até a mudança
    expect(first.x2).toBeGreaterThan(first.x1);
  });

  it("A média pesa o lote pelas execuções que ele soma; lote tem marca própria", () => {
    const d = detail({
      executions: [
        execution({ id: 5, version_number: 2, ended_at: "2026-12-18T20:00:00+00:00", origin: "batch", batch_count: 9, duration_ms: 1000 }),
        execution({ id: 4, version_number: 2, ended_at: "2026-12-18T19:30:00+00:00", origin: "execution", duration_ms: 11_000 }),
      ],
    });
    const model = buildChartModel(d, "duration");
    expect(must(model.means[0]).value).toBeCloseTo((9 * 1 + 11) / 10, 5);
    expect(model.points.filter((p) => p.batch)).toHaveLength(1);
  });

  it("Linhas travadas ignora execuções sem esse dado", () => {
    const d = detail({ executions: [execution({ id: 1, version_number: 2, ended_at: "2026-12-18T19:00:00+00:00", rows_locked: null })] });
    expect(buildChartModel(d, "rows_locked").points).toEqual([]);
  });

  it("Passar o mouse ou focar um ponto mostra quando, versão, duração, linhas travadas e sessão", () => {
    const chart = createTrackingChart();
    document.body.append(chart.root);
    chart.update(detail(), "duration");
    const points = [...chart.root.querySelectorAll<SVGGElement>(".tracking-point")];
    expect(points).toHaveLength(3);
    const tip = must(chart.root.querySelector<HTMLElement>(".tracking-tip"));
    expect(tip.hidden).toBe(true);
    const current = must(points.find((p) => p.dataset.version === "2"));
    current.dispatchEvent(new FocusEvent("focus"));
    expect(tip.hidden).toBe(false);
    expect(tip.textContent).toContain("v2");
    expect(tip.textContent).toContain("5.0 s");
    expect(tip.textContent).toContain("884.223");
    expect(tip.textContent).toContain("sessão 7571647");
    current.dispatchEvent(new FocusEvent("blur"));
    expect(tip.hidden).toBe(true);
    current.dispatchEvent(new MouseEvent("mouseenter"));
    expect(tip.hidden).toBe(false);
    setLanguage("en");
    chart.update(detail(), "duration");
    must(points[0]).dispatchEvent(new FocusEvent("focus"));
    expect(tip.textContent).toContain("session");
  });

  it("Lote aparece com marca diferente e diz quantas execuções soma", () => {
    const chart = createTrackingChart();
    document.body.append(chart.root);
    chart.update(detail({ executions: [execution({ id: 5, version_number: 2, ended_at: "2026-12-18T20:00:00+00:00", origin: "batch", batch_count: 9, duration_ms: 2000 })] }), "duration");
    const point = must(chart.root.querySelector<SVGGElement>(".tracking-point"));
    expect(point.classList.contains("is-batch")).toBe(true);
    expect(point.querySelector("rect")).not.toBeNull();
    point.dispatchEvent(new FocusEvent("focus"));
    expect(must(chart.root.querySelector(".tracking-tip")).textContent).toContain("lote de 9 execuções");
  });

  it("As setas andam entre os pontos pelo teclado", () => {
    const chart = createTrackingChart();
    document.body.append(chart.root);
    chart.update(detail(), "duration");
    const points = [...chart.root.querySelectorAll<SVGGElement>(".tracking-point")];
    expect(points.filter((p) => p.getAttribute("tabindex") === "0")).toHaveLength(1);
    must(points[0]).focus();
    const svg = must(chart.root.querySelector("svg"));
    svg.dispatchEvent(new KeyboardEvent("keydown", { key: "ArrowRight", bubbles: true }));
    expect(document.activeElement).toBe(points[1]);
    svg.dispatchEvent(new KeyboardEvent("keydown", { key: "End", bubbles: true }));
    expect(document.activeElement).toBe(points[2]);
    svg.dispatchEvent(new KeyboardEvent("keydown", { key: "Home", bubbles: true }));
    expect(document.activeElement).toBe(points[0]);
  });

  it("Rótulo direto da média ao lado da linha, com o número", () => {
    const chart = createTrackingChart();
    document.body.append(chart.root);
    chart.update(detail(), "duration");
    const labels = [...chart.root.querySelectorAll(".tracking-mean-label")].map((n) => n.textContent);
    expect(labels).toEqual(["v1 média 5 h 0 min", "v2 média 5.0 s"]);
    expect(chart.root.querySelector(".tracking-change-label")?.textContent).toContain("consulta mudou");
  });
});
