import { FileDown, Pencil, Play, Plus, Printer, RefreshCw, Square, Trash2 } from "lucide";
import type { BridgeClient } from "../bridge/client";
import type {
  ConnectionRecord,
  ListenEventKind,
  ListenEventRow,
  ListenerStatus,
  ListenEventsResult,
  ListenIoResult,
  ListenIoTotal,
  ListenTimelinePoint,
  ListenTimelineResult,
  HeavyQuery,
  HeavyQueriesResult,
  QuerySort,
  ListenSet,
  ListenSetsResult,
  ListenSources,
  SchemaNamesResult,
} from "../bridge/commands";
import { createDataGrid, type GridColumn } from "../components/data-grid";
import { diagnosticsModule } from "../components/table-export";
import { openDialog } from "../components/dialog";
import { el } from "../components/dom";
import { icon } from "../components/icons";
import { createLoadingArea, runLoading } from "../components/loading";
import { printInFrame } from "../components/report-export";
import { createTableTree, type TableTree } from "../components/table-tree";
import { showToast } from "../components/toast";
import { bind, bindAttr, bindText, t, type MessageKey } from "../i18n";
import { QUERY_SORTS, formatMs, summarizeSql } from "./queries";
import { formatDateTime, formatNumber } from "./tables-indexes";

export const LISTEN_HOURS = [1, 6, 24, 168] as const;
export type TimelineMetric = "events" | "reads" | "writes";
export const TIMELINE_METRICS: TimelineMetric[] = ["events", "reads", "writes"];

/** Altura e partes de uma coluna da linha do tempo, de 0 a 1 (a maior coluna do período vale 1). */
export function barParts(
  point: ListenTimelinePoint,
  metric: TimelineMetric,
  max: number,
): { height: number; parts: { key: "access" | "locks" | "waits" | "reads" | "writes"; share: number }[] } {
  const keys = metric === "events" ? (["access", "locks", "waits"] as const) : metric === "reads" ? (["reads"] as const) : (["writes"] as const);
  const total = keys.reduce((sum, key) => sum + point.total[key], 0);
  if (total === 0 || max === 0) return { height: 0, parts: [] };
  return { height: total / max, parts: keys.filter((key) => point.total[key] > 0).map((key) => ({ key, share: point.total[key] / total })) };
}

/** O maior valor de coluna do período na métrica (para a escala). */
export function timelineMax(points: ListenTimelinePoint[], metric: TimelineMetric): number {
  return points.reduce((max, p) => Math.max(max, barParts(p, metric, 1).height), 0);
}

export const LISTEN_KINDS: ListenEventKind[] = ["access", "lock", "wait", "mdl", "mdl_wait"];

export interface ListenDeps {
  connectionId: () => number;
  connection: (id: number) => ConnectionRecord | undefined;
  askPassword: (record: ConnectionRecord) => Promise<string | null>;
  /** Imprime o HTML do relatório (padrão: iframe + diálogo de impressão, onde se salva o PDF). */
  printHtml?: (html: string) => void;
}

export interface ListenView {
  root: HTMLElement;
  refresh(): Promise<ListenSetsResult | null>;
  reset(): void;
  sets(): ListenSet[];
  events(): ListenEventsResult | null;
  io(): ListenIoResult | null;
  heavy(): HeavyQueriesResult | null;
  timeline(): ListenTimelineResult | null;
  exportMarkdown(): Promise<void>;
  exportPdf(): Promise<void>;
}

/** Avisos do que o servidor não deixa ver (chaves de `listen.warn.*`). */
export function sourceWarnings(sources: ListenSources | null): MessageKey[] {
  if (!sources) return [];
  const keys: MessageKey[] = [];
  if (!sources.locks) keys.push("listen.warn.locks");
  if (!sources.statements) keys.push("listen.warn.statements");
  if (!sources.io) keys.push("listen.warn.io");
  return keys;
}

