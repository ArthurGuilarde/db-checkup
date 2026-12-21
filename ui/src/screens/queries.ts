import { ChartLine, RefreshCw } from "lucide";
import type { BridgeClient } from "../bridge/client";
import type {
  CompareResult,
  ConnectionRecord,
  HeavyQueriesResult,
  HeavyQuery,
  QuerySort,
  SnapshotInfo,
} from "../bridge/commands";
import { createDataGrid, type DataGrid, type GridColumn } from "../components/data-grid";
import { diagnosticsModule } from "../components/table-export";
import { openDialog } from "../components/dialog";
import { showToast } from "../components/toast";
import { el } from "../components/dom";
import { createLoadingArea, withLoadingArea } from "../components/loading";
import { createSqlBlock } from "../components/sql-block";
import { icon } from "../components/icons";
import type { InspectionItem } from "../components/inspection";
import { runIntervention } from "../components/intervention";
import { bind, bindAttr, bindText, getLanguage, t, type MessageKey } from "../i18n";
import { renderError } from "./connections";
import { formatDateTime, formatNumber } from "./tables-indexes";
import { gateIntervention } from "../components/privileges";
import { openTrackQueryDialog } from "../components/tracking-dialog";
import { queryCutBadge } from "./clients";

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
  /** Depois de criar um acompanhamento: abre a aba Acompanhar nele. */
  openTracking?: (trackingId: number) => void;
}

