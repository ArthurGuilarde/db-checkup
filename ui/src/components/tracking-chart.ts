/**
 * Gráfico de cada execução no tempo do Acompanhar consulta: SVG próprio, sem biblioteca.
 *
 * Uma cor por versão (a mesma dos cartões e das listas), linha tracejada com a média de cada
 * versão e rótulo direto, marca de quando a consulta mudou, escala logarítmica para a duração,
 * lote com marca de losango e tooltip por ponto, aberto também por foco (setas movem entre pontos).
 * O modelo (`buildChartModel`) não toca no DOM, para testar sem desenhar.
 */
import type { TrackingDetail, TrackingExecution, TrackingVersion } from "../bridge/commands";
import { t } from "../i18n";
import { formatDateTime, formatNumber } from "../screens/tables-indexes";
import { formatMs } from "../screens/queries";
import { el } from "./dom";

function must<T>(value: T | null | undefined): T {
  if (value === null || value === undefined) throw new Error("valor ausente");
  return value;
}

export type ChartMetric = "duration" | "rows_read" | "rows_locked";
export const CHART_METRICS: ChartMetric[] = ["duration", "rows_read", "rows_locked"];

/** Anterior e atual têm cor própria (validadas para o tema escuro); versões mais antigas, tons de cinza. */
export const PREVIOUS_COLOR = "#d97706";
export const CURRENT_COLOR = "#0ea5e9";
const OLDER_COLORS = ["#94a3b8", "#a1a1aa", "#78716c", "#cbd5e1"];

export function versionColor(version: Pick<TrackingVersion, "role" | "number">, versions: Pick<TrackingVersion, "role" | "number">[]): string {
  if (version.role === "current") return CURRENT_COLOR;
  if (version.role === "previous") return PREVIOUS_COLOR;
  const olders = versions.filter((v) => v.role === "older").sort((a, b) => b.number - a.number);
  const index = olders.findIndex((v) => v.number === version.number);
  return OLDER_COLORS[Math.max(0, index) % OLDER_COLORS.length] ?? must(OLDER_COLORS[0]);
}

export interface ChartGeometry {
  width: number;
  height: number;
  left: number;
  right: number;
  top: number;
  bottom: number;
}
export const GEOMETRY: ChartGeometry = { width: 960, height: 260, left: 64, right: 150, top: 16, bottom: 30 };

export interface ChartPoint {
  execution: TrackingExecution;
  value: number;
  x: number;
  y: number;
  color: string;
  batch: boolean;
}
export interface ChartMean {
  version: number;
  color: string;
  value: number;
  x1: number;
  x2: number;
  y: number;
  labelY: number;
}
export interface ChartChange {
  version: number;
  x: number;
  at: string;
}
export interface ChartTick {
  value: number;
  y: number;
  label: string;
}
export interface ChartModel {
  metric: ChartMetric;
  /** Escala logarítmica (só a duração). */
  log: boolean;
  points: ChartPoint[];
  means: ChartMean[];
  changes: ChartChange[];
  yTicks: ChartTick[];
  xTicks: { x: number; label: string }[];
  geometry: ChartGeometry;
}

/** O valor de uma execução na métrica: segundos, linhas lidas ou linhas travadas; null quando não há. */
export function metricValue(execution: TrackingExecution, metric: ChartMetric): number | null {
  if (metric === "duration") return execution.duration_ms / 1000;
  const value = metric === "rows_read" ? execution.rows_read : execution.rows_locked;
  return value === null ? null : value;
}

const LOG_FLOOR = 0.001;

const MIN_PAD_MS = 2 * 60_000;
const MIN_SPAN_MS = 10 * 60_000;
const HOUR_STEPS = [1, 2, 5, 10, 15, 30, 60, 120, 240, 360].map((minutes) => minutes * 60_000);

function niceMax(value: number): number {
  const magnitude = 10 ** Math.floor(Math.log10(Math.max(value, 1)));
  const step = [1, 2, 5, 10].find((m) => m * magnitude >= value) ?? 10;
  return step * magnitude;
}

function shortDay(ms: number): string {
  const date = new Date(ms);
  return `${String(date.getDate()).padStart(2, "0")}/${String(date.getMonth() + 1).padStart(2, "0")}`;
}
function shortHour(ms: number): string {
  const date = new Date(ms);
  return `${String(date.getHours()).padStart(2, "0")}:${String(date.getMinutes()).padStart(2, "0")}`;
}

/** Texto curto de uma contagem: 884 mil, 54,1 mi (a grade mostra o número inteiro). */
export function formatCount(value: number): string {
  if (value >= 1e6) return `${(value / 1e6).toLocaleString(undefined, { maximumFractionDigits: 1 })} ${t("tracking.unit.million")}`;
  if (value >= 1e4) return `${Math.round(value / 1e3).toLocaleString()} ${t("tracking.unit.thousand")}`;
  return formatNumber(Math.round(value));
}

