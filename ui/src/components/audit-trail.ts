/** Consulta do rastro de auditoria: filtros, grade de eventos, detalhe e exportação. */
import { FileDown, RotateCcw, Search } from "lucide";
import type { BridgeClient } from "../bridge/client";
import type { AuditTrailEvent, AuditTrailQuery, AuditTrailResult, ConnectionRecord } from "../bridge/commands";
import { bind, bindText, t, type MessageKey } from "../i18n";
import { createDataGrid } from "./data-grid";
import { diagnosticsModule } from "./table-export";
import { el } from "./dom";
import { icon } from "./icons";
import { createLoadingArea, runLoading } from "./loading";
import { showToast } from "./toast";

export interface AuditTrailDeps {
  connectionId: () => number;
  connection: (id: number) => ConnectionRecord | undefined;
  askPassword: (record: ConnectionRecord) => Promise<string | null>;
  /** Senha já digitada nesta tela, se houver. */
  password: () => string | undefined;
  rememberPassword: (id: number, password: string) => void;
}

export interface AuditTrail {
  root: HTMLElement;
  search(): Promise<AuditTrailResult | null>;
  result(): AuditTrailResult | null;
  /** Filtros como o usuário os preencheu (vazios ficam de fora). */
  query(): AuditTrailQuery;
  exportCsv(): Promise<void>;
  reset(): void;
}

const ACTIONS = ["INSERT", "UPDATE", "DELETE", "connect", "disconnect", "auth_failed"] as const;
const SOURCES = ["all", "trail", "log"] as const;

function show(value: unknown): string {
  if (value === null || value === undefined) return "—";
  return typeof value === "object" ? JSON.stringify(value) : String(value);
}

