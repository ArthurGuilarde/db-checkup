import { RefreshCw } from "lucide";
import type { BridgeClient } from "../bridge/client";
import type {
  ConnectionRecord,
  ErrorLogEntry,
  ErrorLogResult,
  ObjectUse,
  ObjectsResult,
  UserActivity,
  UserLimit,
  UserLimitsInfo,
  UserState,
  UsersResult,
} from "../bridge/commands";
import { columnTools } from "../components/column-tools";
import { el } from "../components/dom";
import { icon } from "../components/icons";
import { openDialog } from "../components/dialog";
import { runIntervention } from "../components/intervention";
import { formatLimitText, ZERO_IS_NONE } from "../components/limit-format";
import type { InspectionItem } from "../components/inspection";
import { rowSelection } from "../components/row-select";
import { bind, bindText, t, type MessageKey } from "../i18n";
import { renderError } from "./connections";
import { parseLimitInput, TIME_UNITS } from "./server";
import { formatDateTime, formatNumber } from "./tables-indexes";

export type UserFilter = "all" | UserState;
export const USER_FILTERS: UserFilter[] = [
  "all",
  "active",
  "idle",
  "inactive",
  "unknown",
];

/** Filtra por estado e por parte do nome (sem diferenciar maiúsculas). */
export function filterUsers(
  users: UserActivity[],
  filter: UserFilter,
  search: string,
): UserActivity[] {
  const needle = search.trim().toLowerCase();
  return users.filter(
    (u) =>
      (filter === "all" || u.state === filter) &&
      (needle === "" || u.user.toLowerCase().includes(needle)),
  );
}

export function abortReasonText(
  entry: Pick<ErrorLogEntry, "kind" | "reason" | "reason_text">,
): string {
  if (entry.kind === "auth_failed") return t("users.reason.auth_failed");
  if (entry.reason === "other" || entry.reason === "") {
    return entry.reason_text
      ? `${t("users.reason.other")} ${entry.reason_text}`
      : t("users.reason.other");
  }
  return t(`users.reason.${entry.reason}` as MessageKey);
}

export interface UsersDeps {
  connectionId: () => number;
  connection: (id: number) => ConnectionRecord | undefined;
  askPassword: (record: ConnectionRecord) => Promise<string | null>;
  /** Mostra o item selecionado na Inspeção; null limpa. */
  inspect?: (build: (() => InspectionItem) | null) => void;
}

export interface UsersView {
  root: HTMLElement;
  refresh(): Promise<UsersResult | null>;
  reset(): void;
  result(): UsersResult | null;
}

