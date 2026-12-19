import { FileSearch, FileX, RefreshCw, Search } from "lucide";
import type { BridgeClient } from "../bridge/client";
import type { AccessEntry, AccessLog, AccessLogResult, ConnectionRecord } from "../bridge/commands";
import { createDataGrid } from "../components/data-grid";
import { diagnosticsModule } from "../components/table-export";
import type { InspectionItem } from "../components/inspection";
import { el } from "../components/dom";
import { createLoadingArea, withLoadingArea } from "../components/loading";
import { createFindingList } from "../components/finding-list";
import { runIntervention } from "../components/intervention";
import { icon } from "../components/icons";
import { fillTemplate, techName } from "../components/tech";
import { bind, bindAttr, bindText, t, type MessageKey } from "../i18n";
import { renderError } from "./connections";
import { ruleErrorItem } from "./rule-errors";
import { formatDateTime, formatNumber } from "./tables-indexes";
import { gateIntervention } from "../components/privileges";

export const EVENTS: AccessEntry["event"][] = ["connect", "disconnect", "auth_failed"];

export interface AccessFilters {
  event: AccessEntry["event"] | "all";
  search: string;
}

export function filterEntries(entries: AccessEntry[], filters: AccessFilters): AccessEntry[] {
  const search = filters.search.trim().toLowerCase();
  return entries.filter((e) => {
    if (filters.event !== "all" && e.event !== filters.event) return false;
    if (!search) return true;
    return [e.user, e.client, e.database, e.application, e.pid].some((text) => text.toLowerCase().includes(search));
  });
}

/** O que falta para o usuário ler o log, com os nomes técnicos de cada banco. */
function permissionHint(log: AccessLog): HTMLElement {
  const node = el("span", "access-permission");
  node.append(
    log.engine === "postgresql"
      ? fillTemplate(t("accessLog.permissionPg"), {
          roles: el("span", undefined, techName("pg_monitor"), " + ", techName("pg_read_server_files")),
        })
      : fillTemplate(t("accessLog.permissionMy"), { table: techName("mysql.general_log") }),
    ".",
  );
  return node;
}

/** Intervenção que liga o log de acesso de cada banco. */
export const ENABLE_LOG: Record<AccessLog["engine"], string> = {
  postgresql: "postgresql.logs.enable_connections",
  mysql: "mysql.logs.enable_general_log",
};

/** Oferece ligar com o log desligado; no MySQL, também quando ele só grava em arquivo. */
export function canEnable(log: AccessLog): boolean {
  return !log.enabled || (log.engine === "mysql" && log.reason === "log_to_file");
}

/** Estado do registro de acessos: ligado ou não, a configuração e, se não dá para ler, por quê. */
export function renderAccessStatus(log: AccessLog, enable?: HTMLElement): HTMLElement {
  const ok = log.enabled && log.readable;
  const head = el(
    "p",
    `access-state ${log.enabled ? "access-on" : "access-off"}`,
    icon(log.enabled ? FileSearch : FileX),
    el("strong", undefined, t(log.enabled ? "accessLog.on" : "accessLog.off")),
  );
  head.dataset.enabled = String(log.enabled);
  const settings = el(
    "dl",
    "access-settings",
    ...Object.entries(log.settings).flatMap(([name, value]) => [el("dt", undefined, techName(name)), el("dd", undefined, techName(value))]),
  );
  const parts: HTMLElement[] = [head, el("p", "field-label", t("accessLog.settings")), settings];
  if (log.reason) {
    const reason = el("p", log.enabled ? "rules-warning access-reason" : "access-reason");
    reason.dataset.reason = log.reason;
    reason.append(
      fillTemplate(t(`accessLog.reason.${log.reason}` as MessageKey), {
        destination: techName((log.destinations ?? []).join(", ") || log.settings.log_destination || "?"),
      }),
    );
    if (log.reason === "permission_denied") reason.append(" ", permissionHint(log));
    parts.push(reason);
  }
  if (ok && log.source) {
    parts.push(el("p", "muted access-source", t("accessLog.source"), " ", techName(log.source)));
  }
  if (ok && log.format) {
    const all = log.destinations ?? [];
    const note = el("p", "muted access-format");
    note.dataset.format = log.format;
    note.append(
      fillTemplate(t(all.length > 1 ? "accessLog.formatChosenOf" : "accessLog.formatChosen"), {
        format: techName(log.format),
        all: techName(all.join(", ")),
      }),
    );
    parts.push(note);
  }
  if (enable) parts.push(el("div", "access-enable", enable));
  const card = el("section", "access-status", ...parts);
  card.dataset.readable = String(log.readable);
  return card;
}