const rowKey = (row: ListenEventRow, index?: number): string =>
  `${row.sampled_at}|${row.kind}|${row.table}|${row.pid}|${index ?? ""}`;

function eventColumns(): GridColumn<ListenEventRow>[] {
  return [
    { key: "time", label: "listen.col.time", value: (r) => r.sampled_at, render: (r) => formatDateTime(r.sampled_at) },
    { key: "kind", label: "listen.col.kind", value: (r) => r.kind, render: (r) => t(`listen.kind.${r.kind}` as MessageKey) },
    { key: "table", label: "listen.col.table", value: (r) => r.table, render: (r) => el("code", undefined, r.table) },
    { key: "pid", label: "listen.col.pid", numeric: true, value: (r) => r.pid },
    { key: "user", label: "listen.col.user", value: (r) => r.user },
    { key: "host", label: "listen.col.host", value: (r) => r.host },
    { key: "application", label: "listen.col.app", value: (r) => r.application },
    { key: "state", label: "listen.col.state", value: (r) => r.state },
    { key: "detail", label: "listen.col.detail", value: (r) => r.detail },
    {
      key: "sql",
      label: "listen.col.sql",
      value: (r) => r.sql,
      hint: (r) => r.sql || null,
      render: (r) => {
        const cell = el("span", "listen-sql", summarizeSql(r.sql));
        return cell;
      },
    },
  ];
}