/** Aba Usuários: contas, estado de atividade, interações e conexões derrubadas. Só leitura. */
export function createUsersView(
  client: BridgeClient,
  deps: UsersDeps,
): UsersView {
  let current: UsersResult | null = null;
  let errorLog: ErrorLogResult | null = null;
  let objects: ObjectsResult | null = null;
  let filter: UserFilter = "all";
  let search = "";
  const typed = new Map<number, string>();
  const gridColumns = columnTools("users");

  const refreshLabel = bindText(el("span"), "users.refresh");
  const refreshButton = el(
    "button",
    "btn btn-primary",
    icon(RefreshCw),
    refreshLabel,
  );
  refreshButton.type = "button";
  refreshButton.dataset.action = "refresh-users";
  refreshButton.addEventListener("click", () => void view.refresh());
  const readAt = el("span", "ti-read-at muted");

  const filterSelect = el("select", "field-input users-filter");
  filterSelect.name = "users-filter";
  bind(filterSelect, (node) => {
    node.setAttribute("aria-label", t("users.filterLabel"));
    for (const option of [...node.options])
      option.textContent = t(`users.filter.${option.value}` as MessageKey);
  });
  for (const value of USER_FILTERS)
    filterSelect.append(
      Object.assign(el("option", undefined, value), { value }),
    );
  filterSelect.addEventListener("change", () => {
    filter = filterSelect.value as UserFilter;
    render();
  });
  const searchInput = el("input", "field-input users-search");
  searchInput.type = "search";
  searchInput.name = "users-search";
  bind(searchInput, (node) => {
    node.placeholder = t("users.searchPlaceholder");
    node.setAttribute("aria-label", t("users.searchLabel"));
  });
  searchInput.addEventListener("input", () => {
    search = searchInput.value;
    render();
  });

  const status = el("div", "conn-status");
  status.hidden = true;
  const body = el("div", "ti-body users-body");
  body.hidden = true;
  const root = el(
    "div",
    "users-view",
    el(
      "div",
      "ti-header",
      refreshButton,
      readAt,
      el("span", "spacer"),
      filterSelect,
      searchInput,
    ),
    bindText(el("p", "muted lock-intro"), "users.intro"),
    status,
    body,
  );
  bind(root, () => {
    if (current) render();
  });

  const abortedBy = (user: string): number =>
    errorLog?.by_user.find((u) => u.user === user)?.aborted ?? 0;

  function lastText(u: UserActivity): string {
    if (u.last_active_at && u.last_active_source) {
      return `${formatDateTime(u.last_active_at)} (${t(`users.last.${u.last_active_source}` as MessageKey)})`;
    }
    if (u.last_active_source === "connected") return t("users.last.connected");
    if (u.last_active_source === "counters") return t("users.last.counters");
    if (u.never_seen) {
      const since =
        current?.users.counted_since ?? current?.users.observed_since;
      return since
        ? t("users.neverSince", { time: formatDateTime(since) })
        : t("users.neverSeen");
    }
    return t("users.last.none");
  }

  function userItem(u: UserActivity): InspectionItem {
    const info = current?.users;
    const fields = [
      {
        label: t("users.col.state"),
        value: t(`users.state.${u.state}` as MessageKey),
      },
      { label: t("users.col.last"), value: lastText(u) },
      {
        label: t("users.col.interactions"),
        value:
          u.interactions === null
            ? "—"
            : t(
                info?.engine === "mysql"
                  ? "users.interactionsUnit"
                  : "users.interactionsCalls",
                { n: formatNumber(u.interactions) },
              ),
      },
    ];
    if (u.connections !== null)
      fields.push({
        label: t("users.col.connections"),
        value: formatNumber(u.connections),
      });
    if (u.hosts.length)
      fields.push({ label: t("users.col.from"), value: u.hosts.join(", ") });
    if (u.account_hosts.length)
      fields.push({ label: "Host", value: u.account_hosts.join(", ") });
    if (u.databases !== null)
      fields.push({
        label: t("users.col.databases"),
        value: formatNumber(u.databases),
      });
    const aborted = errorLog?.by_user.find((x) => x.user === u.user);
    if (aborted) {
      const reasons = Object.entries(aborted.reasons).map(
        ([key, n]) => `${t(`users.reason.${key}` as MessageKey)} (${n})`,
      );
      fields.push({
        label: t("users.col.aborted"),
        value: `${aborted.aborted}: ${reasons.join(" ")}`,
      });
    }
    for (const kind of ["database", "schema", "table"] as const) {
      const own = objects?.users.find((x) => x.user === u.user)?.objects.filter((o) => o.kind === kind) ?? [];
      if (own.length) fields.push({ label: t(`users.objects.kind.${kind}` as MessageKey), value: objectsText(own) });
    }
    return { kind: "user", title: u.user, fields, findings: [], actions: limitsBlock(u) };
  }

  // --- Limites do usuário ---------------------------------------------------------------

  const limitInfo = new Map<string, UserLimitsInfo>();
  let ranges: Map<string, { min: number; max: number }> | null = null;

  async function rangeOf(engine: string, name: string): Promise<{ min: number; max: number }> {
    if (!ranges) {
      const res = await client.call("interventions.list", {});
      ranges = new Map(
        res.ok
          ? res.result.flatMap((i) => {
              const p = i.params.find((x) => x.name === "value");
              return p?.minimum !== undefined && p.maximum !== undefined ? [[i.id, { min: p.minimum, max: p.maximum }] as const] : [];
            })
          : [],
      );
    }
    return ranges.get(`${engine}.user.set_${name}`) ?? { min: 0, max: Number.MAX_SAFE_INTEGER };
  }

  const limitText = (limit: UserLimit, value: string | null, none: MessageKey): string =>
    value === null ? t(none) : formatLimitText(limit.name, limit.unit, value);

  /** Pergunta o novo valor, na unidade que o usuário escolher; devolve na unidade do servidor. */
  async function askUserValue(limit: UserLimit, engine: string): Promise<number | null> {
    const { min, max } = await rangeOf(engine, limit.name);
    const units = limit.unit === "ms" || limit.unit === "s" ? TIME_UNITS[limit.unit] : [];
    const select = el("select", "field-input limit-unit");
    select.name = "limit-unit";
    for (const [label] of units) select.append(Object.assign(el("option", undefined, label), { value: label }));
    const current = limitText(limit, limit.user_value, "users.limits.inherit");
    const first = units.find(([label]) => current.endsWith(` ${label}`)) ?? units[0];
    if (first) select.value = first[0];
    let error = "";
    for (;;) {
      const content = el(
        "div",
        "limit-editor",
        el("p", undefined, t("server.editor.current", { value: current })),
        el("p", "muted", t("server.editor.range", { min: String(min), max: String(max), unit: units.length ? limit.unit : "" })),
        ...(ZERO_IS_NONE.has(limit.name) ? [el("p", "muted", t("server.editor.zeroNone"))] : []),
        ...(units.length ? [el("label", "field", el("span", "field-label", t("server.editor.unit")), select)] : []),
        ...(error ? [el("p", "rules-warning", error)] : []),
      );
      const typedText = await openDialog({
        title: t("server.editor.title", { name: limit.name }),
        body: "",
        content,
        input: "text",
        confirm: "server.editor.confirm",
        cancel: "server.editor.cancel",
      });
      if (typedText === null || typedText === true) return null;
      const factor = units.find(([label]) => label === select.value)?.[1] ?? 1;
      const value = parseLimitInput(typedText, factor, min, max);
      if (value !== null) return value;
      error = t("server.editor.invalid", { min: String(min), max: String(max) });
    }
  }

  function accountParams(info: UserLimitsInfo): Record<string, string> {
    return info.engine === "mysql" ? { user: info.user, host: info.host } : { role: info.user };
  }

  async function changeLimit(info: UserLimitsInfo, limit: UserLimit, reset: boolean): Promise<void> {
    const kind = reset ? "reset" : "set";
    let params: Record<string, string | number> = accountParams(info);
    if (!reset) {
      const value = await askUserValue(limit, info.engine);
      if (value === null) return;
      params = { ...params, value };
    }
    const outcome = await runIntervention(client, deps.connectionId(), `${info.engine}.user.${kind}_${limit.name}`, params, {
      askPassword: deps.askPassword,
      extra: () =>
        el(
          "p",
          "limit-change-note",
          `${t("users.limits.userValue")}: `,
          el("strong", undefined, limitText(limit, limit.user_value, "users.limits.inherit")),
          ` → `,
          el("strong", undefined, reset ? t("users.limits.inherit") : formatLimitText(limit.name, limit.unit, String(params.value))),
        ),
    });
    if (outcome === "done") await view.refresh();
  }

  function limitRows(info: UserLimitsInfo): HTMLElement[] {
    return info.limits.map((limit) => {
      const edit = el("button", "btn btn-small", t("users.limits.edit"));
      edit.type = "button";
      edit.dataset.action = "edit-user-limit";
      edit.addEventListener("click", () => void changeLimit(info, limit, false));
      const reset = el("button", "btn btn-small", t("users.limits.reset"));
      reset.type = "button";
      reset.dataset.action = "reset-user-limit";
      reset.disabled = limit.user_value === null;
      reset.addEventListener("click", () => void changeLimit(info, limit, true));
      const row = el(
        "div",
        "user-limit",
        el("strong", undefined, t(`users.limits.name.${limit.name}` as MessageKey)),
        el(
          "span",
          "muted",
          `${t("users.limits.userValue")}: `,
          el("strong", undefined, limitText(limit, limit.user_value, "users.limits.inherit")),
          limit.server_value !== null ? ` · ${t("users.limits.serverValue")}: ${formatLimitText(limit.name, limit.unit, limit.server_value)}` : "",
        ),
        el("span", "server-actions", edit, reset),
      );
      row.dataset.limit = limit.name;
      return row;
    });
  }

  /** Bloco da Inspeção: os limites da conta, lidos na hora, com Editar e Voltar ao do servidor. */
  function limitsBlock(u: UserActivity): HTMLElement | null {
    if (!current || u.registered === false) return null;
    const hosts = current.users.engine === "mysql" ? u.account_hosts : [""];
    if (!hosts.length) return null;
    const box = el("div", "user-limits");
    box.dataset.user = u.user;
    box.append(el("h4", undefined, t("users.limits.title")), el("p", "muted", t("users.limits.intro")));
    for (const host of hosts) {
      const section = el("div", "user-limits-account");
      if (host) section.append(el("p", "field-label", t("users.limits.account", { account: `${u.user}@${host}` })));
      const key = `${u.user}\u0000${host}`;
      const paint = (info: UserLimitsInfo): void => {
        section.querySelector(".user-limits-body")?.remove();
        const body = el("div", "user-limits-body");
        if (!info.readable) body.append(el("p", "rules-warning", t("users.limits.unreadable")));
        else if (!info.found) body.append(el("p", "rules-warning", t("users.limits.notFound")));
        else body.append(...limitRows(info));
        section.append(body);
      };
      const known = limitInfo.get(key);
      if (known) paint(known);
      else {
        section.append(el("p", "muted user-limits-body", t("users.limits.loading")));
        void client.call("users.limits", { id: deps.connectionId(), user: u.user, host }).then((res) => {
          if (!res.ok) {
            section.querySelector(".user-limits-body")?.replaceWith(el("p", "rules-warning user-limits-body", t("users.limits.failed")));
            return;
          }
          limitInfo.set(key, res.result);
          paint(res.result);
        });
      }
      box.append(section);
    }
    return box;
  }

  function objectsText(list: ObjectUse[]): string {
    return list
      .slice(0, 8)
      .map((o) => `${o.schema ? `${o.schema}.` : ""}${o.name} (${formatNumber(o.count)}, ${t(`users.objects.${o.source}` as MessageKey)})`)
      .join("; ");
  }

  function periodText(list: ObjectUse[]): string {
    const since = list.find((o) => o.since)?.since;
    const until = list.find((o) => o.until)?.until;
    if (!since) return "";
    return until
      ? t("users.objects.period", { since: formatDateTime(since), until: formatDateTime(until) })
      : t("users.objects.periodSince", { since: formatDateTime(since) });
  }

  async function enableHistory(): Promise<void> {
    const outcome = await runIntervention(client, deps.connectionId(), "mysql.perf.enable_history_long", {}, { askPassword: deps.askPassword });
    if (outcome === "done") await view.refresh();
  }

  function objectsSection(): HTMLElement | null {
    if (!objects) return null;
    const parts: HTMLElement[] = [el("h3", "ti-findings-title", t("users.objects.title")), el("p", "muted", t("users.objects.intro"))];
    if (objects.reason) {
      const note = el("p", "rules-warning users-objects-reason", t(`users.objects.reason.${objects.reason}` as MessageKey));
      note.dataset.reason = objects.reason;
      parts.push(note);
    }
    if (objects.howto) parts.push(el("p", "muted", t("users.objects.howto", { howto: objects.howto })));
    if (objects.reason === "consumer_off") {
      const enable = el("button", "btn", t("users.objects.enable"));
      enable.type = "button";
      enable.dataset.action = "enable-history-long";
      enable.title = t("users.objects.enableHint");
      enable.addEventListener("click", () => void enableHistory());
      parts.push(enable);
    }
    if (objects.sampled) parts.push(el("p", "muted", t("users.objects.sampled")));
    if (objects.shared.length) {
      parts.push(el("h4", undefined, t("users.objects.sharedTitle")), el("p", "muted", t("users.objects.sharedIntro")));
      const period = periodText(objects.shared);
      if (period) parts.push(el("p", "muted", period));
      const rows = objects.shared.slice(0, 30).map((o) => {
        const tr = el(
          "tr",
          undefined,
          el("td", undefined, t(`users.objects.kind.${o.kind}` as MessageKey)),
          el("td", undefined, `${o.schema ? `${o.schema}.` : ""}${o.name}`),
          el("td", "num", formatNumber(o.count)),
          el("td", undefined, t(`users.objects.${o.source}` as MessageKey)),
        );
        tr.dataset.source = o.source;
        return tr;
      });
      parts.push(el("div", "ti-table-wrap", el("table", "ti-table users-shared", el("tbody", undefined, ...rows))));
    }
    if (objects.users.length) {
      const period = periodText(objects.users.flatMap((u) => u.objects));
      if (period) parts.push(el("p", "muted", period));
    }
    return el("section", "server-card users-objects-section", ...parts);
  }

  const selection = rowSelection(
    (tr) => tr.dataset.user,
    (key) => {
      const user =
        key === null
          ? undefined
          : current?.users.users.find((u) => u.user === key);
      if (user) deps.inspect?.(() => userItem(user));
      else deps.inspect?.(null);
    },
  );

  function usersTable(users: UserActivity[]): HTMLElement {
    const mysql = current?.users.engine === "mysql";
    const heads = [
      t("users.col.user"),
      t("users.col.state"),
      t("users.col.last"),
      t("users.col.interactions"),
      ...(mysql
        ? [t("users.col.connections"), t("users.col.from")]
        : [t("users.col.databases")]),
      t("users.col.aborted"),
    ];
    const rows = users.map((u) => {
      const cells = [
        el(
          "td",
          "users-name",
          u.user,
          ...(u.registered === false
            ? [el("span", "muted", ` (${t("users.notRegistered")})`)]
            : []),
        ),
        el(
          "td",
          undefined,
          el(
            "span",
            `users-state users-state-${u.state}`,
            t(`users.state.${u.state}` as MessageKey),
          ),
        ),
        el("td", undefined, lastText(u)),
        el(
          "td",
          "num",
          u.interactions === null ? "—" : formatNumber(u.interactions),
        ),
        ...(mysql
          ? [
              el(
                "td",
                "num",
                u.connections === null ? "—" : formatNumber(u.connections),
              ),
              el("td", undefined, u.hosts.join(", ") || "—"),
            ]
          : [
              el(
                "td",
                "num",
                u.databases === null ? "—" : formatNumber(u.databases),
              ),
            ]),
        el("td", "num", String(abortedBy(u.user) || "")),
      ];
      const tr = el("tr", undefined, ...cells);
      tr.dataset.user = u.user;
      tr.dataset.state = u.state;
      return tr;
    });
    const table = el(
      "table",
      "ti-table users-table",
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

  function abortedSection(): HTMLElement | null {
    if (!errorLog) return null;
    const parts: HTMLElement[] = [
      el("h3", "ti-findings-title", t("users.abortedTitle")),
    ];
    if (!errorLog.available) {
      const key = `users.abortedUnavailable.${errorLog.reason}` as MessageKey;
      const known =
        errorLog.reason === "permission_denied" ||
        errorLog.reason === "not_available";
      parts.push(
        el(
          "p",
          "rules-warning users-aborted-unavailable",
          known
            ? t(key)
            : t("users.abortedUnavailableOther", {
                reason: errorLog.reason ?? "",
              }),
        ),
      );
    } else if (!errorLog.entries.length) {
      parts.push(el("p", "diag-empty", t("users.abortedNone")));
    } else {
      parts.push(el("p", "muted", t("users.abortedIntro")));
      const head = el(
        "tr",
        undefined,
        ...(
          ["at", "session", "user", "from", "database", "reason"] as const
        ).map((k) =>
          el("th", undefined, t(`users.abortCol.${k}` as MessageKey)),
        ),
      );
      const rows = errorLog.entries
        .filter(
          (e) => e.kind === "aborted_connection" || e.kind === "auth_failed",
        )
        .map((e) => {
          const tr = el(
            "tr",
            undefined,
            el("td", undefined, e.at ? formatDateTime(e.at) : "—"),
            el("td", "num", e.thread_id === null ? "—" : String(e.thread_id)),
            el("td", undefined, e.user || "—"),
            el("td", undefined, e.host || "—"),
            el("td", undefined, e.database || "—"),
            el("td", undefined, abortReasonText(e)),
          );
          tr.dataset.kind = e.kind;
          tr.dataset.reason = e.reason;
          return tr;
        });
      parts.push(
        el(
          "div",
          "ti-table-wrap",
          el(
            "table",
            "ti-table users-aborted",
            el("thead", undefined, head),
            el("tbody", undefined, ...rows),
          ),
        ),
      );
      if (errorLog.truncated)
        parts.push(el("p", "muted", t("users.abortedTruncated")));
    }
    return el("section", "server-card users-aborted-section", ...parts);
  }

  function render(): void {
    if (!current) return;
    const info = current.users;
    const parts: HTMLElement[] = [];
    for (const code of info.warnings) {
      const warning = el(
        "p",
        "rules-warning users-warning",
        t(`users.warning.${code}` as MessageKey),
      );
      warning.dataset.warning = code;
      parts.push(warning);
    }
    if (info.howto)
      parts.push(
        el("p", "muted users-howto", t("users.howto", { howto: info.howto })),
      );
    const facts = [
      t("users.limit", { days: String(info.limit_days) }),
      info.counted_since
        ? t("users.countedSince", { time: formatDateTime(info.counted_since) })
        : "",
      info.snapshots && info.observed_since
        ? t("users.observed", {
            n: String(info.snapshots),
            time: formatDateTime(info.observed_since),
          })
        : "",
    ].filter(Boolean);
    parts.push(
      el(
        "p",
        "users-summary",
        t("users.summary", {
          active: String(info.counts.active),
          idle: String(info.counts.idle),
          inactive: String(info.counts.inactive),
          unknown: String(info.counts.unknown),
        }),
      ),
      el("p", "muted", facts.join(" ")),
    );
    const shown = filterUsers(info.users, filter, search);
    parts.push(
      shown.length
        ? usersTable(shown)
        : el("p", "diag-empty", t("users.empty")),
    );
    const aborted = abortedSection();
    if (aborted) parts.push(aborted);
    const objectsCard = objectsSection();
    if (objectsCard) parts.push(objectsCard);
    body.replaceChildren(...parts);
    readAt.textContent = t("tablesIndexes.readAt", {
      time: formatDateTime(current.read_at),
    });
    body.hidden = false;
  }

  async function call<K extends "users.list" | "users.error_log" | "users.objects">(
    command: K,
    extra: Record<string, unknown>,
  ) {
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

  const view: UsersView = {
    root,
    result: () => current,
    reset() {
      current = null;
      errorLog = null;
      objects = null;
      limitInfo.clear();
      body.hidden = true;
      status.hidden = true;
      readAt.textContent = "";
      deps.inspect?.(null);
    },
    async refresh() {
      limitInfo.clear();
      refreshButton.disabled = true;
      bindText(refreshLabel, "users.refreshing");
      status.hidden = true;
      const res = await call("users.list", {});
      let result: UsersResult | null = null;
      if (res && !res.ok) renderError(status, res.error);
      else if (res) result = res.result as UsersResult;
      if (result) {
        const log = await call("users.error_log", {});
        errorLog = log?.ok ? (log.result as ErrorLogResult) : null;
        const found = await call("users.objects", {});
        objects = found?.ok ? (found.result as ObjectsResult) : null;
        current = result;
        render();
      }
      refreshButton.disabled = false;
      bindText(refreshLabel, "users.refresh");
      return result;
    },
  };
  return view;
}
