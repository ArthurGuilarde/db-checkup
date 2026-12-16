import { ArrowDown, ArrowUp, History, Pause, Play, RefreshCw, Search, Settings2, X } from "lucide";
import type { BridgeClient } from "../bridge/client";
import {
  HISTORY_HOURS,
  type ClientHistory,
  type ClientSession,
  type ClientState,
  type ClientsResult,
  type ConnectionRecord,
  type Finding,
  type HistoryBucket,
  type HistoryHours,
  type SamplerStatus,
} from "../bridge/commands";
import { el } from "../components/dom";
import { createFinding } from "../components/finding";
import { icon } from "../components/icons";
import { sessionActions } from "../components/session-actions";
import { techName } from "../components/tech";
import { showToast } from "../components/toast";
import { bind, bindAttr, bindText, getLanguage, t, type MessageKey } from "../i18n";
import { renderError } from "./connections";
import { ruleErrorItem } from "./rule-errors";
import { formatDateTime, formatNumber, quality, worst } from "./tables-indexes";

/** Intervalos da atualização automática, em segundos. O primeiro é o padrão. */
export const CLIENT_INTERVALS = [5, 10, 30] as const;
export const STATES: ClientState[] = ["active", "idle_in_transaction", "idle", "other"];
/** Opções da configuração do histórico. Padrão decidido: 30 s e 7 dias. */
export const SAMPLING_INTERVALS = [10, 30, 60, 300] as const;
export const SAMPLING_RETENTIONS = [1, 7, 30, 90] as const;
/** Filtro de duração mínima, em segundos (0 = qualquer). */
export const DURATIONS = [0, 10, 60, 300] as const;

type Direction = "asc" | "desc";

export interface ClientFilters {
  state: ClientState | "all";
  user: string;
  minSeconds: number;
  search: string;
}

/** Duração que a tela mostra: a da consulta se ativa, senão o tempo no estado. */
export function duration(session: ClientSession): number | null {
  return session.state === "active" ? (session.query_seconds ?? session.state_seconds) : session.state_seconds;
}

export function filterSessions(sessions: ClientSession[], filters: ClientFilters): ClientSession[] {
  const search = filters.search.trim().toLowerCase();
  return sessions.filter((s) => {
    if (filters.state !== "all" && s.state !== filters.state) return false;
    if (filters.user && s.user !== filters.user) return false;
    if (filters.minSeconds > 0 && (duration(s) ?? 0) < filters.minSeconds) return false;
    if (!search) return true;
    return [String(s.pid), s.user, s.application, s.client, s.database, s.query, s.state_raw].some((text) =>
      text.toLowerCase().includes(search),
    );
  });
}

/** Achados ligados a cada sessão pela coluna `pid` das regras da área clients. */
export function findingsByPid(findings: Finding[]): Map<string, Finding[]> {
  const map = new Map<string, Finding[]>();
  for (const f of findings) {
    const pid = f.values.pid;
    if (pid === undefined) continue;
    map.set(pid, [...(map.get(pid) ?? []), f]);
  }
  return map;
}

interface Column {
  key: string;
  label: MessageKey;
  numeric?: boolean;
  value: (row: ClientSession) => number | string;
  render: (row: ClientSession) => Node | string;
}

function secondsText(value: number | null): string {
  return value === null ? "—" : t("clients.seconds", { seconds: formatNumber(value) });
}

function stateCell(session: ClientSession): HTMLElement {
  const cell = el("span", `client-state client-state-${session.state}`);
  cell.append(el("span", "client-state-label", t(`clients.state.${session.state}` as MessageKey)));
  if (session.state_raw) cell.append(el("span", "client-state-raw", techName(session.state_raw)));
  return cell;
}

export interface ClientsDeps {
  connectionId: () => number;
  connection: (id: number) => ConnectionRecord | undefined;
  askPassword: (record: ConnectionRecord) => Promise<string | null>;
  now?: () => Date;
}

