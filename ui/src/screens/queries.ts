import { RefreshCw } from "lucide";
import type { BridgeClient } from "../bridge/client";
import type {
  CompareResult,
  ConnectionRecord,
  HeavyQueriesResult,
  HeavyQuery,
  QuerySort,
  SnapshotInfo,
} from "../bridge/commands";
import { columnTools } from "../components/column-tools";
import { openDialog } from "../components/dialog";
import { showToast } from "../components/toast";
import { el } from "../components/dom";
import { icon } from "../components/icons";
import type { InspectionItem } from "../components/inspection";
import { runIntervention } from "../components/intervention";
import { rowSelection } from "../components/row-select";
import { bind, bindText, t, type MessageKey } from "../i18n";
import { renderError } from "./connections";
import { formatDateTime, formatNumber } from "./tables-indexes";

export const QUERY_SORTS: QuerySort[] = [
  "total_time",
  "mean_time",
  "calls",
  "rows_read",
];
export const DEFAULT_LIMIT = 20;
export const MAX_LIMIT = 200;

/** Milissegundos em texto curto: 850 ms, 1,2 s, 3 min 5 s. */
export function formatMs(ms: number): string {
  if (ms < 1) return `${ms.toFixed(2)} ms`;
  if (ms < 1000) return `${Math.round(ms)} ms`;
  const seconds = ms / 1000;
  if (seconds < 60) return `${seconds.toFixed(1)} s`;
  const minutes = Math.floor(seconds / 60);
  if (minutes < 60)
    return `${minutes} min ${Math.round(seconds - minutes * 60)} s`;
  return `${Math.floor(minutes / 60)} h ${minutes % 60} min`;
}

/** A consulta numa linha só, cortada para caber na grade. */
export function summarizeSql(sql: string, max = 110): string {
  const flat = sql.replace(/\s+/g, " ").trim();
  return flat.length > max ? `${flat.slice(0, max - 1)}…` : flat;
}

/** Quantidade pedida dentro da faixa aceita. */
export function clampLimit(value: number): number {
  if (!Number.isFinite(value)) return DEFAULT_LIMIT;
  return Math.max(1, Math.min(MAX_LIMIT, Math.trunc(value)));
}

export interface QueriesDeps {
  connectionId: () => number;
  connection: (id: number) => ConnectionRecord | undefined;
  askPassword: (record: ConnectionRecord) => Promise<string | null>;
  inspect?: (build: (() => InspectionItem) | null) => void;
}

export interface QueriesView {
  root: HTMLElement;
  refresh(): Promise<HeavyQueriesResult | null>;
  reset(): void;
  result(): HeavyQueriesResult | null;
}

