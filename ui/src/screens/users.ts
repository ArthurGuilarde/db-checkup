import { History } from "lucide";
import type { BridgeClient, BridgeError } from "../bridge/client";
import type {
  ConnectionRecord,
  ErrorLogEntry,
  ErrorLogResult,
  ObjectUse,
  ObjectsResult,
  UserActivity,
  UserLimit,
  UserLimitsInfo,
  UsersResult,
} from "../bridge/commands";
import { createDataGrid } from "../components/data-grid";
import { diagnosticsModule } from "../components/table-export";
import { el } from "../components/dom";
import { createInlineLoading } from "../components/loading";
import { icon } from "../components/icons";
import { openDialog } from "../components/dialog";
import { runIntervention } from "../components/intervention";
import { formatLimitText, ZERO_IS_NONE } from "../components/limit-format";
import type { InspectionItem } from "../components/inspection";
import { t, type MessageKey } from "../i18n";
import { parseLimitInput, TIME_UNITS } from "./server";
import { formatDateTime, formatNumber } from "./tables-indexes";
import { gateIntervention } from "../components/privileges";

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

export interface UsageDeps {
  connectionId: () => number;
  connection: (id: number) => ConnectionRecord | undefined;
  askPassword: (record: ConnectionRecord) => Promise<string | null>;
  /** Senhas digitadas, divididas com a tela que usa esta leitura: não pergunta duas vezes. */
  passwords: Map<number, string>;
  /** Depois de uma mudança (limite, histórico longo), quem relê a tela. */
  onChange: () => Promise<unknown>;
}

/** Uso das contas para a aba Usuários e Acessos: os mesmos dados e textos em toda a tela. */
export interface UsageReader {
  /** Lê de novo; em erro, guarda o motivo em `error()` e fica sem dados. */
  refresh(): Promise<void>;
  reset(): void;
  error(): BridgeError | null;
  users(): UserActivity[];
  lastText(u: UserActivity): string;
  aborted(user: string): number;
  /** Campos da Inspeção sobre o uso, sem o nome nem o estado. */
  fields(u: UserActivity): InspectionItem["fields"];
  /** Limites da conta; `host` é o da conta no MySQL. */
  limits(u: UserActivity, host: string): HTMLElement | null;
  abortedSection(): HTMLElement | null;
  objectsSection(): HTMLElement | null;
  /** De onde vêm os números: avisos, como ligar e desde quando. */
  about(): { warnings: HTMLElement[]; facts: string };
}