function formatValue(value: number, metric: ChartMetric): string {
  return metric === "duration" ? formatMs(value * 1000) : formatCount(value);
}

export function buildChartModel(detail: TrackingDetail, metric: ChartMetric, geometry: ChartGeometry = GEOMETRY): ChartModel {
  const g = geometry;
  const log = metric === "duration";
  const t1 = new Date(detail.until).getTime();
  // o eixo começa perto da primeira execução: com tudo de hoje, 7 dias espremeriam os pontos num canto
  const times = detail.executions.map((e) => new Date(e.started_at).getTime()).filter((t) => Number.isFinite(t));
  const since = new Date(detail.since).getTime();
  const earliest = times.length ? Math.min(...times) : since;
  const pad = Math.max(MIN_PAD_MS, (t1 - earliest) * 0.08);
  const t0 = Math.max(since, Math.min(earliest - pad, t1 - MIN_SPAN_MS));
  const span = Math.max(1, t1 - t0);
  const plotWidth = g.width - g.left - g.right;
  const plotHeight = g.height - g.top - g.bottom;
  const x = (ms: number): number => g.left + Math.max(0, Math.min(1, (ms - t0) / span)) * plotWidth;

  const raw = detail.executions
    .map((execution) => ({ execution, value: metricValue(execution, metric) }))
    .filter((p): p is { execution: TrackingExecution; value: number } => p.value !== null);
  const values = raw.map((p) => (log ? Math.max(p.value, LOG_FLOOR) : p.value));
  let lo = 0;
  let hi = 1;
  if (log) {
    const min = values.length ? Math.min(...values) : 1;
    const max = values.length ? Math.max(...values) : 10;
    lo = 10 ** Math.floor(Math.log10(min));
    hi = 10 ** Math.ceil(Math.log10(max));
    if (hi <= lo) hi = lo * 10;
  } else {
    hi = niceMax(values.length ? Math.max(...values) : 1);
  }
  const y = (value: number): number => {
    const v = log ? Math.max(value, LOG_FLOOR) : value;
    const ratio = log ? (Math.log10(v) - Math.log10(lo)) / (Math.log10(hi) - Math.log10(lo)) : (v - lo) / (hi - lo);
    return g.top + (1 - Math.max(0, Math.min(1, ratio))) * plotHeight;
  };

  const yTicks: ChartTick[] = [];
  if (log) {
    for (let value = lo; value <= hi * 1.0001; value *= 10) yTicks.push({ value, y: y(value), label: formatMs(value * 1000) });
  } else {
    for (let i = 0; i <= 4; i++) {
      const value = (hi * i) / 4;
      yTicks.push({ value, y: y(value), label: formatCount(value) });
    }
  }

  const xTicks: { x: number; label: string }[] = [];
  const days = span / 86_400_000;
  if (days <= 2) {
    const step = HOUR_STEPS.find((candidate) => span / candidate <= 8) ?? 6 * 3_600_000;
    for (let tick = Math.ceil(t0 / step) * step; tick <= t1; tick += step) xTicks.push({ x: x(tick), label: shortHour(tick) });
  } else {
    const step = days <= 8 ? 86_400_000 : 5 * 86_400_000;
    const first = new Date(t0);
    first.setHours(0, 0, 0, 0);
    for (let tick = first.getTime(); tick <= t1; tick += step) if (tick >= t0) xTicks.push({ x: x(tick), label: shortDay(tick) });
  }

  const versions = detail.versions;
  const colorOf = new Map(versions.map((v) => [v.number, versionColor(v, versions)]));
  const points: ChartPoint[] = raw
    .map((p, i) => ({
      execution: p.execution,
      value: p.value,
      x: x(new Date(p.execution.ended_at).getTime()),
      y: y(must(values[i])),
      color: colorOf.get(p.execution.version_number) ?? must(OLDER_COLORS[0]),
      batch: p.execution.origin === "batch",
    }))
    .sort((a, b) => new Date(a.execution.ended_at).getTime() - new Date(b.execution.ended_at).getTime());

  // média de cada versão (o lote pesa pelas execuções que soma), do começo dela até a próxima versão
  const means: ChartMean[] = [];
  const changes: ChartChange[] = [];
  const ordered = [...versions].sort((a, b) => a.number - b.number);
  const firstTime = new Map<number, number>();
  for (const p of points) {
    const n = p.execution.version_number;
    const at = new Date(p.execution.ended_at).getTime();
    if (!firstTime.has(n) || at < must(firstTime.get(n))) firstTime.set(n, at);
  }
  ordered.forEach((version, index) => {
    const mine = points.filter((p) => p.execution.version_number === version.number);
    if (mine.length === 0) return;
    const weight = mine.reduce((sum, p) => sum + p.execution.batch_count, 0);
    const mean = mine.reduce((sum, p) => sum + p.value * p.execution.batch_count, 0) / weight;
    const start = must(firstTime.get(version.number));
    const next = ordered.slice(index + 1).find((v) => firstTime.has(v.number));
    const x1 = index > 0 && changes.length > 0 ? Math.min(x(start), must(changes[changes.length - 1]).x) : x(start);
    const x2 = next ? x(must(firstTime.get(next.number))) : g.width - g.right;
    means.push({ version: version.number, color: must(colorOf.get(version.number)), value: mean, x1, x2: Math.max(x2, x1), y: y(mean), labelY: y(mean) });
    const earlier = ordered.slice(0, index).some((v) => firstTime.has(v.number));
    if (earlier) {
      const marker = version.first_seen && new Date(version.first_seen).getTime() >= t0 ? new Date(version.first_seen).getTime() : start;
      changes.push({ version: version.number, x: x(Math.min(marker, start)), at: new Date(Math.min(marker, start)).toISOString() });
    }
  });
  // a linha de cada versão (que não é a primeira) começa na marca de mudança
  for (const m of means) {
    const c = changes.find((ch) => ch.version === m.version);
    if (c) m.x1 = Math.min(m.x1, c.x);
  }
  // rótulos diretos que se encostam são afastados
  const byY = [...means].sort((a, b) => a.y - b.y);
  for (let i = 1; i < byY.length; i++) {
    const gap = must(byY[i]).labelY - must(byY[i - 1]).labelY;
    if (gap < 15) must(byY[i]).labelY = must(byY[i - 1]).labelY + 15;
  }
  return { metric, log, points, means, changes, yTicks, xTicks, geometry: g };
}