export interface ClientsView {
  root: HTMLElement;
  refresh(): Promise<ClientsResult | null>;
  /** Começa a atualização automática (a aba abriu), se não estiver pausada. */
  start(): void;
  /** Para a atualização automática sem pausar (ao sair da aba ou da tela). */
  stop(): void;
  /** Pausa ou retoma pelo botão. */
  setPaused(paused: boolean): void;
  running(): boolean;
  reset(): void;
  result(): ClientsResult | null;
}

/** Tela de clientes conectados: sessões de agora, com atualização periódica e pausa. */
export function createClientsView(client: BridgeClient, deps: ClientsDeps): ClientsView {
  const now = deps.now ?? (() => new Date());
  let current: ClientsResult | null = null;
  let timer: ReturnType<typeof setInterval> | null = null;
  let paused = false;
  let busy = false;
  let readTime: Date | null = null;
  const filters: ClientFilters = { state: "all", user: "", minSeconds: 0, search: "" };
  let sort: { key: string; dir: Direction } = { key: "duration", dir: "desc" };
  // senha digitada nesta tela, só em memória, para a atualização automática não pedir de novo
  const typed = new Map<number, string>();
  const actionDeps = { ...deps, onDone: () => void view.refresh() };

  const refreshLabel = bindText(el("span"), "clients.refresh");
  const refreshButton = el("button", "btn btn-primary", icon(RefreshCw), refreshLabel);
  refreshButton.type = "button";
  refreshButton.dataset.action = "refresh-clients";
  refreshButton.addEventListener("click", () => void view.refresh());

  const pauseButton = el("button", "btn");
  pauseButton.type = "button";
  pauseButton.dataset.action = "pause-clients";
  bind(pauseButton, (node) => {
    node.replaceChildren(icon(paused ? Play : Pause), el("span", undefined, t(paused ? "clients.resume" : "clients.pause")));
    node.setAttribute("aria-pressed", String(paused));
  });
  pauseButton.addEventListener("click", () => view.setPaused(!paused));

  const intervalSelect = el("select", "field-input lock-interval");
  intervalSelect.name = "clients-interval";
  bindAttr(intervalSelect, "aria-label", "clients.interval");
  for (const seconds of CLIENT_INTERVALS) {
    const option = bind(el("option"), (node) => {
      node.textContent = t("clients.everySeconds", { seconds: String(seconds) });
    });
    option.value = String(seconds);
    intervalSelect.append(option);
  }
  intervalSelect.addEventListener("change", () => {
    if (timer !== null) schedule();
  });

  const readAt = bind(el("span", "ti-read-at muted"), (node) => {
    const parts = readTime ? [t("tablesIndexes.readAt", { time: formatDateTime(readTime.toISOString()) })] : [];
    if (paused) parts.push(t("clients.paused"));
    node.textContent = parts.join(" · ");
  });

  const searchInput = el("input", "field-input ti-search");
  searchInput.type = "search";
  searchInput.name = "clients-search";
  bindAttr(searchInput, "placeholder", "clients.search");
  bindAttr(searchInput, "aria-label", "clients.search");
  searchInput.addEventListener("input", () => {
    filters.search = searchInput.value;
    render();
  });
  const stateSelect = el("select", "field-input ti-filter");
  stateSelect.name = "clients-state";
  bindAttr(stateSelect, "aria-label", "clients.filterState");
  stateSelect.addEventListener("change", () => {
    filters.state = stateSelect.value as ClientFilters["state"];
    render();
  });
  const userSelect = el("select", "field-input ti-filter");
  userSelect.name = "clients-user";
  bindAttr(userSelect, "aria-label", "clients.filterUser");
  userSelect.addEventListener("change", () => {
    filters.user = userSelect.value;
    render();
  });
  const durationSelect = el("select", "field-input ti-filter");
  durationSelect.name = "clients-duration";
  bindAttr(durationSelect, "aria-label", "clients.filterDuration");
  durationSelect.addEventListener("change", () => {
    filters.minSeconds = Number(durationSelect.value);
    render();
  });

  const summary = el("p", "lock-summary client-summary");
  const samplingLine = el("div", "client-sampling");
  const history = createHistoryPanel(client, deps);
  const notes = el("div", "ti-notes");
  const tableHost = el("div", "ti-table-wrap");
  const findingsHost = el("div", "ti-findings");
  const status = el("div", "conn-status");
  status.hidden = true;
  const body = el(
    "div",
    "ti-body",
    summary,
    el(
      "div",
      "ti-toolbar",
      el("label", "ti-search-wrap", icon(Search), searchInput),
      stateSelect,
      userSelect,
      durationSelect,
    ),
    notes,
    tableHost,
    history.root,
    findingsHost,
  );
  body.hidden = true;
  const root = el(
    "div",
    "client-view",
    el("div", "ti-header lock-header", refreshButton, readAt, el("span", "spacer"), pauseButton, intervalSelect),
    bindText(el("p", "muted lock-intro"), "clients.intro"),
    samplingLine,
    status,
    body,
  );
  // rótulos, números e datas mudam com o idioma
  bind(root, () => {
    if (current) render();
  });

  function columns(map: Map<string, Finding[]>): Column[] {
    const own = (row: ClientSession): Finding[] => map.get(String(row.pid)) ?? [];
    const dash = (text: string): Node | string => (text ? techName(text) : "—");
    return [
      { key: "pid", label: "clients.col.pid", numeric: true, value: (r) => r.pid, render: historyButton },
      { key: "user", label: "clients.col.user", value: (r) => r.user, render: (r) => dash(r.user) },
      {
        key: "application",
        label: "clients.col.from",
        value: (r) => `${r.application} ${r.client}`,
        render: (r) =>
          el(
            "span",
            "client-from",
            el("span", undefined, dash(r.application)),
            el("span", "client-from-detail", dash(r.client), " · ", dash(r.database)),
          ),
      },
      { key: "state", label: "clients.col.state", value: (r) => STATES.indexOf(r.state), render: stateCell },
      { key: "duration", label: "clients.col.duration", numeric: true, value: (r) => duration(r) ?? -1, render: (r) => secondsText(duration(r)) },
      { key: "transaction", label: "clients.col.transaction", numeric: true, value: (r) => r.xact_seconds ?? -1, render: (r) => secondsText(r.xact_seconds) },
      // Problemas antes da consulta: a consulta é a coluna que encolhe, nunca os problemas
      { key: "quality", label: "clients.col.quality", value: (r) => worst(own(r)), render: (r) => quality(own(r)) },
      {
        key: "query",
        label: "clients.col.query",
        value: (r) => r.query,
        render: (r) => {
          if (!r.query) return "—";
          const node = el("span", "client-query", techName(r.query));
          node.title = r.query;
          return node;
        },
      },
      // Cancelar consulta e Encerrar sessão; a sessão do próprio app não tem ações
      { key: "actions", label: "clients.col.actions", value: (r) => (r.own ? 1 : 0), render: (r) => sessionActions(client, actionDeps, r.pid, r.own) },
    ];
  }

  function historyButton(row: ClientSession): HTMLElement {
    const button = el("button", "client-history-btn", icon(History), techName(String(row.pid)));
    button.type = "button";
    button.dataset.action = "client-history";
    button.title = t("clients.history.open");
    button.setAttribute("aria-label", t("clients.history.open"));
    button.addEventListener("click", () => void history.open(row));
    return button;
  }

  function buildTable(rows: ClientSession[], cols: Column[]): HTMLElement {
    const column = cols.find((c) => c.key === sort.key) ?? cols[0];
    const sorted = column
      ? [...rows].sort((a, b) => {
          const x = column.value(a);
          const y = column.value(b);
          const order =
            typeof x === "number" && typeof y === "number"
              ? x - y
              : String(x).localeCompare(String(y), getLanguage() === "pt" ? "pt-BR" : "en-US", { sensitivity: "base" });
          return sort.dir === "asc" ? order : -order;
        })
      : rows;
    const head = el(
      "tr",
      undefined,
      ...cols.map((col) => {
        const button = el("button", "ti-sort", el("span", undefined, t(col.label)));
        button.type = "button";
        button.dataset.sort = col.key;
        const th = el("th", col.numeric ? "num" : undefined, button);
        if (col.key === sort.key) {
          th.setAttribute("aria-sort", sort.dir === "asc" ? "ascending" : "descending");
          button.append(icon(sort.dir === "asc" ? ArrowUp : ArrowDown));
        }
        button.addEventListener("click", () => {
          sort =
            sort.key === col.key
              ? { key: col.key, dir: sort.dir === "asc" ? "desc" : "asc" }
              : { key: col.key, dir: col.numeric ? "desc" : "asc" };
          render();
        });
        return th;
      }),
    );
    const bodyRows = sorted.map((row) => {
      const tr = el("tr", undefined, ...cols.map((col) => el("td", col.numeric ? "num" : undefined, col.render(row))));
      tr.dataset.pid = String(row.pid);
      tr.dataset.state = row.state;
      return tr;
    });
    const table = el("table", "ti-table client-table", el("thead", undefined, head), el("tbody", undefined, ...bodyRows));
    return table;
  }

  function option(value: string, text: string): HTMLOptionElement {
    const node = el("option", undefined, text);
    node.value = value;
    return node;
  }

  function renderFilters(sessions: ClientSession[]): void {
    stateSelect.replaceChildren(
      option("all", t("clients.allStates")),
      ...STATES.map((s) => option(s, t(`clients.state.${s}` as MessageKey))),
    );
    stateSelect.value = filters.state;
    const users = [...new Set(sessions.map((s) => s.user).filter(Boolean))].sort();
    if (filters.user && !users.includes(filters.user)) users.push(filters.user);
    userSelect.replaceChildren(option("", t("clients.allUsers")), ...users.map((u) => option(u, u)));
    userSelect.value = filters.user;
    durationSelect.replaceChildren(
      ...DURATIONS.map((d) => option(String(d), d ? t("clients.atLeast", { seconds: String(d) }) : t("clients.anyDuration"))),
    );
    durationSelect.value = String(filters.minSeconds);
  }

  function render(): void {
    if (!current) return;
    const { clients, findings, errors } = current;
    const sessions = clients.sessions;
    const count = (state: ClientState): string => formatNumber(sessions.filter((s) => s.state === state).length);
    summary.textContent = t("clients.summary", {
      total: formatNumber(sessions.length),
      active: count("active"),
      idle: count("idle"),
      idleTx: count("idle_in_transaction"),
    });
    renderFilters(sessions);
    renderSampling(samplingLine, current.sampling, client);

    const noteItems: HTMLElement[] = [];
    const visibility = el("p", "muted");
    visibility.dataset.note = "visibility";
    visibility.append(
      t("clients.visibility"),
      " ",
      techName(clients.engine === "postgresql" ? "pg_read_all_stats" : "PROCESS"),
      ".",
    );
    noteItems.push(visibility);
    if (clients.truncated) {
      const note = el("p", "rules-warning", t("clients.truncated"));
      note.dataset.note = "truncated";
      noteItems.push(note);
    }
    notes.replaceChildren(...noteItems);

    const map = findingsByPid(findings);
    const rows = filterSessions(sessions, filters);
    tableHost.replaceChildren(
      !sessions.length
        ? el("p", "diag-empty client-none", t("clients.none"))
        : rows.length
          ? buildTable(rows, columns(map))
          : el("p", "diag-empty ti-empty", t("clients.noMatch")),
    );

    const findingNodes: HTMLElement[] = [
      el("h3", "ti-findings-title", t("clients.findingsTitle", { count: formatNumber(findings.length) })),
    ];
    if (errors.length) {
      findingNodes.push(
        el("section", "diag-errors", el("h3", undefined, t("diagnostics.errorsTitle")), el("ul", undefined, ...errors.map(ruleErrorItem))),
      );
    }
    if (findings.length) {
      findingNodes.push(el("div", "diag-findings", ...findings.map((f) => createFinding(f))));
    } else {
      findingNodes.push(el("p", "diag-empty", t(current.rules_run ? "clients.noFindings" : "diagnostics.noRules")));
    }
    findingsHost.replaceChildren(...findingNodes);
    body.hidden = false;
  }

  function updateReadAt(): void {
    const parts = readTime ? [t("tablesIndexes.readAt", { time: formatDateTime(readTime.toISOString()) })] : [];
    if (paused) parts.push(t("clients.paused"));
    readAt.textContent = parts.join(" · ");
  }

  function updatePause(): void {
    pauseButton.replaceChildren(icon(paused ? Play : Pause), el("span", undefined, t(paused ? "clients.resume" : "clients.pause")));
    pauseButton.setAttribute("aria-pressed", String(paused));
    updateReadAt();
  }

  function clearTimer(): void {
    if (timer !== null) clearInterval(timer);
    timer = null;
  }

  function schedule(): void {
    clearTimer();
    timer = setInterval(() => {
      // tela fechada: para sozinho
      if (!root.isConnected) {
        view.stop();
        return;
      }
      void view.refresh();
    }, Number(intervalSelect.value) * 1000);
  }

  async function load(): Promise<ClientsResult | null> {
    const id = deps.connectionId();
    const saved = typed.get(id);
    let res = await client.call("clients.list", saved ? { id, password: saved } : { id });
    if (!res.ok && res.error.code === "password_required") {
      const record = deps.connection(id);
      const password = record ? await deps.askPassword(record) : null;
      if (password === null) return null;
      typed.set(id, password);
      res = await client.call("clients.list", { id, password });
    }
    if (!res.ok) {
      renderError(status, res.error);
      return null;
    }
    return res.result;
  }

  const view: ClientsView = {
    root,
    result: () => current,
    running: () => timer !== null,
    async refresh() {
      if (busy) return current;
      busy = true;
      refreshButton.disabled = true;
      bindText(refreshLabel, "clients.refreshing");
      const result = await load();
      busy = false;
      refreshButton.disabled = false;
      bindText(refreshLabel, "clients.refresh");
      if (result) {
        status.hidden = true;
        current = result;
        readTime = now();
        render();
        updateReadAt();
      } else {
        // erro ou senha recusada: para de tentar sozinho até o usuário pedir
        view.setPaused(true);
      }
      return result;
    },
    start() {
      if (!paused) schedule();
    },
    stop() {
      clearTimer();
    },
    setPaused(value) {
      paused = value;
      if (paused) clearTimer();
      else if (root.isConnected) schedule();
      updatePause();
    },
    reset() {
      clearTimer();
      current = null;
      history.close();
      samplingLine.replaceChildren();
      body.hidden = true;
      status.hidden = true;
      readTime = null;
      updateReadAt();
    },
  };
  updatePause();
  return view;
}

