import { AlertTriangle, RefreshCw } from "lucide";
import type { BridgeClient } from "../bridge/client";
import type {
  ConnectionRecord,
  Engine,
  ConnectionUsage,
  ServerLimit,
  ServerLimitGroup,
  ServerOverride,
  ServerResult,
} from "../bridge/commands";
import { createDataGrid, type GridColumn } from "../components/data-grid";
import { diagnosticsModule } from "../components/table-export";
import { openDialog } from "../components/dialog";
import { el } from "../components/dom";
import { createLoadingArea, withLoadingArea } from "../components/loading";
import { runIntervention } from "../components/intervention";
import { icon } from "../components/icons";
import { formatLimit, formatLimitText, ZERO_IS_NONE } from "../components/limit-format";
import { techName } from "../components/tech";
import { bind, bindText, getLanguage, t, type MessageKey } from "../i18n";
import { renderError } from "./connections";
import { formatDateTime, formatNumber } from "./tables-indexes";
import { gateIntervention } from "../components/privileges";

export { formatLimit };

/** Limites que a aba oferece mudar: os que têm intervenção declarada em cada banco. */
const EDITABLE = new Set([
  "wait_timeout",
  "interactive_timeout",
  "max_execution_time",
  "net_read_timeout",
  "net_write_timeout",
  "lock_wait_timeout",
  "innodb_lock_wait_timeout",
  "max_connections",
  "idle_session_timeout",
  "idle_in_transaction_session_timeout",
  "statement_timeout",
  "lock_timeout",
]);

/** Ordem em que os grupos de limites aparecem na tabela (as conexões ficam no cartão próprio). */
export const LIMIT_GROUPS: ServerLimitGroup[] = ["idle", "execution", "lock", "network"];

function usageBar(usage: ConnectionUsage): HTMLElement {
  const bar = el("div", "server-bar");
  const fill = el("div", usage.near_limit ? "server-bar-fill server-bar-hot" : "server-bar-fill");
  fill.style.width = `${Math.min(100, usage.percent ?? 0)}%`;
  bar.append(fill);
  bar.setAttribute("role", "progressbar");
  bar.setAttribute("aria-valuemin", "0");
  bar.setAttribute("aria-valuemax", "100");
  bar.setAttribute("aria-valuenow", String(usage.percent ?? 0));
  return bar;
}

function peakText(usage: ConnectionUsage): string {
  if (usage.peak === null || usage.peak_source === "none") {
    return t(usage.peak_note === "no_history" ? "server.peakNone" : "server.peakUnknown");
  }
  const peak = formatNumber(usage.peak);
  const since = usage.peak_since ? formatDateTime(usage.peak_since) : "—";
  if (usage.peak_source === "history") {
    return t("server.peakHistory", { peak, at: usage.peak_at ? formatDateTime(usage.peak_at) : "—", since });
  }
  return usage.peak_at
    ? t("server.peakServer", { peak, at: formatDateTime(usage.peak_at), since })
    : t("server.peakServerNoDate", { peak, since });
}

export function connectionsCard(
  info: ServerResult["server"],
  maxLimit: ServerLimit | undefined,
  actions: HTMLElement | null = null,
): HTMLElement {
  const usage = info.connections;
  const lang = getLanguage();
  const facts: HTMLElement[] = [
    el("dt", undefined, t("server.max")),
    el("dd", undefined, techName("max_connections"), " = ", usage.max === null ? "—" : formatNumber(usage.max)),
    el("dt", undefined, t("server.current")),
    el(
      "dd",
      undefined,
      usage.current === null
        ? "—"
        : usage.max
          ? t("server.usage", { current: formatNumber(usage.current), max: formatNumber(usage.max), percent: String(usage.percent ?? 0) })
          : formatNumber(usage.current),
    ),
  ];
  if (usage.reserved !== null) facts.push(el("dt", undefined, t("server.reserved")), el("dd", undefined, formatNumber(usage.reserved)));
  if (usage.per_user_max !== null) {
    facts.push(
      el("dt", undefined, t("server.perUserMax")),
      el("dd", undefined, techName("max_user_connections"), " = ", usage.per_user_max === 0 ? t("server.noLimit") : formatNumber(usage.per_user_max)),
    );
  }
  facts.push(el("dt", undefined, t("server.peakTitle")), el("dd", "server-peak", peakText(usage)));
  const parts: HTMLElement[] = [el("h3", "ti-findings-title", t("server.connectionsTitle"))];
  if (usage.max) parts.push(usageBar(usage));
  parts.push(el("dl", "server-facts", ...facts));
  if (usage.near_limit) {
    const warn = el("p", "rules-warning server-warn", icon(AlertTriangle), t("server.warn", { pct: String(usage.warn_percent) }));
    warn.dataset.note = "near_limit";
    parts.push(warn);
  }
  if (maxLimit) {
    parts.push(el("p", "muted server-when", maxLimit.when[lang]));
    if (maxLimit.pending_restart) parts.push(el("p", "rules-warning", t("server.pendingRestart")));
    else if (maxLimit.needs_restart) parts.push(el("p", "muted", t("server.restart")));
    if (actions) parts.push(actions);
  }
  const card = el("section", "server-card server-connections", ...parts);
  card.dataset.nearLimit = String(usage.near_limit);
  return card;
}