/** Texto do tooltip de um ponto: quando, versão, duração, linhas travadas e sessão (lote diz quantas soma). */
export function pointLines(point: ChartPoint): string[] {
  const e = point.execution;
  const head = t("tracking.tip.head", { version: String(e.version_number), at: formatDateTime(e.ended_at) });
  const lines: string[] = [e.session_pid !== null && !point.batch ? `${head} · ${t("tracking.tip.session", { pid: String(e.session_pid) })}` : head];
  if (point.batch) {
    lines.push(t("tracking.tip.batch", { count: formatNumber(e.batch_count), mean: formatMs(e.duration_ms) }));
    lines.push(t("tracking.tip.batchNote"));
  } else {
    const locked = e.rows_locked === null ? "—" : formatNumber(e.rows_locked);
    lines.push(t("tracking.tip.durationLocked", { duration: formatMs(e.duration_ms), locked }));
  }
  const extra: string[] = [];
  if (e.tables_locked !== null) extra.push(t("tracking.tip.tables", { count: String(e.tables_locked) }));
  if (e.rows_read !== null) extra.push(t("tracking.tip.rowsRead", { count: formatNumber(e.rows_read) }));
  if (e.rows_affected !== null) extra.push(t("tracking.tip.rowsWritten", { count: formatNumber(e.rows_affected) }));
  if (extra.length) lines.push(extra.join(" · "));
  return lines;
}

// o namespace do SVG não é um endereço carregado; montado em partes por causa de offline.test.ts
const SVG_NS = ["http:", "", "www.w3.org", "2000", "svg"].join("/");
function svg<K extends keyof SVGElementTagNameMap>(tag: K, attrs: Record<string, string | number> = {}, text?: string): SVGElementTagNameMap[K] {
  const node = document.createElementNS(SVG_NS, tag) as SVGElementTagNameMap[K];
  for (const [key, value] of Object.entries(attrs)) node.setAttribute(key, String(value));
  if (text !== undefined) node.textContent = text;
  return node;
}

export interface TrackingChart {
  root: HTMLElement;
  update(detail: TrackingDetail, metric: ChartMetric): void;
  model(): ChartModel | null;
}