function samplingText(sampling: SamplerStatus): HTMLElement {
  const line = el("p", sampling.running ? "muted client-sampling-on" : "rules-warning client-sampling-off");
  line.dataset.sampling = sampling.running ? "on" : "off";
  line.textContent = sampling.running
    ? t("clients.sampling.on", {
        interval: String(sampling.interval_seconds),
        days: daysLabel(sampling.retention_days),
        samples:
          sampling.samples === 1
            ? t("clients.sampling.oneSample")
            : t("clients.sampling.samples", { count: formatNumber(sampling.samples) }),
      })
    : t("clients.sampling.off");
  if (sampling.last_error) line.append(" ", t("clients.sampling.error"), " ", techName(sampling.last_error));
  return line;
}

function daysLabel(days: number): string {
  return days === 1 ? t("clients.sampling.oneDay") : t("clients.sampling.days", { days: String(days) });
}

/** Linha do histórico (ligado ou não) e a configuração de intervalo e guarda. */
function renderSampling(host: HTMLElement, sampling: SamplerStatus, client: BridgeClient): void {
  const open = host.querySelector<HTMLElement>(".client-sampling-form")?.hidden === false;
  const configure = el("button", "btn btn-small", icon(Settings2), el("span", undefined, t("clients.sampling.configure")));
  configure.type = "button";
  configure.dataset.action = "configure-sampling";
  const intervals = [...new Set([...SAMPLING_INTERVALS, sampling.interval_seconds])].sort((a, b) => a - b);
  const retentions = [...new Set([...SAMPLING_RETENTIONS, sampling.retention_days])].sort((a, b) => a - b);
  const interval = el("select", "field-input");
  interval.name = "sampling-interval";
  interval.append(...intervals.map((v) => optionOf(String(v), t("clients.everySeconds", { seconds: String(v) }))));
  interval.value = String(sampling.interval_seconds);
  const retention = el("select", "field-input");
  retention.name = "sampling-retention";
  retention.append(...retentions.map((v) => optionOf(String(v), daysLabel(v))));
  retention.value = String(sampling.retention_days);
  const save = async (): Promise<void> => {
    const res = await client.call("sampling.set_settings", {
      interval_seconds: Number(interval.value),
      retention_days: Number(retention.value),
    });
    if (!res.ok) {
      showToast(res.error.message, { kind: "error" });
      return;
    }
    sampling.interval_seconds = res.result.interval_seconds;
    sampling.retention_days = res.result.retention_days;
    host.querySelector(".client-sampling-on, .client-sampling-off")?.replaceWith(samplingText(sampling));
    showToast(
      t("clients.sampling.saved", {
        interval: String(res.result.interval_seconds),
        days: daysLabel(res.result.retention_days),
      }),
      { kind: "success" },
    );
  };
  interval.addEventListener("change", () => void save());
  retention.addEventListener("change", () => void save());
  const form = el(
    "div",
    "client-sampling-form",
    el("label", "field", el("span", "field-label", t("clients.sampling.interval")), interval),
    el("label", "field", el("span", "field-label", t("clients.sampling.retention")), retention),
  );
  form.hidden = !open;
  configure.addEventListener("click", () => {
    form.hidden = !form.hidden;
  });
  host.replaceChildren(el("div", "client-sampling-line", samplingText(sampling), configure), form);
}