export const TIME_UNITS: Record<"ms" | "s", [string, number][]> = {
  ms: [["ms", 1], ["s", 1000], ["min", 60_000], ["h", 3_600_000]],
  s: [["s", 1], ["min", 60], ["h", 3600], ["d", 86_400]],
};

/** Texto digitado + unidade escolhida → valor inteiro na unidade do servidor, ou null se inválido. */
export function parseLimitInput(text: string, factor: number, min: number, max: number): number | null {
  const typed = Number(text.trim().replace(",", "."));
  if (text.trim() === "" || !Number.isFinite(typed)) return null;
  const value = Math.round(typed * factor * 1e6) / 1e6;
  return Number.isInteger(value) && value >= min && value <= max ? value : null;
}

export function overrideScope(o: ServerOverride): string {
  return t(`server.scope.${o.scope}` as MessageKey, { role: o.role, database: o.database });
}

export interface ServerDeps {
  connectionId: () => number;
  connection: (id: number) => ConnectionRecord | undefined;
  askPassword: (record: ConnectionRecord) => Promise<string | null>;
}

export interface ServerView {
  root: HTMLElement;
  refresh(): Promise<ServerResult | null>;
  reset(): void;
  result(): ServerResult | null;
}

/** Aba Servidor: limites de tempo e de conexões, uso agora e pico. Só leitura. */
export function createServerView(client: BridgeClient, deps: ServerDeps): ServerView {
  let current: ServerResult | null = null;
  const typed = new Map<number, string>();

  const refreshLabel = bindText(el("span"), "server.refresh");
  const refreshButton = el("button", "btn btn-primary", icon(RefreshCw), refreshLabel);
  refreshButton.type = "button";
  refreshButton.dataset.action = "refresh-server";
  refreshButton.addEventListener("click", () => void view.refresh());
  const readAt = el("span", "ti-read-at muted");
  const status = el("div", "conn-status");
  status.hidden = true;
  const body = el("div", "ti-body server-body");
  body.hidden = true;
  const loading = createLoadingArea({ timeoutMs: 120_000, onRetry: () => void view.refresh() });
  loading.content.append(body);
  const root = el(
    "div",
    "server-view",
    el("div", "ti-header", refreshButton, readAt),
    bindText(el("p", "muted lock-intro"), "server.intro"),
    status,
    loading.root,
  );
  bind(root, () => {
    if (current) render();
  });

  let interventionRanges: Map<string, { min: number; max: number }> | null = null;

  async function rangeOf(engine: Engine, name: string): Promise<{ min: number; max: number }> {
    if (!interventionRanges) {
      const res = await client.call("interventions.list", { engine });
      interventionRanges = new Map(
        res.ok
          ? res.result.flatMap((i) => {
              const p = i.params[0];
              return p?.minimum !== undefined && p.maximum !== undefined ? [[i.id, { min: p.minimum, max: p.maximum }] as const] : [];
            })
          : [],
      );
    }
    return interventionRanges.get(`${engine}.server.set_${name}`) ?? { min: 0, max: Number.MAX_SAFE_INTEGER };
  }

  /** Formulário do novo valor; devolve o valor na unidade do servidor, ou null se desistiu. */
  async function askValue(limit: ServerLimit, engine: Engine): Promise<number | null> {
    const { min, max } = await rangeOf(engine, limit.name);
    const units = limit.unit === "count" ? [] : TIME_UNITS[limit.unit];
    const select = el("select", "field-input limit-unit");
    select.name = "limit-unit";
    for (const [label] of units) select.append(Object.assign(el("option", undefined, label), { value: label }));
    const current = formatLimit(limit);
    const first = units.find(([label]) => current.endsWith(` ${label}`)) ?? units[0];
    if (first) select.value = first[0];
    let error = "";
    for (;;) {
      const content = el(
        "div",
        "limit-editor",
        el("p", undefined, t("server.editor.current", { value: current })),
        el("p", "muted", t("server.editor.range", { min: String(min), max: String(max), unit: limit.unit === "count" ? "" : limit.unit })),
        ...(ZERO_IS_NONE.has(limit.name) ? [el("p", "muted", t("server.editor.zeroNone"))] : []),
        ...(units.length ? [el("label", "field", el("span", "field-label", t("server.editor.unit")), select)] : []),
        ...(error ? [el("p", "rules-warning", error)] : []),
      );
      const typed = await openDialog({
        title: t("server.editor.title", { name: limit.name }),
        body: "",
        content,
        input: "text",
        confirm: "server.editor.confirm",
        cancel: "server.editor.cancel",
      });
      if (typed === null || typed === true) return null;
      const factor = units.find(([label]) => label === select.value)?.[1] ?? 1;
      const value = parseLimitInput(typed, factor, min, max);
      if (value !== null) return value;
      error = t("server.editor.invalid", { min: String(min), max: String(max) });
    }
  }

  async function editLimit(limit: ServerLimit): Promise<void> {
    if (!current) return;
    const engine = current.server.engine;
    const value = await askValue(limit, engine);
    if (value === null) return;
    const outcome = await runIntervention(client, deps.connectionId(), `${engine}.server.set_${limit.name}`, { value }, {
      askPassword: deps.askPassword,
      extra: () =>
        el(
          "p",
          "limit-change-note",
          `${t("server.editor.before")}: `,
          el("strong", undefined, formatLimit(limit)),
          ` → ${t("server.editor.after")}: `,
          el("strong", undefined, formatLimitText(limit.name, limit.unit, String(value))),
        ),
    });
    if (outcome === "done") await view.refresh();
  }

  async function resetLimit(limit: ServerLimit): Promise<void> {
    if (!current) return;
    const outcome = await runIntervention(client, deps.connectionId(), `${current.server.engine}.server.reset_${limit.name}`, {}, {
      askPassword: deps.askPassword,
    });
    if (outcome === "done") await view.refresh();
  }

  function limitActions(limit: ServerLimit): HTMLElement {
    const edit = el("button", "btn btn-small", t("server.edit"));
    edit.type = "button";
    edit.dataset.action = "edit-limit";
    edit.title = t("server.editHint");
    gateIntervention(edit, deps.connectionId, `${current?.server.engine ?? "postgresql"}.server.set_${limit.name}`);
    edit.addEventListener("click", () => void editLimit(limit));
    const reset = el("button", "btn btn-small", t("server.resetDefault"));
    reset.type = "button";
    reset.dataset.action = "reset-limit";
    reset.title = t("server.resetHint");
    gateIntervention(reset, deps.connectionId, `${current?.server.engine ?? "postgresql"}.server.reset_${limit.name}`);
    reset.addEventListener("click", () => void resetLimit(limit));
    return el("div", "server-actions", edit, reset);
  }

  function limitColumns(): GridColumn<ServerLimit>[] {
    const lang = getLanguage();
    return [
      { key: "name", label: "server.col.limit", value: (l) => l.name, render: (l) => el("span", "server-name", techName(l.name)) },
      {
        key: "value",
        label: "server.col.value",
        value: (l) => formatLimit(l),
        render: (l) => el("span", "server-value", el("strong", l.unlimited ? "server-unlimited" : undefined, formatLimit(l))),
      },
      {
        key: "when",
        label: "server.col.when",
        value: (l) => l.when[lang],
        render: (l) => {
          const notes: HTMLElement[] = [];
          if (l.session_override) notes.push(el("p", "rules-warning server-session-override", t("server.sessionOverride")));
          if (l.risk) {
            const risk = el("p", "rules-warning server-risk", icon(AlertTriangle), t(`server.risk.${l.risk}` as MessageKey));
            risk.dataset.risk = l.risk;
            notes.push(risk);
          }
          return el("span", "server-when", l.when[lang], ...notes);
        },
      },
      {
        key: "actions",
        label: "server.col.actions",
        value: (l) => (EDITABLE.has(l.name) ? 0 : 1),
        render: (l) => el("span", "server-action-cell", ...(EDITABLE.has(l.name) ? [limitActions(l)] : [])),
      },
    ];
  }

  /** Um bloco por grupo (tempo de sessão parada, execução, bloqueio, rede), cada um na grade única. */
  function limitsTable(limits: ServerLimit[]): HTMLElement {
    const blocks: HTMLElement[] = [];
    for (const group of LIMIT_GROUPS) {
      const inGroup = limits.filter((l) => l.group === group);
      if (!inGroup.length) continue;
      const title = el("h4", "server-group", t(`server.groups.${group}` as MessageKey));
      title.dataset.group = group;
      const grid = createDataGrid<ServerLimit>({
        id: `server-limits-${group}`,
        // Exportar na barra da grade, com módulo e tabela no arquivo
        exportOrigin: () => ({ module: diagnosticsModule("server"), table: t(`server.groups.${group}` as MessageKey) }),
        exportClient: client,
        columns: limitColumns(),
        rowKey: (l) => l.name,
        rowAttrs: (l) => ({ limit: l.name }),
        tableClass: "server-table",
      });
      grid.setRows(inGroup);
      blocks.push(el("div", "server-group-block", title, grid.root));
    }
    return el("div", "server-groups", ...blocks);
  }

  function overridesSection(result: ServerResult): HTMLElement {
    const info = result.server;
    const parts: HTMLElement[] = [el("h3", "ti-findings-title", t("server.overridesTitle"))];
    if (info.overrides.length) {
      parts.push(el("p", "muted", t("server.overridesIntro")));
      const grid = createDataGrid<ServerOverride>({
        id: "server-overrides",
        // Exportar na barra da grade, com módulo e tabela no arquivo
        exportOrigin: () => ({ module: diagnosticsModule("server"), table: t("tableExport.tables.serverOverrides") }),
        exportClient: client,
        columns: [
          { key: "scope", label: "server.col.scope", value: (o) => overrideScope(o), render: (o) => overrideScope(o) },
          { key: "name", label: "server.col.limit", value: (o) => o.name, render: (o) => techName(o.name) },
          { key: "value", label: "server.col.value", value: (o) => o.value, render: (o) => techName(o.value) },
        ],
        rowKey: (o) => `${o.scope}|${o.role}|${o.database}|${o.name}`,
        rowAttrs: (o) => ({ scope: o.scope }),
        tableClass: "server-overrides",
      });
      grid.setRows(info.overrides);
      parts.push(el("div", "ti-table-wrap", grid.root));
    } else if (info.overrides_readable) {
      parts.push(el("p", "diag-empty", t("server.noOverrides")));
    }
    if (!info.overrides_readable) parts.push(el("p", "rules-warning", t("server.overridesUnreadable")));
    return el("section", "server-card server-overrides-section", ...parts);
  }

  function render(): void {
    if (!current) return;
    const info = current.server;
    const maxLimit = info.limits.find((l) => l.name === "max_connections");
    const parts: HTMLElement[] = [];
    if (info.started_at) {
      parts.push(el("p", "muted server-started", t("server.startedAt", { time: formatDateTime(info.started_at) })));
    }
    parts.push(connectionsCard(info, maxLimit, maxLimit ? limitActions(maxLimit) : null));
    parts.push(
      el(
        "section",
        "server-card",
        el("h3", "ti-findings-title", t("server.limitsTitle")),
        el("div", "ti-table-wrap", limitsTable(info.limits)),
      ),
    );
    parts.push(overridesSection(current));
    body.replaceChildren(...parts);
    readAt.textContent = t("tablesIndexes.readAt", { time: formatDateTime(current.read_at) });
    body.hidden = false;
  }

  async function load(): Promise<ServerResult | null> {
    const id = deps.connectionId();
    const saved = typed.get(id);
    let res = await client.call("server.info", saved ? { id, password: saved } : { id });
    if (!res.ok && res.error.code === "password_required") {
      const record = deps.connection(id);
      const password = record ? await deps.askPassword(record) : null;
      if (password === null) return null;
      typed.set(id, password);
      res = await client.call("server.info", { id, password });
    }
    if (!res.ok) {
      renderError(status, res.error);
      return null;
    }
    return res.result;
  }

  const view: ServerView = {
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
  view.refresh = withLoadingArea(loading, view.refresh, () => t("server.loadingStep"));
  return view;
}