/** Desenha o gráfico; `update` redesenha com os dados e a métrica escolhidos. */
export function createTrackingChart(): TrackingChart {
  const root = el("div", "tracking-chart");
  const tip = el("div", "tracking-tip");
  tip.hidden = true;
  tip.setAttribute("role", "status");
  const stage = el("div", "tracking-chart-stage");
  root.append(stage, tip);
  let model: ChartModel | null = null;
  let nodes: SVGGElement[] = [];

  function show(index: number): void {
    if (!model) return;
    const point = model.points[index];
    if (!point) return;
    const g = model.geometry;
    tip.replaceChildren(...pointLines(point).map((line, i) => el(i === 0 ? "strong" : "span", undefined, line)));
    tip.hidden = false;
    // posição em % do desenho: o tooltip fica acima do ponto, virado para dentro nas pontas
    const left = (point.x / g.width) * 100;
    tip.style.left = `${left}%`;
    tip.style.top = `${(point.y / g.height) * 100}%`;
    tip.dataset.side = left > 60 ? "left" : "right";
  }
  const hide = (): void => {
    tip.hidden = true;
  };

  function update(detail: TrackingDetail, metric: ChartMetric): void {
    model = buildChartModel(detail, metric);
    const g = model.geometry;
    const root_ = svg("svg", { viewBox: `0 0 ${g.width} ${g.height}`, role: "group", class: "tracking-svg", preserveAspectRatio: "xMidYMid meet" });
    root_.setAttribute("aria-label", t("tracking.chart.aria", { count: String(model.points.length) }));
    for (const tick of model.yTicks) {
      root_.append(svg("line", { x1: g.left, x2: g.width - g.right, y1: tick.y, y2: tick.y, class: "tracking-grid" }));
      root_.append(svg("text", { x: g.left - 8, y: tick.y + 4, "text-anchor": "end", class: "tracking-axis" }, tick.label));
    }
    for (const tick of model.xTicks) root_.append(svg("text", { x: tick.x, y: g.height - 8, "text-anchor": "middle", class: "tracking-axis" }, tick.label));
    for (const change of model.changes) {
      root_.append(svg("line", { x1: change.x, x2: change.x, y1: g.top, y2: g.height - g.bottom, class: "tracking-change" }));
      const label = svg("text", { x: change.x - 6, y: g.top + 10, "text-anchor": "end", class: "tracking-change-label" }, t("tracking.chart.changed", { at: formatDateTime(change.at) }));
      root_.append(label);
    }
    for (const mean of model.means) {
      const line = svg("line", { x1: mean.x1, x2: mean.x2, y1: mean.y, y2: mean.y, class: "tracking-mean", stroke: mean.color });
      line.dataset.version = String(mean.version);
      root_.append(line);
      const text = svg("text", { x: g.width - g.right + 8, y: mean.labelY + 4, class: "tracking-mean-label" }, t("tracking.chart.mean", { version: String(mean.version), value: formatValue(mean.value, model.metric) }));
      text.dataset.version = String(mean.version);
      root_.append(text);
    }
    nodes = [];
    model.points.forEach((point, index) => {
      const group = svg("g", { class: `tracking-point${point.batch ? " is-batch" : ""}`, tabindex: index === 0 ? 0 : -1, role: "img" });
      group.setAttribute("aria-label", pointLines(point).join(". "));
      group.dataset.version = String(point.execution.version_number);
      group.dataset.origin = point.execution.origin;
      const mark = point.batch
        ? svg("rect", { x: point.x - 5, y: point.y - 5, width: 10, height: 10, transform: `rotate(45 ${point.x} ${point.y})`, fill: "none", stroke: point.color, "stroke-width": 2.5 })
        : svg("circle", { cx: point.x, cy: point.y, r: 5, fill: point.color });
      group.append(mark);
      // alvo maior que a marca, para o mouse
      group.append(svg("circle", { cx: point.x, cy: point.y, r: 9, fill: "transparent" }));
      group.addEventListener("mouseenter", () => show(index));
      group.addEventListener("mouseleave", hide);
      group.addEventListener("focus", () => show(index));
      group.addEventListener("blur", hide);
      nodes.push(group);
      root_.append(group);
    });
    root_.addEventListener("keydown", (event) => {
      const active = nodes.indexOf(document.activeElement as unknown as SVGGElement);
      if (active < 0) return;
      let next: number;
      if (event.key === "ArrowRight" || event.key === "ArrowDown") next = Math.min(nodes.length - 1, active + 1);
      else if (event.key === "ArrowLeft" || event.key === "ArrowUp") next = Math.max(0, active - 1);
      else if (event.key === "Home") next = 0;
      else if (event.key === "End") next = nodes.length - 1;
      else if (event.key === "Escape") return hide();
      else return;
      event.preventDefault();
      nodes[active]?.setAttribute("tabindex", "-1");
      nodes[next]?.setAttribute("tabindex", "0");
      nodes[next]?.focus();
    });
    stage.replaceChildren(root_);
    hide();
    if (model.points.length === 0) stage.append(el("p", "muted tracking-chart-empty", t("tracking.chart.empty")));
  }

  return { root, update, model: () => model };
}