export interface QueriesView {
  root: HTMLElement;
  /** Filtra pela tabela e relê (o "Ver em Consultas" da aba Acompanhar). */
  focusTable(table: string | null): Promise<void>;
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
  for (const value of QUERY_SORTS)
    sortSelect.append(Object.assign(el("option", undefined, value), { value }));
  // As opções existem antes do bind: o nome legível aparece desde a primeira vez
  bind(sortSelect, (node) => {
    node.setAttribute("aria-label", t("queries.sortLabel"));
    for (const option of [...node.options])
      option.textContent = t(`queries.sort.${option.value}` as MessageKey);
  });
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
  /** Banco / schema inteiro: "Todos" mais os que apareceram na última leitura. */
  const schemaSelect = el("select", "field-input queries-schema");
  schemaSelect.name = "queries-schema";
  bind(schemaSelect, (node) => {
    node.setAttribute("aria-label", t("queries.schemaLabel"));
    const first = node.options[0];
    if (first && first.value === "") first.textContent = t("queries.schemaAll");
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
  for (const value of ["total", "compare"])
    modeSelect.append(Object.assign(el("option", undefined, value), { value }));
  bind(modeSelect, (node) => {
    node.setAttribute("aria-label", t("queries.modeLabel"));
    for (const option of [...node.options])
      option.textContent = t(`queries.mode.${option.value}` as MessageKey);
  });
  const fromSelect = el("select", "field-input queries-from");
  fromSelect.name = "queries-from";
  const toSelect = el("select", "field-input queries-to");
  toSelect.name = "queries-to";
  bind(fromSelect, (node) => {
    node.setAttribute("aria-label", t("queries.fromLabel"));
    const first = node.options[0];
    if (first && first.value === "") first.textContent = t("queries.noSnapshotOption");
  });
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
  /** Campo com o nome sempre visível: nada de select sem rótulo. */
  const labeled = (caption: MessageKey, control: HTMLElement): HTMLElement =>
    el("label", "queries-field", bindText(el("span", "queries-field-label muted"), caption), control);
  const compareBar = el(
    "div",
    "ti-header queries-compare",
    labeled("queries.modeLabel", modeSelect),
    labeled("queries.fromLabel", fromSelect),
    labeled("queries.toLabel", toSelect),
    deleteButton,
    el("span", "spacer"),
    snapshotButton,
  );
  for (const control of [
    sortSelect,
    limitInput,
    schemaSelect,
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
  // Nenhum select começa vazio: o De mostra "Nenhum snapshot" e o Até mostra "Agora"
  fill(fromSelect, null);
  fill(toSelect, t("queries.now"));
  fillSchemas([]);
  const body = el("div", "ti-body queries-body");
  body.hidden = true;
  const loading = createLoadingArea({ timeoutMs: 120_000, onRetry: () => void view.refresh() });
  loading.content.append(body);
  const root = el(
    "div",
    "queries-view",
    el(
      "div",
      "ti-header",
      refreshButton,
      readAt,
      el("span", "spacer"),
      labeled("queries.sortLabel", sortSelect),
      labeled("queries.limitLabel", limitInput),
      labeled("queries.schemaLabel", schemaSelect),
      tableInput,
      systemLabel,
    ),
    bindText(el("p", "muted lock-intro"), "queries.intro"),
    bindText(el("p", "muted queries-rows-meaning"), "queries.rowMeaning"),
    compareBar,
    status,
    loading.root,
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
    if (q.hint)
      fields.unshift({
        label: t("queries.whatItMeans"),
        value: el("div", "queries-hint-meaning", el("strong", undefined, q.hint.title[getLanguage()]), el("p", undefined, q.hint.meaning[getLanguage()])),
      });
    const full = q.full_sql || null;
    if (full) {
      // o inteiro vai no bloco principal; o normalizado (cortado) fica como referência
      fields.push({
        label: t("queries.cut.normalized"),
        value: createSqlBlock({ sql: q.sql, className: "inspection-sql" }).root,
      });
    }
    if (q.sample_sql && !(full && q.full_sql_source === "sample")) {
      const sampleCut = q.sample_truncated && info?.text_limits
        ? el("p", "rules-warning", t("queries.cut.sample", { bytes: formatNumber(info.text_limits.sql_text) }))
        : null;
      fields.push({
        label: t("queries.sample"),
        value: el(
          "div",
          "queries-sample",
          el("p", "rules-warning", t("queries.sampleWarning")),
          ...(sampleCut ? [sampleCut] : []),
          createSqlBlock({ sql: q.sample_sql, className: "inspection-sql" }).root,
        ),
      });
    }
    const reason = cutReason(q);
    const copy = el("button", "btn", t("queries.copy"));
    copy.type = "button";
    copy.dataset.action = "copy-query";
    copy.addEventListener("click", () => {
      void navigator.clipboard?.writeText(full ?? q.sql);
      if (reason) showToast(t("queries.cut.copied"), { kind: "warning" });
    });
    let note: HTMLElement | null = null;
    if (full) note = el("p", "queries-full-note", t(q.full_sql_source === "saved" ? "queries.cut.savedNote" : "queries.cut.fullNote"));
    else if (reason) {
      note = el("p", "client-query-cut-note", reason);
      note.dataset.note = "query-cut";
    }
    return {
      kind: "query",
      title: t("queries.title", { rank: String(q.rank) }),
      fields,
      query: {
        label: full ? fullLabel(q) : t("queries.sqlLabel"),
        sql: full ?? q.sql,
        note,
      },
      findings: [],
      actions: copy,
    };
  }

  /** De onde veio o texto inteiro mostrado na Inspeção. */
  function fullLabel(q: HeavyQuery): string {
    if (q.full_sql_source === "saved")
      return t("queries.cut.fullSaved", { when: q.full_sql_seen_at ? formatDateTime(q.full_sql_seen_at) : "—" });
    return t(q.full_sql_source === "running" ? "queries.cut.fullRunning" : "queries.cut.fullSample");
  }

  /** Por que o texto da consulta está cortado e como ver inteiro; null se está inteiro. */
  function cutReason(q: HeavyQuery): string | null {
    if (!q.truncated || q.full_sql) return null;
    const limits = current?.text_limits;
    const bytes = formatNumber(limits?.digest ?? 1024);
    const sqlBytes = formatNumber(limits?.sql_text ?? 1024);
    return `${t("queries.cut.server", { bytes })} ${t("queries.cut.howto", { sqlBytes })}`;
  }

  let queryGrid: { signature: string; grid: DataGrid<HeavyQuery> } | null = null;

  /** Botão Acompanhar de cada linha: abre o diálogo com a linha como versão atual. */
  function trackButton(q: HeavyQuery): HTMLElement {
    const button = el("button", "btn btn-small btn-track", icon(ChartLine), bindText(el("span"), "tracking.track"));
    button.type = "button";
    button.dataset.action = "track-query";
    button.dataset.key = q.key;
    bindAttr(button, "title", "tracking.trackHint");
    button.addEventListener("click", (event) => {
      event.stopPropagation();
      button.disabled = true;
      void openTrackQueryDialog(client, { ...deps, openTracking: deps.openTracking }, q).finally(() => {
        button.disabled = false;
      });
    });
    return button;
  }

  function queryColumns(info: HeavyQueriesResult): GridColumn<HeavyQuery>[] {
    const mysql = info.engine === "mysql";
    const readKey: MessageKey = info.rows_read_kind === "blocks" ? "queries.col.blocks" : "queries.col.examined";
    return [
      { key: "rank", label: "queries.col.rank", numeric: true, value: (q) => q.rank, render: (q) => String(q.rank) },
      {
        key: "query",
        label: "queries.col.query",
        value: (q) => q.sql,
        hint: (q) => q.sql || null,
        render: (q) => {
          const cell = el("div", "queries-cell");
          cell.append(el("span", "queries-sql", summarizeSql(q.full_sql || q.sql)));
          const reason = cutReason(q);
          if (reason) cell.append(queryCutBadge(reason));
          cell.append(trackButton(q));
          if (q.hint) {
            const chip = el("span", "queries-hint", q.hint.title[getLanguage()]);
            chip.dataset.hint = q.hint.id;
            chip.title = q.hint.meaning[getLanguage()];
            cell.append(chip);
          }
          return cell;
        },
      },
      { key: "calls", label: "queries.col.calls", numeric: true, value: (q) => q.calls, render: (q) => formatNumber(q.calls) },
      { key: "total", label: "queries.col.total", numeric: true, value: (q) => q.total_ms, render: (q) => formatMs(q.total_ms) },
      { key: "mean", label: "queries.col.mean", numeric: true, value: (q) => q.mean_ms, render: (q) => formatMs(q.mean_ms) },
      { key: "max", label: "queries.col.max", numeric: true, value: (q) => (comparing ? null : q.max_ms), render: (q) => (comparing ? "—" : formatMs(q.max_ms)) },
      { key: "rows", label: "queries.col.rows", numeric: true, value: (q) => (comparing ? null : q.rows), render: (q) => (comparing ? "—" : formatNumber(q.rows)) },
      { key: "read", label: readKey, numeric: true, value: (q) => q.rows_read, render: (q) => formatNumber(q.rows_read) },
      { key: "schema", label: "queries.col.schema", value: (q) => q.schema, render: (q) => q.schema || "—" },
      ...(mysql ? [] : [{ key: "user", label: "queries.col.user" as MessageKey, value: (q: HeavyQuery) => q.user, render: (q: HeavyQuery) => q.user ?? "—" }]),
      { key: "tables", label: "queries.col.tables", value: (q) => q.tables.map((x) => x.name).join(", "), render: (q) => q.tables.map((x) => x.name).join(", ") || "—" },
    ];
  }

  /** A grade única; refeita só se as colunas mudam (outro banco, outra unidade de leitura). */
  function grid(info: HeavyQueriesResult): HTMLElement {
    const signature = `${info.engine}/${info.rows_read_kind}`;
    if (!queryGrid || queryGrid.signature !== signature) {
      queryGrid = {
        signature,
        grid: createDataGrid<HeavyQuery>({
          id: "queries",
          // Exportar na barra da grade, com módulo e tabela no arquivo
          exportOrigin: () => ({ module: diagnosticsModule("queries"), table: t("tableExport.tables.queries") }),
          exportClient: client,
          columns: queryColumns(info),
          rowKey: (q) => q.key,
          rowAttrs: (q) => ({ key: q.key }),
          tableClass: "queries-table",
          rowSignature: (q) => JSON.stringify([q, comparing !== null]),
          onSelect(found) {
            if (found) deps.inspect?.(() => item(found));
            else deps.inspect?.(null);
          },
        }),
      };
    }
    queryGrid.grid.setRows(info.queries);
    return el("div", "ti-table-wrap", queryGrid.grid.root);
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
      schema: found.schema,
      schemas: found.schemas,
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
        ? snapshots.length
          ? []
          : [Object.assign(el("option", undefined, t("queries.noSnapshotOption")), { value: "" })]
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

  /** Opções do seletor de banco/schema; o escolhido continua mesmo que não venha na lista. */
  function fillSchemas(names: string[]): void {
    const previous = schemaSelect.value;
    const all = previous && !names.includes(previous) ? [previous, ...names] : names;
    schemaSelect.replaceChildren(
      Object.assign(el("option", undefined, t("queries.schemaAll")), { value: "" }),
      ...all.map((name) => Object.assign(el("option", undefined, name), { value: name })),
    );
    schemaSelect.value = previous;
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
      gateIntervention(button, deps.connectionId, info.intervention);
      button.addEventListener("click", () => void turnOn(info));
      parts.push(button);
    }
    return parts;
  }

  function render(): void {
    const info = current;
    if (!info) return;
    fillSchemas(info.schemas ?? []);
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
      if (info.schema)
        parts.push(
          el("p", "muted queries-schema-note", t("queries.schemaApprox", { schema: info.schema })),
        );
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
    async focusTable(table) {
      modeSelect.value = "total";
      tableInput.value = table ?? "";
      schemaSelect.value = "";
      await view.refresh();
    },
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
      status.hidden = true;
      limitInput.value = String(clampLimit(Number(limitInput.value)));
      await loadSnapshots();
      const limit = clampLimit(Number(limitInput.value));
      const table = tableInput.value.trim() || null;
      const schema = schemaSelect.value || null;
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
            schema,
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
          schema,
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
      return result;
    },
  };
  view.refresh = withLoadingArea(loading, view.refresh, () => t("queries.loadingStep"));
  return view;
}