/** Aba Escuta: escolhe um conjunto de tabelas pela árvore, liga a escuta e mostra o que foi gravado. */
export function createListenView(client: BridgeClient, deps: ListenDeps): ListenView {
  let current: ListenSetsResult | null = null;
  let sources: ListenSources | null = null;
  let events: ListenEventsResult | null = null;
  let io: ListenIoResult | null = null;
  let heavy: HeavyQueriesResult | null = null;
  let heavySort: QuerySort = "total_time";
  let timeline: ListenTimelineResult | null = null;
  let metric: TimelineMetric = "events";
  /** Janela clicada na linha do tempo: os eventos mostram só ela. */
  let windowed: { since: string; until: string } | null = null;
  let busy = false;
  let selectedSet: number | null = null;
  let hours: number = LISTEN_HOURS[0];
  let tableFilter = "";
  let kindFilter = "";
  let tree: TableTree | null = null;
  let editing: { id: number | null } | null = null;
  const typed = new Map<number, string>();

  const refreshButton = el("button", "btn", icon(RefreshCw), bindText(el("span"), "listen.refresh"));
  refreshButton.type = "button";
  refreshButton.dataset.action = "refresh-listen";
  refreshButton.addEventListener("click", () => void view.refresh());
  const newButton = el("button", "btn btn-primary", icon(Plus), bindText(el("span"), "listen.newSet"));
  newButton.type = "button";
  newButton.dataset.action = "new-listen-set";
  newButton.addEventListener("click", () => void openEditor(null));

  const loading = createLoadingArea({ timeoutMs: 60_000, onRetry: () => void view.refresh() });
  const warnings = el("div", "listen-warnings");
  const setList = el("ul", "listen-sets");
  const editor = el("section", "card listen-editor");
  editor.hidden = true;
  const eventsCard = el("section", "card listen-events");
  eventsCard.hidden = true;
  const timelineCard = el("section", "card listen-timeline");
  timelineCard.hidden = true;
  const ioCard = el("section", "card listen-io");
  ioCard.hidden = true;
  const heavyCard = el("section", "card listen-heavy");
  heavyCard.hidden = true;
  loading.content.append(warnings, el("section", "card listen-sets-card", bindText(el("h3"), "listen.setsTitle"), setList), editor, timelineCard, eventsCard, ioCard, heavyCard);

  const grid = createDataGrid<ListenEventRow>({
    id: "listen-events",
    // Exportar na barra da grade, com módulo e tabela no arquivo
    exportOrigin: () => ({ module: diagnosticsModule("listen"), table: t("tableExport.tables.listenEvents") }),
    exportClient: client,
    columns: eventColumns(),
    rowKey: (row) => rowKey(row, events?.events.indexOf(row)),
    defaultSort: { key: "time", dir: "desc" },
    defaultHidden: ["host", "application", "state"],
  });

  const ioGrid = createDataGrid<ListenIoTotal>({
    id: "listen-io",
    // Exportar na barra da grade, com módulo e tabela no arquivo
    exportOrigin: () => ({ module: diagnosticsModule("listen"), table: t("tableExport.tables.listenIo") }),
    exportClient: client,
    columns: [
      { key: "table", label: "listen.io.col.table", value: (r) => r.table, render: (r) => el("code", undefined, r.table) },
      { key: "reads", label: "listen.io.col.reads", numeric: true, value: (r) => r.reads, render: (r) => formatNumber(r.reads) },
      { key: "writes", label: "listen.io.col.writes", numeric: true, value: (r) => r.writes, render: (r) => formatNumber(r.writes) },
      { key: "disk", label: "listen.io.col.disk", numeric: true, value: (r) => r.disk_reads, render: (r) => formatNumber(r.disk_reads) },
    ],
    rowKey: (r) => r.table,
    defaultSort: { key: "reads", dir: "desc" },
  });
  const heavyGrid = createDataGrid<HeavyQuery>({
    id: "listen-heavy",
    // Exportar na barra da grade, com módulo e tabela no arquivo
    exportOrigin: () => ({ module: diagnosticsModule("listen"), table: t("tableExport.tables.listenHeavy") }),
    exportClient: client,
    columns: [
      { key: "rank", label: "listen.heavy.col.rank", numeric: true, value: (q) => q.rank },
      {
        key: "sql",
        label: "listen.heavy.col.sql",
        value: (q) => q.sql,
        hint: (q) => q.sql || null,
        render: (q) => {
          const cell = el("span", "listen-sql", summarizeSql(q.sql));
          return cell;
        },
      },
      { key: "calls", label: "listen.heavy.col.calls", numeric: true, value: (q) => q.calls, render: (q) => formatNumber(q.calls) },
      { key: "total", label: "listen.heavy.col.total", numeric: true, value: (q) => q.total_ms, render: (q) => formatMs(q.total_ms) },
      { key: "mean", label: "listen.heavy.col.mean", numeric: true, value: (q) => q.mean_ms, render: (q) => formatMs(q.mean_ms) },
      { key: "rows", label: "listen.heavy.col.rows", numeric: true, value: (q) => q.rows_read, render: (q) => formatNumber(q.rows_read) },
    ],
    rowKey: (q) => q.key,
    defaultSort: { key: "rank", dir: "asc" },
  });

  const intervalNote = el("p", "muted listen-interval");
  const root = el(
    "div",
    "listen-view",
    el("div", "ti-header", newButton, refreshButton),
    bindText(el("p", "muted lock-intro"), "listen.intro"),
    intervalNote,
    loading.root,
  );
  bind(root, () => {
    if (current) render();
  });

  const statusOf = (setId: number): ListenerStatus | undefined => current?.statuses.find((s) => s.set_id === setId);

  async function call<K extends "listen.sets" | "listen.save_set" | "listen.delete_set" | "listen.start" | "listen.stop">(
    command: K,
    params: Parameters<BridgeClient["call"]>[1],
  ): Promise<ListenSetsResult | null> {
    const res = await (client.call as (c: string, p: unknown) => Promise<{ ok: boolean; result?: ListenSetsResult; error?: { message: string } }>)(command, params);
    if (!res.ok || !res.result) {
      showToast(t(command === "listen.save_set" ? "listen.saveFailed" : "listen.startFailed", { message: res.error?.message ?? "" }), { kind: "error", durationMs: 8000 });
      return null;
    }
    return res.result;
  }

  function setRow(item: ListenSet): HTMLElement {
    const status = statusOf(item.id);
    const running = status?.running ?? false;
    const badge = el("span", `listen-badge listen-badge-${running ? "on" : "off"}`, bindText(el("span"), running ? "listen.running" : "listen.stopped"));
    const meta = el("span", "muted listen-meta");
    bind(meta, (node) => {
      const parts = [t("listen.tables", { count: String(item.tables.length) })];
      parts.push(
        status?.last_read_at
          ? t("listen.lastRead", { at: formatDateTime(status.last_read_at), reads: String(status.reads), events: String(status.events) })
          : t("listen.notStarted"),
      );
      node.textContent = parts.join(" · ");
    });
    const toggle = el("button", "btn btn-small", icon(running ? Square : Play), bindText(el("span"), running ? "listen.stop" : "listen.start"));
    toggle.type = "button";
    toggle.dataset.action = running ? "stop-listen" : "start-listen";
    toggle.addEventListener("click", () => void toggleSet(item, running));
    const edit = el("button", "btn btn-small", icon(Pencil), bindText(el("span"), "listen.edit"));
    edit.type = "button";
    edit.dataset.action = "edit-listen-set";
    edit.addEventListener("click", () => void openEditor(item));
    const remove = el("button", "btn btn-small btn-danger", icon(Trash2), bindText(el("span"), "listen.remove"));
    remove.type = "button";
    remove.dataset.action = "delete-listen-set";
    remove.addEventListener("click", () => void removeSet(item));
    const name = el("button", "listen-set-name", item.name);
    name.type = "button";
    name.dataset.action = "show-listen-events";
    name.addEventListener("click", () => void selectSet(item.id));
    const li = el("li", "listen-set", name, badge, meta, el("span", "listen-set-actions", toggle, edit, remove));
    li.dataset.setId = String(item.id);
    li.dataset.running = String(running);
    if (item.id === selectedSet) li.classList.add("selected");
    const notes = (status?.notes ?? []).map((note) => el("li", "muted", bindText(el("span"), `listen.warn.${note}` as MessageKey)));
    if (status?.last_error) notes.push(el("li", "listen-error", status.last_error));
    if (notes.length) li.append(el("ul", "listen-notes", ...notes));
    return li;
  }

  function render(): void {
    if (!current) {
      setList.replaceChildren();
      warnings.replaceChildren();
      eventsCard.hidden = true;
      timelineCard.hidden = true;
      ioCard.hidden = true;
      heavyCard.hidden = true;
      intervalNote.textContent = "";
      return;
    }
    intervalNote.textContent = t("listen.interval", { seconds: String(current.interval_seconds), days: String(current.retention_days) });
    warnings.replaceChildren(...sourceWarnings(sources).map((key) => el("p", "listen-warning", bindText(el("span"), key))));
    if (current.sets.length === 0) setList.replaceChildren(el("li", "muted", bindText(el("span"), "listen.noSets")));
    else setList.replaceChildren(...current.sets.map(setRow));
    renderEvents();
  }

  async function load(id: number, record: ConnectionRecord): Promise<ListenSetsResult> {
    const res = await client.call("listen.sets", { id });
    if (!res.ok) throw new Error(res.error.message);
    const password = typed.get(id);
    let src = await client.call("listen.sources", password === undefined ? { id } : { id, password });
    if (!src.ok && src.error.code === "password_required") {
      const asked = await deps.askPassword(record);
      if (asked !== null) {
        typed.set(id, asked);
        src = await client.call("listen.sources", { id, password: asked });
      }
    }
    sources = src.ok ? src.result : null;
    return res.result;
  }

  async function toggleSet(item: ListenSet, running: boolean): Promise<void> {
    const id = deps.connectionId();
    const next = await call(running ? "listen.stop" : "listen.start", { id, set_id: item.id });
    if (!next) return;
    current = next;
    render();
  }

  async function removeSet(item: ListenSet): Promise<void> {
    const ok = await openDialog({
      title: t("listen.deleteTitle", { name: item.name }),
      body: t("listen.deleteBody"),
      confirm: "listen.deleteConfirm",
      cancel: "listen.deleteCancel",
      danger: true,
    });
    if (ok !== true) return;
    const next = await call("listen.delete_set", { id: deps.connectionId(), set_id: item.id });
    if (!next) return;
    current = next;
    if (selectedSet === item.id) {
      selectedSet = null;
      events = null;
      io = null;
      heavy = null;
      timeline = null;
      windowed = null;
    }
    render();
  }

  async function loadNames(): Promise<SchemaNamesResult["names"] | null> {
    const id = deps.connectionId();
    const password = typed.get(id);
    const res = await client.call("schema.names", password === undefined ? { id } : { id, password });
    return res.ok ? res.result.names : null;
  }

  async function openEditor(item: ListenSet | null): Promise<void> {
    editing = { id: item?.id ?? null };
    const name = el("input", "field-input listen-name");
    name.type = "text";
    name.name = "listen-name";
    name.value = item?.name ?? "";
    name.maxLength = 80;
    bindAttr(name, "placeholder", "listen.namePlaceholder");
    bindAttr(name, "aria-label", "listen.nameLabel");
    tree = createTableTree();
    tree.setSelected(item?.tables ?? []);
    const save = el("button", "btn btn-primary", bindText(el("span"), "listen.save"));
    save.type = "button";
    save.dataset.action = "save-listen-set";
    const cancel = el("button", "btn", bindText(el("span"), "listen.cancel"));
    cancel.type = "button";
    cancel.dataset.action = "cancel-listen-set";
    cancel.addEventListener("click", () => {
      editing = null;
      editor.hidden = true;
    });
    save.addEventListener("click", () => {
      const tables = tree?.selected() ?? [];
      if (!name.value.trim() || tables.length === 0) {
        showToast(t("listen.needTables"), { kind: "error", durationMs: 6000 });
        return;
      }
      void (async () => {
        const next = await call("listen.save_set", {
          id: deps.connectionId(),
          name: name.value,
          tables,
          ...(editing?.id != null ? { set_id: editing.id } : {}),
        });
        if (!next) return;
        current = next;
        editing = null;
        editor.hidden = true;
        showToast(t("listen.saved", { name: name.value.trim() }), { kind: "success" });
        render();
      })();
    });
    editor.replaceChildren(bindText(el("h3"), "listen.editTitle"), el("div", "listen-editor-bar", name, save, cancel), tree.root);
    editor.hidden = false;
    tree.setNames(null);
    tree.setNames(await loadNames());
    // a marcação do conjunto vale mesmo que a leitura leve falhe
    tree.setSelected(item?.tables ?? []);
  }

  function renderEvents(): void {
    const selected = current?.sets.find((s) => s.id === selectedSet);
    if (!selected) {
      eventsCard.hidden = true;
      timelineCard.hidden = true;
      ioCard.hidden = true;
      heavyCard.hidden = true;
      return;
    }
    eventsCard.hidden = false;
    const period = el("select", "field-input listen-hours");
    period.name = "listen-hours";
    for (const h of LISTEN_HOURS) period.append(Object.assign(el("option"), { value: String(h), selected: h === hours }));
    bind(period, (node) => {
      node.setAttribute("aria-label", t("listen.period"));
      for (const option of [...node.options]) option.textContent = t(`listen.hours.${option.value}` as MessageKey);
    });
    period.addEventListener("change", () => {
      hours = Number(period.value);
      windowed = null;
      void loadEvents();
    });
    const tableSelect = el("select", "field-input listen-table");
    tableSelect.name = "listen-table";
    tableSelect.append(Object.assign(el("option"), { value: "" }));
    for (const table of selected.tables) tableSelect.append(Object.assign(el("option", undefined, table), { value: table }));
    tableSelect.value = tableFilter;
    bind(tableSelect, (node) => {
      node.setAttribute("aria-label", t("listen.tableFilter"));
      const first = node.options[0];
      if (first) first.textContent = t("listen.allTables");
    });
    tableSelect.addEventListener("change", () => {
      tableFilter = tableSelect.value;
      windowed = null;
      void loadEvents();
    });
    const kindSelect = el("select", "field-input listen-kind");
    kindSelect.name = "listen-kind";
    kindSelect.append(Object.assign(el("option"), { value: "" }));
    for (const kind of LISTEN_KINDS) kindSelect.append(Object.assign(el("option"), { value: kind }));
    kindSelect.value = kindFilter;
    bind(kindSelect, (node) => {
      node.setAttribute("aria-label", t("listen.kindFilter"));
      for (const option of [...node.options]) option.textContent = option.value ? t(`listen.kind.${option.value}` as MessageKey) : t("listen.allKinds");
    });
    kindSelect.addEventListener("change", () => {
      kindFilter = kindSelect.value;
      void loadEvents();
    });
    const note = el("p", "muted listen-events-note");
    if (!events || events.events.length === 0) note.append(bindText(el("span"), "listen.noEvents"));
    else if (events.truncated) note.append(bindText(el("span"), "listen.truncated"));
    eventsCard.replaceChildren(
      bindText(el("h3"), "listen.eventsTitle"),
      el("div", "listen-filters", period, tableSelect, kindSelect),
      note,
      grid.root,
    );
    grid.setRows(events?.events ?? []);
    renderTimeline();
    renderIo();
    renderHeavy();
  }

  function renderTimeline(): void {
    timelineCard.hidden = selectedSet === null;
    if (selectedSet === null) return;
    const metricSelect = el("select", "field-input listen-metric");
    metricSelect.name = "listen-metric";
    for (const value of TIMELINE_METRICS) metricSelect.append(Object.assign(el("option"), { value, selected: value === metric }));
    bind(metricSelect, (node) => {
      node.setAttribute("aria-label", t("listen.timeline.metric"));
      for (const option of [...node.options]) option.textContent = t(`listen.timeline.metrics.${option.value}` as MessageKey);
    });
    metricSelect.addEventListener("change", () => {
      metric = metricSelect.value as TimelineMetric;
      renderTimeline();
    });
    const mdButton = el("button", "btn", icon(FileDown), bindText(el("span"), "listen.report.md"));
    mdButton.type = "button";
    mdButton.dataset.action = "listen-export-md";
    mdButton.addEventListener("click", () => void view.exportMarkdown());
    const pdfButton = el("button", "btn", icon(Printer), bindText(el("span"), "listen.report.pdf"));
    pdfButton.type = "button";
    pdfButton.dataset.action = "listen-export-pdf";
    pdfButton.addEventListener("click", () => void view.exportPdf());
    const parts: HTMLElement[] = [bindText(el("h3"), "listen.timeline.title"), bindText(el("p", "muted"), "listen.timeline.intro"), el("div", "listen-filters", metricSelect, mdButton, pdfButton)];
    if (!timeline || timeline.points.every((p) => barParts(p, metric, 1).height === 0)) {
      parts.push(bindText(el("p", "muted listen-timeline-empty"), "listen.timeline.empty"));
    } else {
      const max = timelineMax(timeline.points, metric);
      const bars = timeline.points.map((point) => {
        const { height, parts: segments } = barParts(point, metric, max);
        const bar = el("button", "listen-bar");
        bar.type = "button";
        bar.dataset.start = point.start;
        bar.dataset.end = point.end;
        if (windowed && windowed.since === point.start) bar.classList.add("selected");
        bar.title = t("listen.timeline.point", {
          start: formatDateTime(point.start),
          access: String(point.total.access),
          locks: String(point.total.locks),
          waits: String(point.total.waits),
          reads: formatNumber(point.total.reads),
          writes: formatNumber(point.total.writes),
        });
        const stack = el("span", "listen-bar-stack");
        stack.style.height = `${Math.round(height * 100)}%`;
        for (const segment of segments) {
          const piece = el("span", `listen-seg listen-seg-${segment.key}`);
          piece.style.flexGrow = String(segment.share);
          stack.append(piece);
        }
        bar.append(stack);
        bar.addEventListener("click", () => void openWindow(point.start, point.end));
        return bar;
      });
      parts.push(el("div", "listen-bars", ...bars));
      if (metric === "events") {
        parts.push(
          el(
            "p",
            "muted listen-legend",
            ...(["access", "locks", "waits"] as const).map((key) => el("span", `listen-legend-item listen-seg-${key}`, bindText(el("span"), `listen.timeline.legend.${key}` as MessageKey))),
          ),
        );
      }
      const windowNote = el("p", "muted listen-window");
      bind(windowNote, (node) => {
        node.textContent = t("listen.timeline.window", { seconds: String(timeline?.bucket_seconds ?? 0) });
      });
      parts.push(windowNote);
    }
    if (windowed) {
      const clear = el("button", "btn btn-small", bindText(el("span"), "listen.timeline.clearWindow"));
      clear.type = "button";
      clear.dataset.action = "clear-listen-window";
      clear.addEventListener("click", () => {
        windowed = null;
        void loadEvents();
      });
      const note = el("p", "listen-selected");
      bind(note, (node) => {
        node.textContent = t("listen.timeline.selected", { start: formatDateTime(windowed?.since ?? ""), end: formatDateTime(windowed?.until ?? "") });
      });
      parts.push(el("div", "listen-filters", note, clear));
    }
    timelineCard.replaceChildren(...parts);
  }

  async function openWindow(since: string, until: string): Promise<void> {
    windowed = { since, until };
    await loadEvents();
  }

  async function loadTimeline(): Promise<void> {
    if (selectedSet === null) return;
    const res = await client.call("listen.timeline", { id: deps.connectionId(), set_id: selectedSet, hours, table: tableFilter || null });
    timeline = res.ok ? res.result : null;
    renderTimeline();
  }

  function renderIo(): void {
    ioCard.hidden = selectedSet === null;
    if (selectedSet === null) return;
    const note = el("p", "muted");
    if (!io || io.totals.length === 0) note.append(bindText(el("span"), "listen.io.none"));
    ioCard.replaceChildren(bindText(el("h3"), "listen.io.title"), bindText(el("p", "muted"), "listen.io.intro"), note, ioGrid.root);
    ioGrid.setRows(io?.totals ?? []);
  }

  function renderHeavy(): void {
    heavyCard.hidden = selectedSet === null;
    if (selectedSet === null) return;
    const sortSelect = el("select", "field-input listen-heavy-sort");
    sortSelect.name = "listen-heavy-sort";
    for (const value of QUERY_SORTS) sortSelect.append(Object.assign(el("option"), { value, selected: value === heavySort }));
    bind(sortSelect, (node) => {
      node.setAttribute("aria-label", t("listen.heavy.sort"));
      for (const option of [...node.options]) option.textContent = t(`queries.sort.${option.value}` as MessageKey);
    });
    sortSelect.addEventListener("change", () => {
      heavySort = sortSelect.value as QuerySort;
    });
    const load = el("button", "btn", bindText(el("span"), "listen.heavy.load"));
    load.type = "button";
    load.dataset.action = "load-listen-heavy";
    load.addEventListener("click", () => void loadHeavy());
    const note = el("p", "muted listen-heavy-note");
    if (heavy && !heavy.available) note.append(bindText(el("span"), "listen.heavy.unavailable"));
    else if (heavy && heavy.queries.length === 0) note.append(bindText(el("span"), "listen.heavy.none"));
    heavyCard.replaceChildren(
      bindText(el("h3"), "listen.heavy.title"),
      bindText(el("p", "muted"), "listen.heavy.intro"),
      el("div", "listen-filters", sortSelect, load),
      note,
      heavyGrid.root,
    );
    heavyGrid.setRows(heavy?.available ? heavy.queries : []);
  }

  async function loadHeavy(): Promise<void> {
    if (selectedSet === null) return;
    const id = deps.connectionId();
    const password = typed.get(id);
    const res = await client.call("listen.queries", { id, set_id: selectedSet, sort: heavySort, ...(password === undefined ? {} : { password }) });
    if (!res.ok) {
      showToast(t("listen.heavy.failed", { message: res.error.message }), { kind: "error", durationMs: 8000 });
      return;
    }
    heavy = res.result;
    renderHeavy();
  }

  async function loadIo(): Promise<void> {
    if (selectedSet === null) return;
    const res = await client.call("listen.io", { id: deps.connectionId(), set_id: selectedSet, hours, table: tableFilter || null });
    io = res.ok ? res.result : null;
    renderIo();
  }

  async function loadEvents(): Promise<void> {
    if (selectedSet === null) return;
    const res = await client.call("listen.events", {
      id: deps.connectionId(),
      set_id: selectedSet,
      hours,
      table: tableFilter || null,
      kind: kindFilter || null,
      ...(windowed ? { since: windowed.since, until: windowed.until } : {}),
    });
    events = res.ok ? res.result : null;
    renderEvents();
    // a linha do tempo e o I/O são do período todo: só mudam com período e tabela, não com a janela
    if (windowed === null || timeline === null) await loadTimeline();
    await loadIo();
  }

  async function selectSet(setId: number): Promise<void> {
    selectedSet = setId;
    tableFilter = "";
    kindFilter = "";
    windowed = null;
    timeline = null;
    heavy = null;
    render();
    await loadEvents();
  }

  async function currentReport(): Promise<{ filename: string; markdown: string; html: string } | null> {
    if (selectedSet === null) return null;
    const res = await client.call("listen.report", { id: deps.connectionId(), set_id: selectedSet, hours });
    if (!res.ok) {
      showToast(t("report.failed", { message: res.error.message }), { kind: "error", durationMs: 8000 });
      return null;
    }
    return res.result;
  }

  async function guarded(work: () => Promise<void>): Promise<void> {
    if (busy) return;
    busy = true;
    try {
      await work();
    } finally {
      busy = false;
    }
  }

  const view: ListenView = {
    root,
    async refresh() {
      const id = deps.connectionId();
      const record = deps.connection(id);
      if (!record) return null;
      refreshButton.disabled = true;
      try {
        const result = await runLoading(loading, () => load(id, record));
        if (!result || deps.connectionId() !== id) return null;
        current = result;
        render();
        if (selectedSet !== null && current.sets.some((s) => s.id === selectedSet)) await loadEvents();
        return result;
      } finally {
        refreshButton.disabled = false;
      }
    },
    reset() {
      current = null;
      sources = null;
      events = null;
      io = null;
      heavy = null;
      timeline = null;
      windowed = null;
      selectedSet = null;
      editing = null;
      editor.hidden = true;
      render();
    },
    sets: () => current?.sets ?? [],
    events: () => events,
    io: () => io,
    heavy: () => heavy,
    timeline: () => timeline,
    exportMarkdown: () =>
      guarded(async () => {
        const report = await currentReport();
        if (!report) return;
        const res = await client.call("report.save", { filename: report.filename, content: report.markdown });
        if (!res.ok) {
          showToast(t("report.failed", { message: res.error.message }), { kind: "error", durationMs: 8000 });
        } else if (res.result.path) {
          showToast(t("listen.report.saved", { path: res.result.path }), { kind: "success", durationMs: 8000 });
        }
      }),
    exportPdf: () =>
      guarded(async () => {
        const report = await currentReport();
        if (!report) return;
        (deps.printHtml ?? ((html: string) => printInFrame(html)))(report.html);
        showToast(t("report.printHint"), { kind: "info", durationMs: 6000 });
      }),
  };
  return view;
}
