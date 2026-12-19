import { Download, History, RefreshCw } from "lucide";
import type { BridgeClient } from "../bridge/client";
import type { ActionKind, ActionsList, ConnectionRecord, InterventionLogEntry } from "../bridge/commands";
import { createDataGrid } from "../components/data-grid";
import { el } from "../components/dom";
import { icon } from "../components/icons";
import { createSqlBlock } from "../components/sql-block";
import type { Layout } from "../components/layout";
import { showToast } from "../components/toast";
import { bind, bindText, t, type MessageKey } from "../i18n";
import { formatDateTime } from "./tables-indexes";

export interface ActionsScreen {
  show(): Promise<void>;
  data(): ActionsList | null;
}

const KINDS: ActionKind[] = ["intervention", "finding", "grid_edit", "editor_write", "safe_mode", "setting"];

const entriesGrid = (): ReturnType<typeof createDataGrid<InterventionLogEntry>> =>
  createDataGrid<InterventionLogEntry>({
    id: "actions",
    // Exportar na barra da grade, com módulo e tabela no arquivo
    exportOrigin: () => ({ module: t("actions.title"), table: t("tableExport.tables.actions"), connection: null }),
    columns: [
      { key: "when", label: "actions.col.when", value: (e) => e.executed_at, render: (e) => el("time", "action-when", formatDateTime(e.executed_at)) },
      { key: "connection", label: "actions.col.connection", value: (e) => e.connection_name, render: (e) => el("span", "action-connection", e.connection_name || t("actions.noConnection")) },
      { key: "kind", label: "actions.col.kind", value: (e) => t(`actions.kinds.${e.kind}` as MessageKey), render: (e) => el("span", `action-kind action-kind-${e.kind}`, t(`actions.kinds.${e.kind}` as MessageKey)) },
      {
        key: "status",
        label: "actions.col.status",
        value: (e) => e.status,
        render: (e) => el("span", `action-status action-${e.status}`, t(e.status === "ok" ? "actions.ok" : "actions.error")),
      },
      {
        key: "duration",
        label: "actions.col.duration",
        numeric: true,
        value: (e) => e.duration_ms,
        render: (e) => (e.duration_ms === null ? "—" : el("span", "muted action-duration", t("actions.duration", { ms: String(e.duration_ms) }))),
      },
      { key: "sql", label: "actions.col.sql", value: (e) => e.sql, render: (e) => el("div", "action-sql", createSqlBlock({ sql: e.sql }).root) },
      { key: "result", label: "actions.col.result", value: (e) => e.result, render: (e) => (e.result ? el("span", "action-result", e.result) : "—") },
    ],
    rowKey: (e) => String(e.id),
    rowClass: (e) => `action action-row-${e.status}`,
    rowAttrs: (e) => ({ kind: e.kind }),
    tableClass: "actions-table",
  });

/** Tela "Histórico de ações": o que o usuário fez no app, com SQL, resultado e duração. */
export function createActionsScreen(layout: Layout, client: BridgeClient, connections: () => ConnectionRecord[]): ActionsScreen {
  let current: ActionsList | null = null;
  const connectionSelect = el("select", "field-input");
  connectionSelect.name = "actions-connection";
  const kindSelect = el("select", "field-input");
  kindSelect.name = "actions-kind";
  const note = el("p", "muted action-note");
  const list = el("div", "action-list");
  const grid = entriesGrid();

  const fillFilters = (): void => {
    const connection = connectionSelect.value;
    const kind = kindSelect.value;
    connectionSelect.replaceChildren(
      Object.assign(el("option", undefined, t("actions.allConnections")), { value: "" }),
      ...connections().map((c) => Object.assign(el("option", undefined, c.name), { value: String(c.id) })),
    );
    kindSelect.replaceChildren(
      Object.assign(el("option", undefined, t("actions.allKinds")), { value: "" }),
      ...KINDS.map((k) => Object.assign(el("option", undefined, t(`actions.kinds.${k}` as MessageKey)), { value: k })),
    );
    connectionSelect.value = connection;
    kindSelect.value = kind;
  };
  const params = (): { connection_id: number | null; kind: ActionKind | null } => ({
    connection_id: connectionSelect.value === "" ? null : Number(connectionSelect.value),
    kind: kindSelect.value === "" ? null : (kindSelect.value as ActionKind),
  });

  const render = (): void => {
    if (!current) return;
    grid.setRows(current.entries);
    list.replaceChildren(current.entries.length ? grid.root : el("p", "muted", t("actions.empty")));
    note.textContent = current.entries.length
      ? t("actions.showing", { shown: String(current.entries.length), total: String(current.total) })
      : "";
  };

  const load = async (): Promise<void> => {
    const res = await client.call("actions.list", params());
    if (!res.ok) {
      list.replaceChildren(el("p", "conn-status conn-status-error", res.error.message));
      return;
    }
    current = res.result;
    render();
  };

  const exportMd = async (): Promise<void> => {
    const built = await client.call("actions.export", params());
    if (!built.ok) {
      showToast(t("actions.exportFailed", { message: built.error.message }), { kind: "error" });
      return;
    }
    const saved = await client.call("report.save", { filename: built.result.filename, content: built.result.markdown });
    if (!saved.ok) showToast(t("actions.exportFailed", { message: saved.error.message }), { kind: "error" });
    else if (saved.result.path) showToast(t("actions.exported", { path: saved.result.path }), { kind: "success" });
  };

  connectionSelect.addEventListener("change", () => void load());
  kindSelect.addEventListener("change", () => void load());

  const refresh = el("button", "btn", icon(RefreshCw), bindText(el("span"), "actions.refresh"));
  refresh.type = "button";
  refresh.dataset.action = "refresh-actions";
  refresh.addEventListener("click", () => void load());
  const exportButton = el("button", "btn", icon(Download), bindText(el("span"), "actions.export"));
  exportButton.type = "button";
  exportButton.dataset.action = "export-actions";
  exportButton.addEventListener("click", () => void exportMd());

  return {
    data: () => current,
    async show() {
      layout.setActiveNav("actions");
      layout.setPanelContent(null);
      const field = (label: MessageKey, control: HTMLElement): HTMLElement =>
        el("label", "field", bindText(el("span", "field-label"), label), control);
      fillFilters();
      layout.main.replaceChildren(
        el(
          "section",
          "card diag-card actions-screen",
          el("header", "conn-detail-header", el("span", "conn-detail-icon", icon(History)), bindText(el("h2"), "actions.title")),
          bindText(el("p", "muted"), "actions.intro"),
          el("div", "action-filters", field("actions.connection", connectionSelect), field("actions.kind", kindSelect), refresh, exportButton),
          note,
          list,
        ),
      );
      bind(list, () => {
        fillFilters();
        render();
      });
      await load();
    },
  };
}