export function createAuditTrail(client: BridgeClient, deps: AuditTrailDeps): AuditTrail {
  let current: AuditTrailResult | null = null;
  let busy = false;

  function field(labelKey: MessageKey, control: HTMLElement): HTMLElement {
    return el("label", "audit-trail-field", bindText(el("span", "field-label"), labelKey), control);
  }
  function input(name: string, type = "text"): HTMLInputElement {
    const node = el("input", "field-input");
    node.name = name;
    node.type = type;
    return node;
  }
  function select(name: string, options: [string, () => string][]): HTMLSelectElement {
    const node = el("select", "field-input");
    node.name = name;
    for (const [value, label] of options) {
      const option = el("option", undefined, label());
      option.value = value;
      node.append(option);
    }
    bind(node, () => {
      [...node.options].forEach((o, i) => {
        o.textContent = options[i]?.[1]() ?? o.value;
      });
    });
    return node;
  }

  const user = input("trail-user");
  const start = input("trail-start", "datetime-local");
  const end = input("trail-end", "datetime-local");
  // milissegundos: o campo aceita frações de segundo
  start.step = "0.001";
  end.step = "0.001";
  const object = input("trail-object");
  const action = select("trail-action", [["", () => t("audit.trail.anyAction")], ...ACTIONS.map((a): [string, () => string] => [a, () => t(`audit.trail.actions.${a}`)])]);
  const result = select("trail-result", [
    ["", () => t("audit.trail.anyResult")],
    ["ok", () => t("audit.trail.results.ok")],
    ["error", () => t("audit.trail.results.error")],
  ]);
  const source = select("trail-source", SOURCES.map((s): [string, () => string] => [s, () => t(`audit.trail.source_${s}`)]));

  const searchButton = el("button", "btn btn-primary", icon(Search), bindText(el("span"), "audit.trail.search"));
  searchButton.type = "submit";
  searchButton.dataset.action = "trail-search";
  const clearButton = el("button", "btn", icon(RotateCcw), bindText(el("span"), "audit.trail.clear"));
  clearButton.type = "button";
  clearButton.dataset.action = "trail-clear";
  const exportButton = el("button", "btn", icon(FileDown), bindText(el("span"), "audit.trail.exportCsv"));
  exportButton.type = "button";
  exportButton.dataset.action = "trail-export";
  exportButton.disabled = true;

  const form = el(
    "form",
    "audit-trail-form",
    field("audit.trail.user", user),
    field("audit.trail.start", start),
    field("audit.trail.end", end),
    field("audit.trail.object", object),
    field("audit.trail.action", action),
    field("audit.trail.result", result),
    field("audit.trail.source", source),
    el("div", "audit-trail-buttons", searchButton, clearButton, exportButton),
  );

  const detail = el("section", "card audit-trail-detail");
  const notes = el("div", "audit-trail-notes");
  const summary = el("p", "muted audit-trail-summary");

  const grid = createDataGrid<AuditTrailEvent>({
    id: "audit-trail",
    // Exportar na barra da grade, com módulo e tabela no arquivo
    exportOrigin: () => ({ module: diagnosticsModule("audit"), table: t("tableExport.tables.auditTrail") }),
    exportClient: client,
    columns: [
      { key: "at", label: "audit.trail.col.at", value: (e) => e.at, render: (e) => e.at_local },
      { key: "source", label: "audit.trail.col.source", value: (e) => e.source, render: (e) => t(`audit.trail.sourceName.${e.source}`) },
      { key: "user", label: "audit.trail.col.user", value: (e) => e.user },
      { key: "host", label: "audit.trail.col.host", value: (e) => e.host },
      { key: "application", label: "audit.trail.col.application", value: (e) => e.application },
      { key: "object", label: "audit.trail.col.object", value: (e) => e.object },
      { key: "action", label: "audit.trail.col.action", value: (e) => e.action, render: (e) => t(`audit.trail.actions.${e.action}` as MessageKey) },
      { key: "result", label: "audit.trail.col.result", value: (e) => e.result, render: (e) => t(`audit.trail.results.${e.result === "ok" ? "ok" : "error"}`) },
      { key: "rows", label: "audit.trail.col.rows", numeric: true, value: (e) => e.rows },
    ],
    rowKey: (e) => e.key,
    defaultSort: { key: "at", dir: "desc" },
    rowAttrs: (e) => ({ result: e.result === "ok" ? "ok" : "error", source: e.source }),
    onSelect: (event) => renderDetail(event),
  });

  const loading = createLoadingArea({ timeoutMs: 120_000, onRetry: () => void api.search() });
  // a grade só entra na tela com o primeiro resultado (a tela de diagnóstico procura `.ti-table`)
  loading.content.append(notes, summary, detail);

  const root = el("div", "audit-trail", bindText(el("p", "muted lock-intro"), "audit.trail.intro"), form, loading.root);
  bind(root, () => {
    if (current) paint();
    else renderDetail(null);
  });

  function renderDetail(event: AuditTrailEvent | null): void {
    detail.replaceChildren(bindText(el("h3"), "audit.trail.detailTitle"));
    if (!event) {
      detail.append(bindText(el("p", "muted"), "audit.trail.detailNone"));
      return;
    }
    const fields = el(
      "dl",
      "audit-trail-facts",
      ...(
        [
          ["audit.trail.col.at", event.at_local],
          ["audit.trail.col.user", event.user || "—"],
          ["audit.trail.col.host", event.host || "—"],
          ["audit.trail.col.application", event.application || "—"],
          ["audit.trail.col.object", event.object || "—"],
          ["audit.trail.col.action", t(`audit.trail.actions.${event.action}` as MessageKey)],
          ["audit.trail.col.result", t(`audit.trail.results.${event.result === "ok" ? "ok" : "error"}`)],
        ] as [MessageKey, string][]
      ).flatMap(([label, value]) => [el("dt", undefined, t(label)), el("dd", undefined, value)]),
    );
    detail.append(fields);
    if (!event.before && !event.after) {
      detail.append(bindText(el("p", "muted"), "audit.trail.noValues"));
      return;
    }
    const columns = [...new Set([...Object.keys(event.before ?? {}), ...Object.keys(event.after ?? {})])];
    const head = el("tr", undefined, bindText(el("th"), "audit.trail.column"), bindText(el("th"), "audit.trail.before"), bindText(el("th"), "audit.trail.after"));
    const body = columns.map((c) => {
      const row = el("tr", event.changed.includes(c) ? "audit-trail-changed" : undefined, el("td", undefined, c), el("td", undefined, show(event.before?.[c])), el("td", undefined, show(event.after?.[c])));
      row.dataset.column = c;
      return row;
    });
    detail.append(el("table", "audit-trail-diff", el("thead", undefined, head), el("tbody", undefined, ...body)));
  }

  function paint(): void {
    if (!current) return;
    const messages: HTMLElement[] = [];
    if (!current.trail_exists && !current.trail_error && (source.value === "all" || source.value === "trail")) {
      messages.push(el("p", "rules-warning audit-trail-note", t("audit.trail.noTrail")));
    }
    if (current.trail_error) messages.push(el("p", "rules-warning audit-trail-note", t("audit.trail.trailError", { message: current.trail_error })));
    if (current.log && !current.log.readable) {
      messages.push(el("p", "muted audit-trail-note", t("audit.trail.logOff", { reason: current.log.reason ?? "—" })));
    }
    notes.replaceChildren(...messages);
    summary.textContent = `${t("audit.trail.count", { count: String(current.events.length) })} · ${t("audit.trail.readAt", { at: current.read_at })} · ${current.zone}`;
    if (current.truncated) summary.textContent += ` · ${t("audit.trail.truncated", { limit: String(current.limit) })}`;
    if (!grid.root.isConnected) summary.after(grid.root);
    grid.setRows(current.events);
  }

  function query(): AuditTrailQuery {
    const q: AuditTrailQuery = {};
    if (user.value.trim()) q.user = user.value.trim();
    if (start.value) q.start = start.value;
    if (end.value) q.end = end.value;
    if (object.value.trim()) q.object = object.value.trim();
    if (action.value) q.action = action.value;
    if (result.value) q.result = result.value;
    if (source.value !== "all") q.source = source.value as AuditTrailQuery["source"];
    return q;
  }

  async function load(id: number, record: ConnectionRecord): Promise<AuditTrailResult> {
    const q = query();
    let password = deps.password();
    const args = (): { id: number; query: AuditTrailQuery; password?: string } => ({ id, query: q, ...(password === undefined ? {} : { password }) });
    let res = await client.call("audit.trail_search", args());
    if (!res.ok && res.error.code === "password_required") {
      const asked = await deps.askPassword(record);
      if (asked === null) throw new Error(t("audit.trail.noPassword"));
      password = asked;
      deps.rememberPassword(id, asked);
      res = await client.call("audit.trail_search", args());
    }
    if (!res.ok) throw new Error(res.error.message);
    return res.result;
  }

  const api: AuditTrail = {
    root,
    result: () => current,
    query,
    async search() {
      const id = deps.connectionId();
      const record = deps.connection(id);
      if (!record || busy) return null;
      busy = true;
      searchButton.disabled = true;
      try {
        const found = await runLoading(loading, () => load(id, record), t("audit.trail.step"));
        if (!found || deps.connectionId() !== id) return null;
        current = found;
        exportButton.disabled = found.events.length === 0;
        renderDetail(null);
        paint();
        return found;
      } finally {
        busy = false;
        searchButton.disabled = false;
      }
    },
    async exportCsv() {
      if (!current || current.events.length === 0) return;
      const built = await client.call("audit.trail_export", { events: grid.rows() });
      if (!built.ok) {
        showToast(t("audit.trail.failed", { message: built.error.message }), { kind: "error", durationMs: 8000 });
        return;
      }
      const saved = await client.call("report.save", { filename: built.result.filename, content: built.result.content });
      if (!saved.ok) showToast(t("report.failed", { message: saved.error.message }), { kind: "error", durationMs: 8000 });
      else if (saved.result.path) showToast(t("audit.trail.exported", { path: saved.result.path }), { kind: "success", durationMs: 8000 });
    },
    reset() {
      current = null;
      exportButton.disabled = true;
      notes.replaceChildren();
      summary.textContent = "";
      grid.setRows([]);
      renderDetail(null);
    },
  };

  form.addEventListener("submit", (event) => {
    event.preventDefault();
    void api.search();
  });
  clearButton.addEventListener("click", () => {
    form.reset();
  });
  exportButton.addEventListener("click", () => void api.exportCsv());
  renderDetail(null);
  return api;
}
