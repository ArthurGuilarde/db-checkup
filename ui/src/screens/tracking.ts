import { Pause, Pencil, Play, Plus, RefreshCw, Square } from "lucide";
import type { BridgeClient } from "../bridge/client";
import type {
  ConnectionRecord,
  TrackingDetail,
  TrackingExecution,
  TrackingHours,
  TrackingListResult,
  TrackingSourceStatus,
  TrackingSummary,
  TrackingVersion,
} from "../bridge/commands";
import { createDataGrid } from "../components/data-grid";
import { openDialog } from "../components/dialog";
import { el } from "../components/dom";
import { icon } from "../components/icons";
import { createLoadingArea, withLoadingArea } from "../components/loading";
import { diagnosticsModule } from "../components/table-export";
import { showToast } from "../components/toast";
import { diffTexts, sameText, type DiffPart } from "../components/tracking-diff";
import {
  CHART_METRICS,
  createTrackingChart,
  formatCount,
  versionColor,
  type ChartMetric,
} from "../components/tracking-chart";
import { bind, bindText, t, type MessageKey } from "../i18n";
import { renderError } from "./connections";
import { formatMs, summarizeSql } from "./queries";
import { formatDateTime, formatNumber } from "./tables-indexes";

function must<T>(value: T | null | undefined): T {
  if (value === null || value === undefined) throw new Error("valor ausente");
  return value;
}

export const TRACKING_HOURS: TrackingHours[] = [24, 168, 720];
const HOURS_KEY: Record<TrackingHours, MessageKey> = {
  24: "tracking.period.h24",
  168: "tracking.period.d7",
  720: "tracking.period.d30",
};
const METRIC_KEY: Record<ChartMetric, MessageKey> = {
  duration: "tracking.metric.duration",
  rows_read: "tracking.metric.rowsRead",
  rows_locked: "tracking.metric.rowsLocked",
};

export interface TrackingDeps {
  connectionId: () => number;
  connection: (id: number) => ConnectionRecord | undefined;
  askPassword: (record: ConnectionRecord) => Promise<string | null>;
  /** "Ver em Consultas" e "Acompanhar consulta…": abre a aba Consultas, filtrando a tabela quando houver. */
  openQueries?: (table: string | null) => void;
}

export interface TrackingView {
  root: HTMLElement;
  refresh(): Promise<TrackingListResult | null>;
  /** Escolhe um acompanhamento (depois de criar um, por exemplo) e carrega o detalhe. */
  select(trackingId: number): Promise<void>;
  reset(): void;
  list(): TrackingListResult | null;
  detail(): TrackingDetail | null;
  selected(): number | null;
}

/** Variação em % como "98% menos" ou "12% mais" (quanto a atual mudou em relação à anterior). */
export function changeText(pct: number | null, less: MessageKey, more: MessageKey): string | null {
  if (pct === null) return null;
  const rounded = Math.round(Math.abs(pct));
  if (rounded === 0) return null;
  return t(pct < 0 ? less : more, { pct: formatNumber(rounded) });
}

/** Rótulo e dados do cartão de comparação da versão atual. */
export function gainText(detail: TrackingDetail): { big: string; lines: string[]; warning: string | null; direction: string | null } {
  const c = detail.comparison;
  const current = detail.versions.find((v) => v.role === "current");
  const lines: string[] = [];
  if (!c.available || c.ratio === null || c.direction === null) {
    return { big: t("tracking.gain.none"), lines, warning: null, direction: null };
  }
  const factor = c.ratio >= 1 ? c.ratio : 1 / c.ratio;
  const formatted = factor >= 10 ? formatNumber(Math.round(factor)) : factor.toLocaleString(undefined, { maximumFractionDigits: 1 });
  const big = c.direction === "same" ? t("tracking.gain.same") : t(c.direction === "faster" ? "tracking.gain.faster" : "tracking.gain.slower", { ratio: formatted });
  const reads = changeText(c.rows_read_pct, "tracking.gain.lessRows", "tracking.gain.moreRows");
  const locked = changeText(c.rows_locked_pct, "tracking.gain.lessLocked", "tracking.gain.moreLocked");
  if (reads) lines.push(reads);
  if (locked) lines.push(locked);
  const count = current?.stats.executions ?? 0;
  const warning = c.low_sample ? t("tracking.gain.lowSample", { version: String(c.current_number ?? ""), count: String(count) }) : null;
  return { big, lines, warning, direction: c.direction };
}