function optionOf(value: string, text: string): HTMLOptionElement {
  const node = el("option", undefined, text);
  node.value = value;
  return node;
}

function hourLabel(iso: string): string {
  const date = new Date(iso);
  return date.toLocaleString(getLanguage() === "pt" ? "pt-BR" : "en-US", {
    day: "2-digit",
    month: "2-digit",
    hour: "2-digit",
    minute: "2-digit",
    second: "2-digit",
  });
}

/** Linha do tempo: um bloco por ponto, na posição do horário, com a cor do pior estado. */
export function renderTimeline(history: ClientHistory): HTMLElement {
  const since = Date.parse(history.since);
  const span = Math.max(1, Date.parse(history.until) - since);
  const width = Math.max(0.4, (history.bucket_seconds * 1000 * 100) / span);
  const strip = el("div", "client-timeline");
  for (const bucket of history.buckets) {
    const block = el("span", `client-tick client-state-${bucket.state}`);
    block.style.left = `${((Date.parse(bucket.start) - since) * 100) / span}%`;
    block.style.width = `${width}%`;
    block.dataset.state = bucket.state;
    block.title = t("clients.history.point", {
      time: hourLabel(bucket.start),
      sessions:
        bucket.sessions === 1
          ? t("clients.history.oneSession")
          : t("clients.history.sessions", { count: String(bucket.sessions) }),
      state: t(`clients.state.${bucket.state}` as MessageKey),
    });
    strip.append(block);
  }
  const legend = el(
    "div",
    "client-legend",
    ...STATES.map((state) =>
      el("span", `client-state client-state-${state}`, el("span", "client-state-label", t(`clients.state.${state}` as MessageKey))),
    ),
  );
  return el(
    "div",
    "client-timeline-wrap",
    strip,
    el("div", "client-timeline-axis muted", el("span", undefined, hourLabel(history.since)), el("span", undefined, hourLabel(history.until))),
    legend,
  );
}