export interface AccessLogDeps {
  connectionId: () => number;
  connection: (id: number) => ConnectionRecord | undefined;
  askPassword: (record: ConnectionRecord) => Promise<string | null>;
  /** Mostra o item selecionado na Inspeção; null limpa. */
  inspect?: (build: (() => InspectionItem) | null) => void;
}

export interface AccessLogView {
  root: HTMLElement;
  refresh(): Promise<AccessLogResult | null>;
  reset(): void;
  result(): AccessLogResult | null;
}

/** Tela de logs de acesso: se o servidor registra acessos e quais foram os recentes. */
export function createAccessLogView(client: BridgeClient, deps: AccessLogDeps): AccessLogView {
  let current: AccessLogResult | null = null;
  const filters: AccessFilters = { event: "all", search: "" };
  const typed = new Map<number, string>();

  const refreshLabel = bindText(el("span"), "accessLog.refresh");
  interface Row {
    index: number;
    entry: AccessEntry;
  }
  const dash = (v: string): Node | string => (v ? techName(v) : "—");
  // Clicar numa linha do log abre os detalhes do acesso na Inspeção
  const grid = createDataGrid<Row>({
    id: "access-log",
    // Exportar na barra da grade, com módulo e tabela no arquivo
    exportOrigin: () => ({ module: diagnosticsModule("access-log"), table: t("tableExport.tables.accessLog") }),
    exportClient: client,
    columns: [
      { key: "at", label: "accessLog.col.at", value: (r) => r.entry.at ?? null, render: (r) => (r.entry.at ? formatDateTime(r.entry.at) : "—") },
      {
        key: "event",
        label: "accessLog.col.event",
        value: (r) => t(`accessLog.event.${r.entry.event}`),
        render: (r) => el("span", `access-event access-event-${r.entry.event}`, t(`accessLog.event.${r.entry.event}`)),
      },
      { key: "user", label: "accessLog.col.user", value: (r) => r.entry.user, render: (r) => dash(r.entry.user) },
      { key: "client", label: "accessLog.col.client", value: (r) => r.entry.client, render: (r) => dash(r.entry.client) },
      { key: "database", label: "accessLog.col.database", value: (r) => r.entry.database, render: (r) => dash(r.entry.database) },
      { key: "application", label: "accessLog.col.application", value: (r) => r.entry.application, render: (r) => dash(r.entry.application) },
      { key: "pid", label: "accessLog.col.pid", value: (r) => r.entry.pid, render: (r) => dash(r.entry.pid) },
    ],
    rowKey: (r) => String(r.index),
    rowAttrs: (r) => ({ event: r.entry.event }),
    tableClass: "access-table",
    onSelect(row) {
      if (!row) {
        deps.inspect?.(null);
        return;
      }
      const entry = row.entry;
      deps.inspect?.(() => ({
        kind: "log",
        title: `${t(`accessLog.event.${entry.event}`)} · ${entry.at ? formatDateTime(entry.at) : "—"}`,
        fields: (["user", "client", "database", "application", "pid"] as const).map((c) => ({
          label: t(`accessLog.col.${c}`),
          value: entry[c] || "—",
        })),
        findings: [],
      }));
    },
  });
  const refreshButton = el("button", "btn btn-primary", icon(RefreshCw), refreshLabel);
  refreshButton.type = "button";
  refreshButton.dataset.action = "refresh-access-log";
  refreshButton.addEventListener("click", () => void view.refresh());
  const readAt = el("span", "ti-read-at muted");
  const status = el("div", "conn-status");
  status.hidden = true;

  const eventSelect = el("select", "field-input ti-filter");
  eventSelect.name = "access-event";
  bindAttr(eventSelect, "aria-label", "accessLog.filterEvent");
  eventSelect.addEventListener("change", () => {
    filters.event = eventSelect.value as AccessFilters["event"];
    render();
  });
  const searchInput = el("input", "field-input ti-search");
  searchInput.type = "search";
  searchInput.name = "access-search";
  bindAttr(searchInput, "placeholder", "accessLog.search");
  bindAttr(searchInput, "aria-label", "accessLog.search");
  searchInput.addEventListener("input", () => {
    filters.search = searchInput.value;
    render();
  });

  const statusHost = el("div");
  const entriesHost = el("div", "access-entries");
  const findingsHost = el("div", "ti-findings");
  const body = el("div", "ti-body", statusHost, entriesHost, findingsHost);
  body.hidden = true;
  const loading = createLoadingArea({ timeoutMs: 120_000, onRetry: () => void view.refresh() });
  loading.content.append(body);
  const root = el(
    "div",
    "access-view",
    el("div", "ti-header", refreshButton, readAt, el("span", "spacer")),
    bindText(el("p", "muted lock-intro"), "accessLog.intro"),
    status,
    loading.root,
  );
  bind(root, () => {
    if (current) render();
  });

  /** Nota extra no diálogo do PostgreSQL quando o log nem vai para arquivo. */
  function collectorNote(log: AccessLog): HTMLElement | null {
    const value = log.settings.logging_collector;
    if (log.engine !== "postgresql" || value === undefined || value === "on") return null;
    const note = el("p", "rules-warning access-collector-note");
    note.append(fillTemplate(t("accessLog.collectorNote"), { value: techName(value) }));
    return note;
  }

  function enableButton(log: AccessLog): HTMLElement | undefined {
    if (!canEnable(log)) return undefined;
    const button = el("button", "btn btn-danger-ghost", icon(FileSearch), bindText(el("span"), "accessLog.enable"));
    button.type = "button";
    button.dataset.action = "enable-access-log";
    bindAttr(button, "title", "accessLog.enableHint");
    gateIntervention(button, deps.connectionId, ENABLE_LOG[log.engine]);
    button.addEventListener("click", () => {
      button.disabled = true;
      const note = collectorNote(log);
      void runIntervention(client, deps.connectionId(), ENABLE_LOG[log.engine], {}, {
        askPassword: deps.askPassword,
        ...(note ? { extra: () => note } : {}),
      }).then(async (outcome) => {
        button.disabled = false;
        // ligou: relê para mostrar o estado novo
        if (outcome === "done") await view.refresh();
      });
    });
    return button;
  }

  function render(): void {
    if (!current) return;
    const { access_log: log, findings, errors } = current;
    statusHost.replaceChildren(renderAccessStatus(log, enableButton(log)));

    if (log.readable) {
      eventSelect.replaceChildren(
        ...[["all", t("accessLog.allEvents")] as const, ...EVENTS.map((e) => [e, t(`accessLog.event.${e}`)] as const)].map(
          ([value, text]) => {
            const option = el("option", undefined, text);
            option.value = value;
            return option;
          },
        ),
      );
      eventSelect.value = filters.event;
      const rows = filterEntries(log.entries, filters);
      grid.setRows(rows.map((entry) => ({ entry, index: log.entries.indexOf(entry) })));
      const parts: HTMLElement[] = [
        el("h3", "ti-findings-title", t("accessLog.count", { count: formatNumber(log.entries.length) })),
        el("div", "ti-toolbar", el("label", "ti-search-wrap", icon(Search), searchInput), eventSelect),
      ];
      if (log.truncated) {
        const note = el("p", "rules-warning", t("accessLog.truncated"));
        note.dataset.note = "truncated";
        parts.push(note);
      }
      parts.push(
        !log.entries.length
          ? el("p", "diag-empty access-none", t("accessLog.none"))
          : rows.length
            ? el("div", "ti-table-wrap", grid.root)
            : el("p", "diag-empty ti-empty", t("accessLog.noMatch")),
      );
      entriesHost.replaceChildren(...parts);
    } else {
      entriesHost.replaceChildren();
    }

    const findingNodes: HTMLElement[] = [
      el("h3", "ti-findings-title", t("accessLog.findingsTitle", { count: formatNumber(findings.length) })),
    ];
    if (errors.length) {
      findingNodes.push(
        el("section", "diag-errors", el("h3", undefined, t("diagnostics.errorsTitle")), el("ul", undefined, ...errors.map(ruleErrorItem))),
      );
    }
    findingNodes.push(
      findings.length
        ? createFindingList(findings)
        : el("p", "diag-empty", t(current.rules_run ? "accessLog.noFindings" : "diagnostics.noRules")),
    );
    findingsHost.replaceChildren(...findingNodes);
    readAt.textContent = t("tablesIndexes.readAt", { time: formatDateTime(current.read_at) });
    body.hidden = false;
  }

  async function load(): Promise<AccessLogResult | null> {
    const id = deps.connectionId();
    const saved = typed.get(id);
    let res = await client.call("logs.access", saved ? { id, password: saved } : { id });
    if (!res.ok && res.error.code === "password_required") {
      const record = deps.connection(id);
      const password = record ? await deps.askPassword(record) : null;
      if (password === null) return null;
      typed.set(id, password);
      res = await client.call("logs.access", { id, password });
    }
    if (!res.ok) {
      renderError(status, res.error);
      return null;
    }
    return res.result;
  }

  const view: AccessLogView = {
    root,
    result: () => current,
    reset() {
      current = null;
      body.hidden = true;
      status.hidden = true;
      readAt.textContent = "";
    },
    async refresh() {
      refreshButton.disabled = true;
      status.hidden = true;
      const result = await load();
      refreshButton.disabled = false;
      if (result) {
        current = result;
        render();
      }
      return result;
    },
  };
  view.refresh = withLoadingArea(loading, view.refresh, () => t("accessLog.loadingStep"));
  return view;
}