/** Leitura do uso das contas: atividade, interações e conexões derrubadas. Quem desenha é `access.ts`. */
export function createUsageReader(client: BridgeClient, deps: UsageDeps): UsageReader {
  let current: UsersResult | null = null;
  let errorLog: ErrorLogResult | null = null;
  let objects: ObjectsResult | null = null;
  let failure: BridgeError | null = null;
  const typed = deps.passwords;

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

  function usageFields(u: UserActivity): InspectionItem["fields"] {
    const info = current?.users;
    const fields = [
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
    if (typeof u.connections === "number")
      fields.push({
        label: t("users.col.connections"),
        value: formatNumber(u.connections),
      });
    if (u.hosts?.length)
      fields.push({ label: t("users.col.from"), value: u.hosts.join(", ") });
    if (u.account_hosts?.length)
      fields.push({ label: "Host", value: u.account_hosts.join(", ") });
    if (typeof u.databases === "number")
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
    return fields;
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
    if (outcome === "done") await deps.onChange();
  }

  function limitRows(info: UserLimitsInfo): HTMLElement[] {
    return info.limits.map((limit) => {
      const edit = el("button", "btn btn-small", t("users.limits.edit"));
      edit.type = "button";
      edit.dataset.action = "edit-user-limit";
      gateIntervention(edit, deps.connectionId, `${info.engine}.user.set_${limit.name}`);
      edit.addEventListener("click", () => void changeLimit(info, limit, false));
      const reset = el("button", "btn btn-small", t("users.limits.reset"));
      reset.type = "button";
      reset.dataset.action = "reset-user-limit";
      gateIntervention(reset, deps.connectionId, `${info.engine}.user.reset_${limit.name}`);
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
  function limitsBlock(u: UserActivity, host: string): HTMLElement | null {
    if (!current || u.registered === false) return null;
    const box = el("div", "user-limits");
    box.dataset.user = u.user;
    box.append(el("h4", undefined, t("users.limits.title")), el("p", "muted", t("users.limits.intro")));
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
      const wait = createInlineLoading("users.limits.loading");
      wait.classList.add("user-limits-body");
      section.append(wait);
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
    if (outcome === "done") await deps.onChange();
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
      gateIntervention(enable, deps.connectionId, "mysql.perf.enable_history_long");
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
      type Entry = (typeof errorLog.entries)[number];
      const cell = (v: string | null | undefined): string => v || "—";
      const grid = createDataGrid<Entry & { index: number }>({
        id: "users-aborted",
        // Exportar na barra da grade, com módulo e tabela no arquivo
        exportOrigin: () => ({ module: diagnosticsModule("users"), table: t("tableExport.tables.usersAborted") }),
        exportClient: client,
        columns: [
          { key: "at", label: "users.abortCol.at", value: (e) => e.at ?? null, render: (e) => (e.at ? formatDateTime(e.at) : "—") },
          { key: "session", label: "users.abortCol.session", numeric: true, value: (e) => e.thread_id, render: (e) => (e.thread_id === null ? "—" : String(e.thread_id)) },
          { key: "user", label: "users.abortCol.user", value: (e) => e.user, render: (e) => cell(e.user) },
          { key: "from", label: "users.abortCol.from", value: (e) => e.host, render: (e) => cell(e.host) },
          { key: "database", label: "users.abortCol.database", value: (e) => e.database, render: (e) => cell(e.database) },
          { key: "reason", label: "users.abortCol.reason", value: (e) => abortReasonText(e), render: (e) => abortReasonText(e) },
        ],
        rowKey: (e) => String(e.index),
        rowAttrs: (e) => ({ kind: e.kind, reason: e.reason }),
        tableClass: "users-aborted",
      });
      grid.setRows(
        errorLog.entries
          .map((e, index) => ({ ...e, index }))
          .filter((e) => e.kind === "aborted_connection" || e.kind === "auth_failed"),
      );
      parts.push(el("div", "ti-table-wrap", grid.root));
      if (errorLog.truncated)
        parts.push(el("p", "muted", t("users.abortedTruncated")));
    }
    return el("section", "server-card users-aborted-section", ...parts);
  }

  /** Avisos e explicação de onde vêm os números de uso. */
  function about(): { warnings: HTMLElement[]; facts: string } {
    const info = current?.users;
    if (!info) return { warnings: [], facts: "" };
    const parts: HTMLElement[] = [];
    for (const code of info.warnings ?? []) {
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
    return { warnings: parts, facts: facts.join(" ") };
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

  return {
    users: () => current?.users.users ?? [],
    lastText,
    aborted: abortedBy,
    fields: usageFields,
    limits: limitsBlock,
    abortedSection,
    objectsSection,
    about,
    error: () => failure,
    reset() {
      current = null;
      errorLog = null;
      objects = null;
      failure = null;
      limitInfo.clear();
    },
    async refresh() {
      limitInfo.clear();
      failure = null;
      const res = await call("users.list", {});
      if (!res?.ok) {
        // sem a leitura nova, a antiga não pode ficar na tela como se fosse de agora
        current = null;
        errorLog = null;
        objects = null;
        failure = res ? res.error : null;
        return;
      }
      const log = await call("users.error_log", {});
      errorLog = log?.ok ? (log.result as ErrorLogResult) : null;
      const found = await call("users.objects", {});
      objects = found?.ok ? (found.result as ObjectsResult) : null;
      current = res.result as UsersResult;
    },
  };
}

/** Botão "Ver histórico de sessões" da Inspeção de um usuário; some sem o destino. */
export function historyButton(user: string, open: ((user: string) => void) | undefined): HTMLElement | null {
  if (!open || !user) return null;
  const button = el("button", "btn btn-small", icon(History), el("span", undefined, t("users.openHistory")));
  button.type = "button";
  button.dataset.action = "open-user-history";
  button.dataset.user = user;
  button.addEventListener("click", () => open(user));
  return button;
}
