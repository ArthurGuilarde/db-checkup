import { Download, History, RefreshCw } from "lucide";
import type { BridgeClient } from "../bridge/client";
import type { ActionKind, ActionsList, ConnectionRecord, InterventionLogEntry } from "../bridge/commands";
import { el } from "../components/dom";
import { icon } from "../components/icons";
import type { Layout } from "../components/layout";
import { showToast } from "../components/toast";
import { bind, bindText, t, type MessageKey } from "../i18n";
import { formatDateTime } from "./tables-indexes";

export interface ActionsScreen {
  show(): Promise<void>;
  data(): ActionsList | null;
}

const KINDS: ActionKind[] = ["intervention", "finding", "grid_edit", "editor_write", "safe_mode", "setting"];

function entryNode(entry: InterventionLogEntry): HTMLElement {
  const status = el("span", `action-status action-${entry.status}`);
  bindText(status, entry.status === "ok" ? "actions.ok" : "actions.error");
  const meta = el(
    "div",
    "action-meta",
    el("time", "action-when", formatDateTime(entry.executed_at)),
    el("span", "action-connection", entry.connection_name || t("actions.noConnection")),
    bindText(el("span", `action-kind action-kind-${entry.kind}`), `actions.kinds.${entry.kind}` as MessageKey),
    status,
  );
  if (entry.duration_ms !== null) meta.append(el("span", "muted action-duration", t("actions.duration", { ms: String(entry.duration_ms) })));
  const root = el("article", `action action-row-${entry.status}`, meta, el("pre", "action-sql", el("code", "tech", entry.sql)));
  if (entry.result) {
    root.append(el("p", "action-result", el("span", "finding-label", t("actions.result")), " ", entry.result));
  }
  root.dataset.kind = entry.kind;
  return root;
}

/** Tela "Histórico de ações": o que o usuário fez no app, com SQL, resultado e duração. */
export function createActionsScreen(layout: Layout, client: BridgeClient, connections: () => ConnectionRecord[]): ActionsScreen {
  let current: ActionsList | null = null;
  const connectionSelect = el("select", "field-input");
  connectionSelect.name = "actions-connection";
  const kindSelect = el("select", "field-input");
  kindSelect.name = "actions-kind";
  const note = el("p", "muted action-note");
  const list = el("div", "action-list");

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
    list.replaceChildren(...(current.entries.length ? current.entries.map(entryNode) : [el("p", "muted", t("actions.empty"))]));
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