function bucketRow(bucket: HistoryBucket): HTMLElement {
  const seconds = (value: number | null): string =>
    value === null ? "—" : t("clients.seconds", { seconds: formatNumber(value) });
  const query = bucket.query ? el("span", "client-query", techName(bucket.query)) : "—";
  if (typeof query !== "string") query.title = bucket.query;
  const tr = el(
    "tr",
    undefined,
    el("td", undefined, hourLabel(bucket.start)),
    el("td", "num", formatNumber(bucket.sessions)),
    el("td", undefined, el("span", `client-state client-state-${bucket.state}`, el("span", "client-state-label", t(`clients.state.${bucket.state}` as MessageKey)))),
    el("td", "num", seconds(bucket.max_seconds)),
    el("td", "num", seconds(bucket.max_xact_seconds)),
    el("td", undefined, query),
  );
  tr.dataset.start = bucket.start;
  return tr;
}

/** Quantos pontos recentes a tabela do histórico mostra (a linha do tempo mostra todos). */
export const HISTORY_ROWS = 20;

interface HistoryPanel {
  root: HTMLElement;
  open(row: ClientSession): Promise<ClientHistory | null>;
  close(): void;
}

/** Histórico de um cliente (usuário + programa + origem), lido das amostras locais. */
function createHistoryPanel(client: BridgeClient, deps: ClientsDeps): HistoryPanel {
  let target: ClientSession | null = null;
  let hours: HistoryHours = 1;
  let data: ClientHistory | null = null;
  const root = el("section", "client-history");
  root.hidden = true;
  root.setAttribute("aria-live", "polite");

  function render(): void {
    if (!target) return;
    const who = [target.user, target.application, target.client].filter(Boolean).join(" · ");
    const title = el("h3", "client-history-title", t("clients.history.title", { client: "" }), techName(who));
    const windowSelect = el("select", "field-input");
    windowSelect.name = "history-window";
    windowSelect.setAttribute("aria-label", t("clients.history.window"));
    windowSelect.append(...HISTORY_HOURS.map((h) => optionOf(String(h), t(`clients.history.last.${h}` as MessageKey))));
    windowSelect.value = String(hours);
    windowSelect.addEventListener("change", () => {
      hours = Number(windowSelect.value) as HistoryHours;
      if (target) void panel.open(target);
    });
    const close = el("button", "btn btn-small", icon(X), el("span", undefined, t("clients.history.close")));
    close.type = "button";
    close.dataset.action = "close-history";
    close.addEventListener("click", () => panel.close());
    const parts: HTMLElement[] = [el("div", "client-history-header", title, windowSelect, close)];
    if (!data) {
      parts.push(el("p", "muted", t("clients.history.loading")));
    } else if (!data.buckets.length) {
      parts.push(el("p", "diag-empty client-history-empty", t("clients.history.empty")));
    } else {
      parts.push(renderTimeline(data));
      if (data.bucket_seconds > 60) {
        parts.push(el("p", "muted", t("clients.history.grouped", { seconds: formatNumber(data.bucket_seconds) })));
      }
      const recent = [...data.buckets].reverse().slice(0, HISTORY_ROWS);
      const head = el(
        "tr",
        undefined,
        ...(["time", "sessions", "state", "duration", "transaction", "query"] as const).map((key) =>
          el("th", ["sessions", "duration", "transaction"].includes(key) ? "num" : undefined, t(`clients.history.col.${key}`)),
        ),
      );
      parts.push(
        el("h4", undefined, t("clients.history.latest")),
        el("div", "ti-table-wrap", el("table", "ti-table client-history-table", el("thead", undefined, head), el("tbody", undefined, ...recent.map(bucketRow)))),
      );
    }
    root.replaceChildren(...parts);
  }
  bind(root, () => render());

  const panel: HistoryPanel = {
    root,
    async open(row) {
      target = row;
      data = null;
      root.hidden = false;
      render();
      const res = await client.call("clients.history", {
        id: deps.connectionId(),
        user: row.user,
        application: row.application,
        client: row.client,
        hours,
      });
      if (target !== row) return null;
      if (!res.ok) {
        showToast(res.error.message, { kind: "error" });
        panel.close();
        return null;
      }
      data = res.result;
      render();
      return data;
    },
    close() {
      target = null;
      data = null;
      root.hidden = true;
      root.replaceChildren();
    },
  };
  return panel;
}