function diffBox(parts: DiffPart[]): HTMLElement {
  const box = el("pre", "tracking-diff-text");
  for (const part of parts) box.append(part.changed ? el("mark", "tracking-diff-changed", part.text) : part.text);
  return box;
}

/** Aba Acompanhar do Diagnóstico: lista, cartões por versão, gráfico, o que mudou, versões e execuções. */
export function createTrackingView(client: BridgeClient, deps: TrackingDeps): TrackingView {
  let list: TrackingListResult | null = null;
  let detail: TrackingDetail | null = null;
  let source: TrackingSourceStatus | null = null;
  let selected: number | null = null;
  let metric: ChartMetric = "duration";
  let hours: TrackingHours = 168;
  let readAt: Date | null = null;
  const typed = new Map<number, string>();

  const refreshButton = el("button", "btn btn-primary", icon(RefreshCw), bindText(el("span"), "tracking.refresh"));
  refreshButton.type = "button";
  refreshButton.dataset.action = "refresh-tracking";
  refreshButton.addEventListener("click", () => void view.refresh());
  const readNote = el("span", "ti-read-at muted");
  const loading = createLoadingArea({ timeoutMs: 60_000, onRetry: () => void view.refresh() });
  const status = el("div", "tracking-status");
  status.hidden = true;
  const notes = el("div", "tracking-notes");
  const listBox = el("aside", "card tracking-list");
  const mainBox = el("div", "tracking-main");
  const screen = el("div", "tracking-screen", listBox, mainBox);
  loading.content.append(notes, screen);

  const chart = createTrackingChart();
  const colors = (): TrackingVersion[] => detail?.versions ?? [];
  const colorOf = (n: number): string => {
    const v = colors().find((x) => x.number === n);
    return v ? versionColor(v, colors()) : "#94a3b8";
  };
  const pill = (n: number): HTMLElement => {
    const dotNode = el("span", "tracking-dot");
    dotNode.style.background = colorOf(n);
    return el("span", "tracking-pill", dotNode, `v${n}`);
  };

  const executionGrid = createDataGrid<TrackingExecution>({
    id: "tracking-executions",
    exportOrigin: () => ({ module: diagnosticsModule("tracking"), table: t("tableExport.tables.trackingExecutions") }),
    exportClient: client,
    columns: [
      { key: "when", label: "tracking.col.when", value: (e) => e.ended_at, render: (e) => formatDateTime(e.ended_at) },
      { key: "version", label: "tracking.col.version", value: (e) => e.version_number, exportValue: (e) => `v${e.version_number}`, render: (e) => pill(e.version_number) },
      { key: "duration", label: "tracking.col.duration", numeric: true, value: (e) => e.duration_ms, exportValue: (e) => e.duration_ms, render: (e) => formatMs(e.duration_ms) },
      { key: "seconds", label: "tracking.col.seconds", numeric: true, value: (e) => Math.round(e.duration_ms / 1000), render: (e) => `${formatNumber(Math.round(e.duration_ms / 1000))} s` },
      { key: "read", label: "tracking.col.rowsRead", numeric: true, value: (e) => e.rows_read, render: (e) => (e.rows_read === null ? "—" : formatNumber(e.rows_read)) },
      { key: "sent", label: "tracking.col.rowsSent", numeric: true, value: (e) => e.rows_sent, render: (e) => (e.rows_sent === null ? "—" : formatNumber(e.rows_sent)) },
      { key: "written", label: "tracking.col.rowsWritten", numeric: true, value: (e) => e.rows_affected, render: (e) => (e.rows_affected === null ? "—" : formatNumber(e.rows_affected)) },
      { key: "locked", label: "tracking.col.rowsLocked", numeric: true, value: (e) => e.rows_locked, render: (e) => (e.rows_locked === null ? "—" : formatNumber(e.rows_locked)) },
      { key: "tables", label: "tracking.col.tablesLocked", numeric: true, value: (e) => e.tables_locked, render: (e) => (e.tables_locked === null ? "—" : formatNumber(e.tables_locked)) },
      { key: "session", label: "tracking.col.session", numeric: true, value: (e) => e.session_pid, render: (e) => (e.session_pid === null ? "—" : String(e.session_pid)) },
      {
        key: "origin",
        label: "tracking.col.origin",
        value: (e) => e.origin,
        exportValue: (e) => (e.origin === "batch" ? `batch (${e.batch_count})` : e.origin),
        render: (e) => (e.origin === "batch" ? t("tracking.origin.batch", { count: formatNumber(e.batch_count) }) : t(`tracking.origin.${e.origin}` as MessageKey)),
      },
    ],
    rowKey: (e) => String(e.id),
    defaultSort: { key: "when", dir: "desc" },
    defaultHidden: ["sent", "seconds"],
    rowClass: (e) => (e.origin === "batch" ? "tracking-row-batch" : undefined),
    rowSignature: (e) => JSON.stringify([e, detail?.versions.map((v) => v.role)]),
  });

  const versionGrid = createDataGrid<TrackingVersion>({
    id: "tracking-versions",
    exportOrigin: () => ({ module: diagnosticsModule("tracking"), table: t("tableExport.tables.trackingVersions") }),
    exportClient: client,
    columns: [
      { key: "version", label: "tracking.col.version", value: (v) => v.number, exportValue: (v) => `v${v.number} ${v.role}`, render: (v) => el("span", "tracking-pill", pillDot(versionColor(v, colors())), t("tracking.version.label", { number: String(v.number), role: t(`tracking.role.${v.role}` as MessageKey) })) },
      { key: "digest", label: "tracking.col.digest", value: (v) => v.digest, render: (v) => el("code", undefined, v.digest ? v.digest.slice(0, 8) : "—") },
      { key: "from", label: "tracking.col.from", value: (v) => v.first_seen, render: (v) => (v.first_seen ? formatDateTime(v.first_seen) : "—") },
      { key: "to", label: "tracking.col.to", value: (v) => (v.role === "current" ? "9999" : v.last_seen), exportValue: (v) => v.last_seen, render: (v) => (v.role === "current" ? t("tracking.now") : v.last_seen ? formatDateTime(v.last_seen) : "—") },
      { key: "executions", label: "tracking.col.executions", numeric: true, value: (v) => v.stats.executions, render: (v) => formatNumber(v.stats.executions) },
      {
        key: "actions",
        label: "tracking.col.actions",
        noExport: true,
        value: () => null,
        render: (v) => {
          const link = el("button", "btn btn-small btn-quiet", bindText(el("span"), "tracking.seeInQueries"));
          link.type = "button";
          link.dataset.action = "see-in-queries";
          link.addEventListener("click", () => deps.openQueries?.(v.tables[0]?.name ?? null));
          return link;
        },
      },
    ],
    rowKey: (v) => String(v.id),
    defaultSort: { key: "version", dir: "desc" },
    rowSignature: (v) => JSON.stringify([v, colors().length]),
  });

  function pillDot(color: string): HTMLElement {
    const node = el("span", "tracking-dot");
    node.style.background = color;
    return node;
  }

  const root = el(
    "div",
    "tracking-view",
    el("div", "ti-header", refreshButton, readNote),
    bindText(el("p", "muted lock-intro"), "tracking.intro"),
    status,
    loading.root,
  );
  bind(root, () => {
    if (list) render();
  });

  // --- chamadas -----------------------------------------------------------------------------

  async function loadList(): Promise<TrackingListResult | null> {
    const res = await client.call("tracking.list", { id: deps.connectionId() });
    if (!res.ok) {
      renderError(status, res.error);
      status.hidden = false;
      return null;
    }
    status.hidden = true;
    return res.result;
  }

  async function loadDetail(): Promise<void> {
    if (selected === null) {
      detail = null;
      return;
    }
    const res = await client.call("tracking.detail", { id: deps.connectionId(), tracking_id: selected, hours });
    if (!res.ok) {
      if (res.error.code === "tracking_not_found") selected = null;
      else showToast(t("tracking.loadFailed", { message: res.error.message }), { kind: "error", durationMs: 8000 });
      detail = null;
      return;
    }
    detail = res.result;
  }

  async function loadSource(): Promise<void> {
    const id = deps.connectionId();
    const saved = typed.get(id);
    let res = await client.call("tracking.sources", saved === undefined ? { id } : { id, password: saved });
    if (!res.ok && res.error.code === "password_required") {
      const record = deps.connection(id);
      const asked = record ? await deps.askPassword(record) : null;
      if (asked !== null) {
        typed.set(id, asked);
        res = await client.call("tracking.sources", { id, password: asked });
      }
    }
    source = res.ok ? res.result : null;
  }

  async function action(
    command: "tracking.pause" | "tracking.resume" | "tracking.rename" | "tracking.delete",
    extra: Record<string, unknown>,
  ): Promise<boolean> {
    const res = await (client.call as (c: string, p: unknown) => Promise<{ ok: boolean; result?: TrackingListResult; error?: { message: string } }>)(command, {
      id: deps.connectionId(),
      tracking_id: selected,
      ...extra,
    });
    if (!res.ok || !res.result) {
      showToast(t("tracking.actionFailed", { message: res.error?.message ?? "" }), { kind: "error", durationMs: 8000 });
      return false;
    }
    list = res.result;
    return true;
  }

  async function detailAction(command: "tracking.accept_suggestion" | "tracking.ignore_suggestion" | "tracking.remove_version", extra: Record<string, unknown>): Promise<void> {
    const res = await (client.call as (c: string, p: unknown) => Promise<{ ok: boolean; result?: TrackingDetail; error?: { message: string } }>)(command, {
      id: deps.connectionId(),
      tracking_id: selected,
      ...extra,
    });
    if (!res.ok || !res.result) {
      showToast(t("tracking.actionFailed", { message: res.error?.message ?? "" }), { kind: "error", durationMs: 8000 });
      return;
    }
    detail = res.result;
    list = (await loadList()) ?? list;
    render();
  }

  // --- partes da tela -----------------------------------------------------------------------

  function summaryItem(item: TrackingSummary): HTMLElement {
    const name = el("button", "tracking-item", el("b", undefined, item.name));
    name.type = "button";
    name.dataset.action = "select-tracking";
    name.dataset.trackingId = String(item.id);
    name.setAttribute("aria-pressed", String(item.id === selected));
    const meta = el("span", "muted");
    bind(meta, (n) => (n.textContent = t("tracking.list.meta", { versions: formatNumber(item.versions), executions: formatNumber(item.executions) })));
    const state = el("span", `tracking-rec ${item.active ? "on" : "off"}`);
    bind(state, (n) => (n.textContent = t(item.active ? "tracking.state.recording" : "tracking.state.paused")));
    name.append(meta, state);
    if (item.pending_suggestions > 0) {
      const badge = el("span", "tracking-badge");
      bind(badge, (n) => (n.textContent = t("tracking.list.suggestions", { count: String(item.pending_suggestions) })));
      name.append(badge);
    }
    if (item.id === selected) name.classList.add("selected");
    name.addEventListener("click", () => void view.select(item.id));
    return name;
  }

  function renderList(): void {
    const items = list?.trackings ?? [];
    const add = el("button", "btn btn-small", icon(Plus), bindText(el("span"), "tracking.list.new"));
    add.type = "button";
    add.dataset.action = "new-tracking";
    add.addEventListener("click", () => deps.openQueries?.(null));
    listBox.replaceChildren(
      bindText(el("h4"), "tracking.list.title"),
      ...(items.length ? items.map(summaryItem) : []),
      ...(items.length === 0 ? [bindText(el("p", "muted"), "tracking.list.empty")] : []),
      add,
    );
  }

  function renderNotes(): void {
    const out: HTMLElement[] = [];
    if (source) {
      for (const code of source.missing) {
        const note = el("p", "rules-warning tracking-missing", t(`tracking.missing.${code}` as MessageKey));
        note.dataset.reason = code;
        out.push(note);
      }
      if (source.howto) out.push(el("p", "muted", t("tracking.howto", { howto: source.howto })));
      for (const code of source.notes) out.push(el("p", "muted tracking-source-note", t(`tracking.sourceNote.${code}` as MessageKey)));
    }
    if (list) {
      out.push(el("p", "muted tracking-interval", t("tracking.interval", { seconds: String(list.interval_seconds) })));
      if (!list.collecting && list.trackings.some((x) => x.active)) out.push(el("p", "rules-warning tracking-not-collecting", t("tracking.notCollecting")));
      for (const code of list.collector?.notes ?? []) {
        if (source?.missing.includes(code)) continue;
        if (code === "no_digest") out.push(el("p", "muted", t("tracking.sourceNote.no_digest")));
      }
    }
    notes.replaceChildren(...out);
  }

  function versionCard(v: TrackingVersion): HTMLElement {
    const color = versionColor(v, colors());
    const card = el("section", "card tracking-card");
    card.style.borderLeft = `4px solid ${color}`;
    card.dataset.version = String(v.number);
    const s = v.stats;
    const head = el("div", "tracking-card-head", pillDot(color), el("strong", undefined, t("tracking.version.label", { number: String(v.number), role: t(`tracking.role.${v.role}` as MessageKey) })));
    const range = [v.digest ? t("tracking.meta.digest", { digest: v.digest.slice(0, 8) }) : null, v.first_seen ? `${formatDateTime(v.first_seen)}${v.role === "current" ? "" : v.last_seen ? ` – ${formatDateTime(v.last_seen)}` : ""}` : null, t(s.executions === 1 ? "tracking.meta.executionOne" : "tracking.meta.executionMany", { count: formatNumber(s.executions) })].filter(Boolean);
    const sub = el("small", "muted", range.join(" · "));
    const kv = (label: MessageKey, value: string, note: string): HTMLElement => el("div", "tracking-kv-item", bindText(el("span"), label), el("b", undefined, value), el("em", undefined, note));
    const readsNote = detail?.rows_read_kind === "blocks" ? t("tracking.card.blocksNote") : t("tracking.card.perExecution");
    const grid = el(
      "div",
      "tracking-kv",
      kv("tracking.card.mean", s.mean_ms === null ? "—" : formatMs(s.mean_ms), s.max_ms === null ? "" : t("tracking.card.max", { value: formatMs(s.max_ms) })),
      kv(detail?.rows_read_kind === "blocks" ? "tracking.card.blocks" : "tracking.card.rowsRead", s.rows_read_avg === null ? "—" : formatCount(s.rows_read_avg), readsNote),
      kv("tracking.card.locked", s.rows_locked_max === null ? "—" : formatNumber(s.rows_locked_max), s.tables_locked_max === null ? t("tracking.card.noLocks") : t("tracking.card.tables", { count: String(s.tables_locked_max) })),
    );
    card.append(head, sub, grid);
    if (s.source === "imported") card.append(el("small", "muted tracking-imported", t("tracking.card.imported")));
    if (s.batched > 0) card.append(el("small", "muted tracking-batched", t("tracking.card.batched", { count: formatNumber(s.batched) })));
    return card;
  }

  function gainCard(): HTMLElement {
    const g = gainText(must(detail));
    const card = el("section", "card tracking-card tracking-gain");
    card.dataset.direction = g.direction ?? "none";
    const c = must(detail).comparison;
    if (c.available) card.append(el("span", "muted", t("tracking.gain.compared", { current: String(c.current_number), previous: String(c.previous_number) })));
    card.append(el("div", "tracking-big", g.big), ...g.lines.map((line) => el("span", "muted", line)));
    if (g.warning) card.append(el("span", "tracking-warning", `⚠ ${g.warning}`));
    return card;
  }

  function suggestionsCard(d: TrackingDetail): HTMLElement | null {
    if (d.suggestions.length === 0) return null;
    const card = el("section", "card tracking-suggestions", bindText(el("h3"), "tracking.suggest.title"), bindText(el("p", "muted"), "tracking.suggest.intro"));
    for (const s of d.suggestions) {
      const accept = el("button", "btn btn-small btn-primary", bindText(el("span"), "tracking.suggest.accept"));
      accept.type = "button";
      accept.dataset.action = "accept-suggestion";
      accept.addEventListener("click", () => void detailAction("tracking.accept_suggestion", { suggestion_id: s.id }));
      const ignore = el("button", "btn btn-small", bindText(el("span"), "tracking.suggest.ignore"));
      ignore.type = "button";
      ignore.dataset.action = "ignore-suggestion";
      ignore.addEventListener("click", () => void detailAction("tracking.ignore_suggestion", { suggestion_id: s.id }));
      const sql = el("code", "tracking-sql", summarizeSql(s.sql, 140));
      sql.title = s.sql;
      card.append(el("div", "tracking-suggestion", sql, el("span", "muted", t("tracking.meta.digest", { digest: s.digest.slice(0, 8) })), el("span", "tracking-suggestion-actions", accept, ignore)));
    }
    return card;
  }

  function chartCard(d: TrackingDetail): HTMLElement {
    const seg = <T extends string | number>(values: T[], current: T, label: (v: T) => MessageKey, onPick: (v: T) => void, name: string): HTMLElement => {
      const group = el("div", "tracking-seg");
      group.setAttribute("role", "group");
      group.dataset.group = name;
      for (const value of values) {
        const b = el("button", "tracking-seg-btn", bindText(el("span"), label(value)));
        b.type = "button";
        b.dataset.value = String(value);
        b.setAttribute("aria-pressed", String(value === current));
        b.addEventListener("click", () => onPick(value));
        group.append(b);
      }
      return group;
    };
    const legend = el("div", "tracking-legend");
    for (const v of [...d.versions].sort((a, b) => a.number - b.number)) legend.append(el("span", undefined, pillDot(versionColor(v, d.versions)), t("tracking.version.label", { number: String(v.number), role: t(`tracking.role.${v.role}` as MessageKey) })));
    legend.append(el("span", "muted", metric === "duration" ? t("tracking.chart.legendLog") : t("tracking.chart.legend")), el("span", "muted", t("tracking.chart.legendBatch")));
    chart.update(d, metric);
    return el(
      "section",
      "card tracking-chart-card",
      el(
        "div",
        "tracking-chart-bar",
        bindText(el("h3"), "tracking.chart.title"),
        seg(CHART_METRICS, metric, (m) => METRIC_KEY[m], (m) => {
          metric = m;
          render();
        }, "metric"),
        seg(TRACKING_HOURS, hours, (h) => HOURS_KEY[h], (h) => {
          hours = h;
          void reloadDetail();
        }, "period"),
      ),
      legend,
      chart.root,
      ...(d.truncated ? [el("p", "muted", t("tracking.chart.truncated"))] : []),
    );
  }

  function diffCard(d: TrackingDetail): HTMLElement {
    const previous = d.versions.find((v) => v.role === "previous");
    const current = d.versions.find((v) => v.role === "current");
    const card = el("section", "card tracking-diff");
    if (!previous || !current) {
      card.append(bindText(el("h3"), "tracking.diff.titleNone"), bindText(el("p", "muted"), "tracking.diff.noPrevious"));
      return card;
    }
    card.append(el("h3", undefined, t("tracking.diff.title", { previous: String(previous.number), current: String(current.number) })));
    if (sameText(previous.sql, current.sql)) {
      card.append(bindText(el("p", "muted"), "tracking.diff.same"));
      return card;
    }
    const parts = diffTexts(previous.sql, current.sql);
    const before = el("div", "tracking-diff-col", el("strong", undefined, t("tracking.diff.before", { version: String(previous.number) })), diffBox(parts.before));
    const after = el("div", "tracking-diff-col", el("strong", undefined, t("tracking.diff.after", { version: String(current.number) })), diffBox(parts.after));
    card.append(el("div", "tracking-diff-cols", before, after));
    return card;
  }

  function renderMain(): void {
    const d = detail;
    if (!d) {
      mainBox.replaceChildren(el("p", "diag-empty tracking-empty", t(list && list.trackings.length ? "tracking.pick" : "tracking.empty")));
      return;
    }
    const summary = list?.trackings.find((x) => x.id === d.tracking.id);
    const active = summary?.active ?? d.tracking.active;
    const btn = (label: MessageKey, data: string, onClick: () => void, extra = "btn btn-small", glyph?: Parameters<typeof icon>[0]): HTMLButtonElement => {
      const b = el("button", extra, ...(glyph ? [icon(glyph)] : []), bindText(el("span"), label));
      b.type = "button";
      b.dataset.action = data;
      b.addEventListener("click", onClick);
      return b;
    };
    const state = el("span", `tracking-rec ${active ? "on" : "off"}`);
    bind(state, (n) => (n.textContent = t(active ? "tracking.state.recordingEach" : "tracking.state.paused")));
    const head = el(
      "div",
      "tracking-head",
      el("h3", undefined, d.tracking.name),
      state,
      el(
        "span",
        "tracking-head-actions",
        btn(active ? "tracking.pause" : "tracking.resume", active ? "pause-tracking" : "resume-tracking", () => void togglePause(active), "btn btn-small", active ? Pause : Play),
        btn("tracking.rename", "rename-tracking", () => void rename(d), "btn btn-small", Pencil),
        btn("tracking.export", "export-tracking", () => void exportCsv(), "btn btn-small"),
        btn("tracking.stop", "stop-tracking", () => void stop(d), "btn btn-small btn-danger-ghost", Square),
      ),
    );
    const parts: HTMLElement[] = [head];
    if (d.tracking.mode === "text") parts.push(el("p", "muted tracking-mode", t("tracking.mode.text", { snippet: d.tracking.snippet })));
    const suggestions = suggestionsCard(d);
    if (suggestions) parts.push(suggestions);
    const pair = [d.versions.find((v) => v.role === "previous"), d.versions.find((v) => v.role === "current")].filter((v): v is TrackingVersion => v !== undefined);
    parts.push(el("div", "tracking-cmp", ...pair.map(versionCard), gainCard()));
    parts.push(chartCard(d));
    versionGrid.setRows([...d.versions]);
    executionGrid.setRows(d.executions);
    parts.push(
      el(
        "div",
        "tracking-twocol",
        diffCard(d),
        el("section", "card tracking-versions", bindText(el("h3"), "tracking.versions.title"), el("div", "ti-table-wrap", versionGrid.root)),
      ),
    );
    parts.push(
      el(
        "section",
        "card tracking-executions",
        bindText(el("h3"), "tracking.executions.title"),
        bindText(el("p", "muted"), "tracking.executions.note"),
        el("div", "ti-table-wrap", executionGrid.root),
      ),
    );
    mainBox.replaceChildren(...parts);
  }

  function render(): void {
    renderNotes();
    renderList();
    renderMain();
  }

  // --- ações do detalhe ---------------------------------------------------------------------

  async function reloadDetail(): Promise<void> {
    await loadDetail();
    render();
  }

  async function togglePause(active: boolean): Promise<void> {
    if (selected === null) return;
    if (await action(active ? "tracking.pause" : "tracking.resume", {})) {
      if (detail) detail = { ...detail, tracking: { ...detail.tracking, active: !active } };
      render();
    }
  }

  async function rename(d: TrackingDetail): Promise<void> {
    const name = await openDialog({ title: t("tracking.renameTitle"), body: "", confirm: "tracking.renameConfirm", cancel: "tracking.cancel", input: "text" });
    if (typeof name !== "string" || !name.trim() || name.trim() === d.tracking.name) return;
    if (await action("tracking.rename", { name })) {
      detail = { ...d, tracking: { ...d.tracking, name: name.trim() } };
      render();
    }
  }

  async function stop(d: TrackingDetail): Promise<void> {
    const ok = await openDialog({ title: t("tracking.stopTitle", { name: d.tracking.name }), body: t("tracking.stopBody"), confirm: "tracking.stopConfirm", cancel: "tracking.cancel", danger: true });
    if (ok !== true) return;
    if (!(await action("tracking.delete", {}))) return;
    selected = null;
    detail = null;
    render();
  }

  async function exportCsv(): Promise<void> {
    if (selected === null) return;
    const res = await client.call("tracking.export", { id: deps.connectionId(), tracking_id: selected, hours });
    if (!res.ok) {
      showToast(t("tracking.exportFailed", { message: res.error.message }), { kind: "error", durationMs: 8000 });
      return;
    }
    if (res.result.path) showToast(t("tracking.exported", { path: res.result.path }), { kind: "success", durationMs: 8000 });
  }

  const view: TrackingView = {
    root,
    list: () => list,
    detail: () => detail,
    selected: () => selected,
    reset() {
      list = null;
      detail = null;
      source = null;
      selected = null;
      readAt = null;
      readNote.textContent = "";
      notes.replaceChildren();
      listBox.replaceChildren();
      mainBox.replaceChildren();
    },
    async select(trackingId) {
      selected = trackingId;
      if (!list || !list.trackings.some((x) => x.id === trackingId)) list = (await loadList()) ?? list;
      await loadDetail();
      render();
    },
    async refresh() {
      refreshButton.disabled = true;
      const next = await loadList();
      if (next) {
        list = next;
        if (selected !== null && !next.trackings.some((x) => x.id === selected)) selected = null;
        if (selected === null && next.trackings.length > 0) selected = must(next.trackings[0]).id;
        await Promise.all([loadDetail(), next.trackings.length ? loadSource() : Promise.resolve()]);
        readAt = new Date();
        readNote.textContent = t("tracking.lastRead", { at: formatDateTime(readAt.toISOString()) });
        render();
      }
      refreshButton.disabled = false;
      return next;
    },
  };
  view.refresh = withLoadingArea(loading, view.refresh, () => t("tracking.loadingStep"));
  return view;
}