/** Aba Consultas: top N consultas mais pesadas, gerais ou de uma tabela. Só leitura. */
export function createQueriesView(
  client: BridgeClient,
  deps: QueriesDeps,
): QueriesView {
  let current: HeavyQueriesResult | null = null;
  /** Quando preenchido, a grade mostra a diferença entre dois pontos, não o acumulado. */
  let comparing: CompareResult | null = null;
  let snapshots: SnapshotInfo[] = [];
  const typed = new Map<number, string>();
  const gridColumns = columnTools("queries");

  const refreshLabel = bindText(el("span"), "queries.refresh");
  const refreshButton = el(
    "button",
    "btn btn-primary",
    icon(RefreshCw),
    refreshLabel,
  );
  refreshButton.type = "button";
  refreshButton.dataset.action = "refresh-queries";
  refreshButton.addEventListener("click", () => void view.refresh());
  const readAt = el("span", "ti-read-at muted");

  const sortSelect = el("select", "field-input queries-sort");
  sortSelect.name = "queries-sort";
  bind(sortSelect, (node) => {
    node.setAttribute("aria-label", t("queries.sortLabel"));
    for (const option of [...node.options])
      option.textContent = t(`queries.sort.${option.value}` as MessageKey);
  });
  for (const value of QUERY_SORTS)
    sortSelect.append(Object.assign(el("option", undefined, value), { value }));
  const limitInput = el("input", "field-input queries-limit");
  limitInput.type = "number";
  limitInput.name = "queries-limit";
  limitInput.min = "1";
  limitInput.max = String(MAX_LIMIT);
  limitInput.value = String(DEFAULT_LIMIT);
  bind(limitInput, (node) =>
    node.setAttribute("aria-label", t("queries.limitLabel")),
  );
  const tableInput = el("input", "field-input queries-table-filter");
  tableInput.type = "search";
  tableInput.name = "queries-table";
  bind(tableInput, (node) => {
    node.placeholder = t("queries.tablePlaceholder");
    node.setAttribute("aria-label", t("queries.tableLabel"));
  });
  const systemBox = el("input");
  systemBox.type = "checkbox";
  systemBox.name = "queries-system";
  const systemLabel = el(
    "label",
    "queries-system",
    systemBox,
    bindText(el("span"), "queries.includeSystem"),
  );

  const modeSelect = el("select", "field-input queries-mode");
  modeSelect.name = "queries-mode";
  bind(modeSelect, (node) => {
    node.setAttribute("aria-label", t("queries.modeLabel"));
    for (const option of [...node.options])
      option.textContent = t(`queries.mode.${option.value}` as MessageKey);
  });
  for (const value of ["total", "compare"])
    modeSelect.append(Object.assign(el("option", undefined, value), { value }));
  const fromSelect = el("select", "field-input queries-from");
  fromSelect.name = "queries-from";
  const toSelect = el("select", "field-input queries-to");
  toSelect.name = "queries-to";
  bind(fromSelect, (node) =>
    node.setAttribute("aria-label", t("queries.fromLabel")),
  );
  bind(toSelect, (node) => {
    node.setAttribute("aria-label", t("queries.toLabel"));
    const first = node.options[0];
    if (first && first.value === "") first.textContent = t("queries.now");
  });
  const snapshotButton = el("button", "btn", t("queries.snapshotSave"));
  snapshotButton.type = "button";
  snapshotButton.dataset.action = "save-snapshot";
  bind(snapshotButton, (node) => {
    node.textContent = t("queries.snapshotSave");
    node.title = t("queries.snapshotHint");
  });
  const deleteButton = el("button", "btn", t("queries.snapshotDelete"));
  deleteButton.type = "button";
  deleteButton.dataset.action = "delete-snapshot";
  bind(deleteButton, (node) => {
    node.textContent = t("queries.snapshotDelete");
  });
  const compareBar = el(
    "div",
    "ti-header queries-compare",
    modeSelect,
    fromSelect,
    toSelect,
    deleteButton,
    el("span", "spacer"),
    snapshotButton,
  );
  for (const control of [
    sortSelect,
    limitInput,
    tableInput,
    systemBox,
    modeSelect,
    fromSelect,
    toSelect,
  ]) {
    control.addEventListener("change", () => void view.refresh());
  }
  const status = el("div", "conn-status");
  status.hidden = true;
  const body = el("div", "ti-body queries-body");
  body.hidden = true;
  const root = el(
    "div",
    "queries-view",
    el(
      "div",
      "ti-header",
      refreshButton,
      readAt,
      el("span", "spacer"),
      sortSelect,
      limitInput,
      tableInput,
      systemLabel,
    ),
    bindText(el("p", "muted lock-intro"), "queries.intro"),
    compareBar,
    status,
    body,
  );
  bind(root, () => {
    if (current) render();
  });

  function item(q: HeavyQuery): InspectionItem {
    const info = current;
    const fields: InspectionItem["fields"] = [
      { label: t("queries.col.calls"), value: formatNumber(q.calls) },
      { label: t("queries.col.total"), value: formatMs(q.total_ms) },
      { label: t("queries.col.mean"), value: formatMs(q.mean_ms) },
      { label: t("queries.col.max"), value: formatMs(q.max_ms) },
      { label: t("queries.col.rows"), value: formatNumber(q.rows) },
      {
        label: t(
          info?.rows_read_kind === "blocks"
            ? "queries.col.blocks"
            : "queries.col.examined",
        ),
        value: formatNumber(q.rows_read),
      },
    ];
    if (q.no_index_calls !== null)
      fields.push({
        label: t("queries.col.noIndex"),
        value: formatNumber(q.no_index_calls),
      });
    if (q.schema)
      fields.push({ label: t("queries.col.schema"), value: q.schema });
    if (q.user) fields.push({ label: t("queries.col.user"), value: q.user });
    if (q.tables.length)
      fields.push({
        label: `${t("queries.col.tables")} (${t("queries.approx")})`,
        value: q.tables
          .map((x) => (x.schema ? `${x.schema}.${x.name}` : x.name))
          .join(", "),
      });
    if (q.first_seen)
      fields.push({
        label: t("queries.firstSeen"),
        value: formatDateTime(q.first_seen),
      });
    if (q.last_seen)
      fields.push({
        label: t("queries.lastSeen"),
        value: formatDateTime(q.last_seen),
      });
    if (q.truncated) fields.push({ label: "", value: t("queries.truncated") });
    if (q.sample_sql) {
      fields.push({
        label: t("queries.sample"),
        value: el(
          "div",
          "queries-sample",
          el("p", "rules-warning", t("queries.sampleWarning")),
          el("pre", "inspection-sql", q.sample_sql),
        ),
      });
    }
    const copy = el("button", "btn", t("queries.copy"));
    copy.type = "button";
    copy.dataset.action = "copy-query";
    copy.addEventListener(
      "click",
      () => void navigator.clipboard?.writeText(q.sql),
    );
    return {
      kind: "query",
      title: t("queries.title", { rank: String(q.rank) }),
      fields,
      query: { label: t("queries.sqlLabel"), sql: q.sql },
      findings: [],
      actions: copy,
    };
  }

  const selection = rowSelection(
    (tr) => tr.dataset.key,
    (key) => {
      const found =
        key === null ? undefined : current?.queries.find((q) => q.key === key);
      if (found) deps.inspect?.(() => item(found));
      else deps.inspect?.(null);
    },
  );

  function grid(info: HeavyQueriesResult): HTMLElement {
    const mysql = info.engine === "mysql";
    const heads = [
      "#",
      t("queries.col.query"),
      t("queries.col.calls"),
      t("queries.col.total"),
      t("queries.col.mean"),
      t("queries.col.max"),
      t("queries.col.rows"),
      t(
        info.rows_read_kind === "blocks"
          ? "queries.col.blocks"
          : "queries.col.examined",
      ),
      t("queries.col.schema"),
      ...(mysql ? [] : [t("queries.col.user")]),
      t("queries.col.tables"),
    ];
    const rows = info.queries.map((q) => {
      const tr = el(
        "tr",
        undefined,
        el("td", "num", String(q.rank)),
        el("td", "queries-sql", summarizeSql(q.sql)),
        el("td", "num", formatNumber(q.calls)),
        el("td", "num", formatMs(q.total_ms)),
        el("td", "num", formatMs(q.mean_ms)),
        el("td", "num", comparing ? "—" : formatMs(q.max_ms)),
        el("td", "num", comparing ? "—" : formatNumber(q.rows)),
        el("td", "num", formatNumber(q.rows_read)),
        el("td", undefined, q.schema || "—"),
        ...(mysql ? [] : [el("td", undefined, q.user ?? "—")]),
        el("td", undefined, q.tables.map((x) => x.name).join(", ") || "—"),
      );
      tr.dataset.key = q.key;
      tr.title = summarizeSql(q.sql, 400);
      return tr;
    });
    const table = el(
      "table",
      "ti-table queries-table",
      el(
        "thead",
        undefined,
        el("tr", undefined, ...heads.map((h) => el("th", undefined, h))),
      ),
      el("tbody", undefined, ...rows),
    );
    gridColumns.apply(table);
    selection.attach(table);
    return el("div", "ti-table-wrap", table);
  }

  async function turnOn(info: HeavyQueriesResult): Promise<void> {
    if (!info.intervention) return;
    const outcome = await runIntervention(
      client,
      deps.connectionId(),
      info.intervention,
      {},
      { askPassword: deps.askPassword },
    );
    if (outcome === "done") await view.refresh();
  }

  /** A comparação no formato da grade: os números são a diferença entre os dois pontos. */
  function asResult(found: CompareResult): HeavyQueriesResult {
    return {
      engine: found.engine,
      available: true,
      reason: null,
      howto: null,
      intervention: null,
      since: found.period_from,
      until: found.period_to,
      sort: found.sort,
      limit: found.limit,
      table: found.table,
      include_system: false,
      accumulated: false,
      rows_read_kind:
        found.engine === "postgresql" ? "blocks" : "rows_examined",
      candidates: found.matched,
      matched: found.matched,
      hidden: 0,
      queries: found.queries,
    };
  }

  function fill(select: HTMLSelectElement, extra: string | null): void {
    const previous = select.value;
    select.replaceChildren(
      ...(extra === null
        ? []
        : [Object.assign(el("option", undefined, extra), { value: "" })]),
      ...snapshots.map((snap) =>
        Object.assign(
          el(
            "option",
            undefined,
            `${formatDateTime(snap.taken_at)} (${formatNumber(snap.items)})`,
          ),
          { value: String(snap.id) },
        ),
      ),
    );
    const keep = [...select.options].some((o) => o.value === previous);
    select.value = keep ? previous : (select.options[0]?.value ?? "");
  }

  async function loadSnapshots(): Promise<void> {
    const res = await client.call("queries.snapshots", {
      id: deps.connectionId(),
    });
    snapshots = res.ok ? res.result : [];
    fill(fromSelect, null);
    fill(toSelect, t("queries.now"));
    toSelect.value = "";
    const comparingNow = modeSelect.value === "compare";
    fromSelect.disabled =
      toSelect.disabled =
      deleteButton.disabled =
        !comparingNow || snapshots.length === 0;
  }

  snapshotButton.addEventListener("click", () => {
    void (async () => {
      const res = await call("queries.snapshot", {});
      if (res && !res.ok) renderError(status, res.error);
      else if (res) {
        showToast(t("queries.snapshotSaved"), { kind: "success" });
        await loadSnapshots();
      }
    })();
  });
  deleteButton.addEventListener("click", () => {
    void (async () => {
      const found = snapshots.find(
        (snap) => String(snap.id) === fromSelect.value,
      );
      if (!found) return;
      const ok = await openDialog({
        title: t("queries.deleteTitle"),
        body: t("queries.deleteBody", { time: formatDateTime(found.taken_at) }),
        confirm: "queries.snapshotDelete",
        cancel: "progress.cancel",
        danger: true,
      });
      if (ok !== true) return;
      await client.call("queries.snapshot_delete", {
        id: deps.connectionId(),
        snapshot_id: found.id,
      });
      await view.refresh();
    })();
  });

  function unavailable(info: HeavyQueriesResult): HTMLElement[] {
    const parts: HTMLElement[] = [];
    const note = el(
      "p",
      "rules-warning queries-reason",
      t(`queries.reason.${info.reason ?? "not_available"}` as MessageKey),
    );
    note.dataset.reason = info.reason ?? "";
    parts.push(note);
    if (info.howto)
      parts.push(el("p", "muted", t("queries.howto", { howto: info.howto })));
    if (info.intervention) {
      const button = el("button", "btn", t("queries.turnOn"));
      button.type = "button";
      button.dataset.action = "turn-on-queries";
      button.title = t("queries.turnOnHint");
      button.addEventListener("click", () => void turnOn(info));
      parts.push(button);
    }
    return parts;
  }

  function render(): void {
    const info = current;
    if (!info) return;
    const parts: HTMLElement[] = [];
    if (!info.available) {
      parts.push(...unavailable(info));
    } else {
      const since = info.since ? formatDateTime(info.since) : null;
      const banner = comparing
        ? el(
            "p",
            "queries-accumulated",
            t("queries.comparing", {
              from: formatDateTime(comparing.period_from),
              to: comparing.to_now
                ? t("queries.now")
                : formatDateTime(comparing.period_to),
            }),
          )
        : el(
            "p",
            "queries-accumulated",
            since
              ? t("queries.accumulated", {
                  since,
                  until: formatDateTime(info.until),
                })
              : t("queries.accumulatedNoDate", {
                  until: formatDateTime(info.until),
                }),
          );
      banner.dataset.accumulated = comparing ? "false" : "true";
      parts.push(banner);
      if (comparing) {
        parts.push(el("p", "muted", t("queries.compareNote")));
        if (comparing.incomplete) {
          const warning = el(
            "p",
            "rules-warning queries-incomplete",
            t("queries.incomplete"),
          );
          warning.dataset.incomplete = "true";
          parts.push(warning);
        }
      }
      if (info.reason) parts.push(...unavailable(info));
      if (info.table)
        parts.push(
          el("p", "muted", t("queries.tableApprox", { table: info.table })),
        );
      if (info.hidden)
        parts.push(
          el("p", "muted", t("queries.hidden", { n: String(info.hidden) })),
        );
      parts.push(
        info.queries.length
          ? grid(info)
          : el(
              "p",
              "diag-empty",
              t("queries.empty", { n: formatNumber(info.candidates) }),
            ),
      );
      if (info.queries.length)
        parts.push(
          el(
            "p",
            "muted",
            t("queries.shown", {
              shown: String(info.queries.length),
              matched: formatNumber(info.matched),
              read: formatNumber(info.candidates),
            }),
          ),
        );
    }
    body.replaceChildren(...parts);
    readAt.textContent = t("tablesIndexes.readAt", {
      time: formatDateTime(info.until),
    });
    body.hidden = false;
  }

  async function call<
    K extends "queries.top" | "queries.compare" | "queries.snapshot",
  >(command: K, extra: Record<string, unknown>) {
    const id = deps.connectionId();
    const saved = typed.get(id);
    const params = { id, ...extra, ...(saved ? { password: saved } : {}) };
    let res = await client.call(command, params as never);
    if (!res.ok && res.error.code === "password_required") {
      const record = deps.connection(id);
      const password = record ? await deps.askPassword(record) : null;
      if (password === null) return null;
      typed.set(id, password);
      res = await client.call(command, { ...params, password } as never);
    }
    return res;
  }

  const view: QueriesView = {
    root,
    result: () => current,
    reset() {
      current = null;
      comparing = null;
      snapshots = [];
      body.hidden = true;
      status.hidden = true;
      readAt.textContent = "";
      deps.inspect?.(null);
    },
    async refresh() {
      refreshButton.disabled = true;
      bindText(refreshLabel, "queries.refreshing");
      status.hidden = true;
      limitInput.value = String(clampLimit(Number(limitInput.value)));
      await loadSnapshots();
      const limit = clampLimit(Number(limitInput.value));
      const table = tableInput.value.trim() || null;
      let result: HeavyQueriesResult | null = null;
      if (modeSelect.value === "compare") {
        if (fromSelect.value === "") {
          comparing = null;
          current = null;
          body.replaceChildren(el("p", "diag-empty", t("queries.noSnapshots")));
          body.hidden = false;
        } else {
          const res = await call("queries.compare", {
            from_id: Number(fromSelect.value),
            to_id: toSelect.value === "" ? null : Number(toSelect.value),
            sort: sortSelect.value,
            limit,
            table,
          });
          if (res && !res.ok) renderError(status, res.error);
          else if (res) {
            comparing = res.result as CompareResult;
            result = current = asResult(comparing);
            deps.inspect?.(null);
            render();
          }
        }
      } else {
        const res = await call("queries.top", {
          sort: sortSelect.value,
          limit,
          table,
          include_system: systemBox.checked,
        });
        if (res && !res.ok) renderError(status, res.error);
        else if (res) {
          comparing = null;
          result = current = res.result as HeavyQueriesResult;
          deps.inspect?.(null);
          render();
        }
      }
      refreshButton.disabled = false;
      bindText(refreshLabel, "queries.refresh");
      return result;
    },
  };
  return view;
}
