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
  type SessionHistory,
  type SessionSample,
} from "../bridge/commands";
import { columnTools } from "../components/column-tools";
import type { InspectionItem } from "../components/inspection";
import { el } from "../components/dom";
import { createFindingList } from "../components/finding-list";
import { icon } from "../components/icons";
import { rowSelection } from "../components/row-select";
import { sessionActions } from "../components/session-actions";
import { abortReasonText } from "./users";
import { querySummary, techName } from "../components/tech";
import { showToast } from "../components/toast";
import { bind, bindAttr, bindText, getLanguage, t, type MessageKey } from "../i18n";
import { renderError } from "./connections";
import { ruleErrorItem } from "./rule-errors";
import { formatDateTime, formatNumber, quality, worst } from "./tables-indexes";

/** Intervalos da atualização automática, em segundos. O primeiro é o padrão. */
export const CLIENT_INTERVALS = [5, 10, 30] as const;
export const STATES: ClientState[] = ["active", "idle_in_transaction", "rolling_back", "idle", "other"];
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

/** Sessão parada: a consulta que ela guarda já terminou. */
export function isStopped(state: string): boolean {
  return state === "idle" || state === "idle_in_transaction" || state === "rolling_back";
}

/** Nome da coluna de consulta conforme a sessão: em execução ou a última, que já terminou. */
export function queryLabel(state: string): string {
  return t(isStopped(state) ? "clients.history.view.query_last" : "clients.history.view.query_running");
}

function secondsText(value: number | null): string {
  return value === null ? "—" : t("clients.seconds", { seconds: formatNumber(value) });
}

function stateCell(session: ClientSession): HTMLElement {
  const cell = el("span", `client-state client-state-${session.state}`);
  cell.append(el("span", "client-state-label", t(`clients.state.${session.state}` as MessageKey)));
  if (session.state_raw) cell.append(el("span", "client-state-raw", techName(session.state_raw)));
  if (session.state === "rolling_back") {
    // tamanho do que o servidor está desfazendo; sem sugerir COMMIT nem encerrar
    const rows = el(
      "span",
      "client-state-rollback",
      t("clients.rollbackRows", {
        modified: formatNumber(session.trx_rows_modified ?? 0),
        locked: formatNumber(session.trx_rows_locked ?? 0),
      }),
    );
    rows.title = t("clients.rollbackHint");
    cell.append(rows);
  }
  return cell;
}

export interface ClientsDeps {
  connectionId: () => number;
  connection: (id: number) => ConnectionRecord | undefined;
  askPassword: (record: ConnectionRecord) => Promise<string | null>;
  now?: () => Date;
  /** Mostra o item selecionado na Inspeção; null limpa. */
  inspect?: (build: (() => InspectionItem) | null) => void;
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

  // clicar numa linha abre os detalhes e os achados só daquela sessão na Inspeção
  /** MySQL: se o log de erros do servidor diz que ele derrubou esta conexão, mostra o motivo. */
  function abortedNote(pid: number): HTMLElement | null {
    if (current?.connection.engine !== "mysql") return null;
    const note = el("div", "session-aborted rules-warning");
    note.hidden = true;
    void client.call("users.error_log", { id: deps.connectionId(), thread_id: pid }).then((res) => {
      if (!res.ok) return;
      const entry = res.result.entries.find((e) => e.kind === "aborted_connection");
      if (!entry) return;
      note.replaceChildren(el("strong", undefined, `${t("users.inspect.sessionAborted")}: `), abortReasonText(entry));
      note.hidden = false;
    });
    return note;
  }

  function sessionItem(session: ClientSession, own: Finding[]): InspectionItem {
    const dash = (text: string): string => text || "—";
    return {
      kind: "session",
      title: `${t("clients.col.pid")} ${session.pid} · ${dash(session.user)}`,
      fields: [
        { label: t("clients.col.user"), value: dash(session.user) },
        { label: t("clients.col.from"), value: [session.application, session.client, session.database].filter(Boolean).join(" · ") || "—" },
        { label: t("clients.col.state"), value: stateCell(session) },
        { label: t("clients.col.duration"), value: secondsText(duration(session)) },
        { label: t("clients.col.transaction"), value: secondsText(session.xact_seconds) },
      ],
      query: session.query ? { label: queryLabel(session.state), sql: session.query } : undefined,
      findings: own,
      actions: el("div", "session-inspect-actions", sessionActions(client, actionDeps, session.pid, session.own), ...[abortedNote(session.pid)].filter((n): n is HTMLElement => n !== null)),
    };
  }
  const selection = rowSelection(
    (tr) => tr.dataset.pid,
    (key) => {
      const session = key === null ? undefined : current?.clients.sessions.find((s) => String(s.pid) === key);
      if (!session || !current) {
        deps.inspect?.(null);
        return;
      }
      const own = findingsByPid(current.findings).get(String(session.pid)) ?? [];
      deps.inspect?.(() => sessionItem(session, own));
    },
  );

  const refreshLabel = bindText(el("span"), "clients.refresh");
  const gridColumns = columnTools("clients");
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
    el("div", "ti-header lock-header", refreshButton, readAt, el("span", "spacer"), gridColumns.resetButton, pauseButton, intervalSelect),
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
          const node = el("span", "client-query", techName(querySummary(r.query)));
          node.title = `${queryLabel(r.state)}:\n${r.query}`;
          const wrap = el("span", "client-query-cell");
          if (isStopped(r.state)) wrap.append(el("span", "client-query-tag", t("clients.history.view.query_finished")));
          wrap.append(node);
          return wrap;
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
    gridColumns.apply(table);
    selection.attach(table);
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
      findingNodes.push(createFindingList(findings));
    } else {
      findingNodes.push(el("p", "diag-empty", t(current.rules_run ? "clients.noFindings" : "diagnostics.noRules")));
    }
    // a lista completa fica recolhida sob a grade (o item selecionado mostra os dele na
    // Inspeção); os erros de regra continuam à vista
    const [findingsTitle, ...findingsRest] = findingNodes;
    const isError = (n: HTMLElement): boolean => n.classList.contains("diag-errors");
    findingsHost.replaceChildren(
      ...findingsRest.filter(isError),
      el(
        "details",
        "ti-findings-details",
        el("summary", undefined, findingsTitle as HTMLElement),
        ...findingsRest.filter((n) => !isError(n)),
      ),
    );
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
export function renderTimeline(history: ClientHistory, onPoint?: (bucket: HistoryBucket) => void): HTMLElement {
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
    const locked = locksText(bucket.max_rows_modified, bucket.max_rows_locked, bucket.max_tables_locked);
    if (locked) block.title += ` · ${locked}`;
    if (bucket.rollback_seconds !== null) {
      block.title += ` · ${t("clients.history.view.rollbackFor", { seconds: formatNumber(bucket.rollback_seconds) })}`;
    }
    if (onPoint) {
      block.classList.add("client-tick-link");
      block.addEventListener("click", () => onPoint(bucket));
    }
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

/** Linhas e tabelas que a transação travou ou alterou; vazio quando não houve transação. */
export function locksText(modified: number | null, locked: number | null, tables: number | null): string {
  const part = (key: string, count: number): string => t(`clients.history.locks.${key}` as MessageKey, { count: formatNumber(count) });
  const parts: string[] = [];
  if (modified !== null && modified > 0) parts.push(part("modified", modified));
  if (locked !== null && locked > 0) parts.push(part("locked", locked));
  if (tables !== null && tables > 0) {
    // sem número de linhas o banco é o PostgreSQL: só as tabelas, e aproximadas
    const approximate = modified === null && locked === null;
    parts.push(part(approximate ? "tablesApprox" : tables === 1 ? "oneTable" : "tables", tables));
  }
  return parts.join(" · ");
}

function bucketRow(bucket: HistoryBucket, onPoint: (bucket: HistoryBucket) => void): HTMLElement {
  const seconds = (value: number | null): string =>
    value === null ? "—" : t("clients.seconds", { seconds: formatNumber(value) });
  const view = (key: string, vars?: Record<string, string>): string => t(`clients.history.view.${key}` as MessageKey, vars);
  const query = el("span", "client-query-cell");
  if (bucket.query) {
    if (isStopped(bucket.query_state)) query.append(el("span", "client-query-tag", view("query_finished")));
    const text = el("span", "client-query", techName(querySummary(bucket.query)));
    text.title = `${queryLabel(bucket.query_state)}:\n${bucket.query}`;
    query.append(text);
    if (bucket.query_pid !== null) query.append(el("span", "client-from-detail", view("queryFrom", { pid: String(bucket.query_pid) })));
  } else {
    query.append("—");
  }
  const locks = el("span", undefined, locksText(bucket.max_rows_modified, bucket.max_rows_locked, bucket.max_tables_locked) || "—");
  if (bucket.locked_pid !== null) locks.title = view("locksFrom", { pid: String(bucket.locked_pid) });
  const when = el("button", "client-point-btn", hourLabel(bucket.start));
  when.type = "button";
  when.dataset.action = "open-point";
  when.title = view("openPoint");
  when.addEventListener("click", () => onPoint(bucket));
  const state = el("span", `client-state client-state-${bucket.state}`, el("span", "client-state-label", t(`clients.state.${bucket.state}` as MessageKey)));
  if (bucket.worst_pid !== null) state.append(el("span", "client-state-raw", view("worstFrom", { pid: String(bucket.worst_pid) })));
  if (bucket.rollback_seconds !== null) {
    // quanto o rollback durou: o mínimo que o app viu, por isso "pelo menos"
    const length = el("span", "client-state-rollback", view("rollbackFor", { seconds: formatNumber(bucket.rollback_seconds) }));
    length.title = view("rollbackHint");
    state.append(length);
  }
  const tr = el(
    "tr",
    undefined,
    el("td", undefined, when),
    el("td", "num", formatNumber(bucket.sessions)),
    el("td", undefined, state),
    el("td", "num", seconds(bucket.max_seconds)),
    el("td", "num", seconds(bucket.max_xact_seconds)),
    el("td", "client-locks", locks),
    el("td", undefined, query),
  );
  tr.dataset.start = bucket.start;
  return tr;
}

function sampleRow(sample: SessionSample): HTMLElement {
  const seconds = (value: number | null): string =>
    value === null ? "—" : t("clients.seconds", { seconds: formatNumber(value) });
  const state = (STATES as string[]).includes(sample.state) ? sample.state : "other";
  const query = el("span", "client-query-cell");
  if (sample.query) {
    if (isStopped(sample.state)) query.append(el("span", "client-query-tag", t("clients.history.view.query_finished")));
    const text = el("span", "client-query", techName(querySummary(sample.query)));
    text.title = `${queryLabel(sample.state)}:\n${sample.query}`;
    query.append(text);
  } else {
    query.append(el("span", "muted", t("clients.history.view.noOwnQuery")));
  }
  const tr = el(
    "tr",
    undefined,
    el("td", undefined, hourLabel(sample.sampled_at)),
    el("td", undefined, techName(String(sample.pid))),
    el("td", undefined, el("span", `client-state client-state-${state}`, el("span", "client-state-label", t(`clients.state.${state}` as MessageKey)))),
    el("td", "num", seconds(sample.seconds)),
    el("td", "num", seconds(sample.xact_seconds)),
    el("td", "client-locks", locksText(sample.rows_modified, sample.rows_locked, sample.tables_locked) || "—"),
    el("td", undefined, query),
  );
  tr.dataset.pid = String(sample.pid);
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
  // visão aberta: uma linha por sessão e leitura, com filtro por sessão e por ponto
  let mode: "client" | "session" = "client";
  let sessions: SessionHistory | null = null;
  let pidFilter: number | null = null;
  let point: HistoryBucket | null = null;
  let allPids: number[] = [];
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
    const modeButton = (value: "client" | "session", label: MessageKey): HTMLElement => {
      const button = el("button", "btn btn-small", t(label));
      button.type = "button";
      button.dataset.mode = value;
      button.setAttribute("aria-pressed", String(mode === value));
      button.addEventListener("click", () => {
        mode = value;
        if (value === "client") point = null;
        if (value === "session") void loadSessions();
        render();
      });
      return button;
    };
    const parts: HTMLElement[] = [
      el("div", "client-history-header", title, windowSelect, close),
      el("div", "client-history-mode", modeButton("client", "clients.history.view.byClient"), modeButton("session", "clients.history.view.bySession")),
    ];
    if (mode === "session") {
      parts.push(...sessionView());
    } else if (!data) {
      parts.push(el("p", "muted", t("clients.history.loading")));
    } else if (!data.buckets.length) {
      parts.push(el("p", "diag-empty client-history-empty", t("clients.history.empty")));
    } else {
      parts.push(renderTimeline(data, showPoint));
      if (data.bucket_seconds > 60) {
        parts.push(el("p", "muted", t("clients.history.grouped", { seconds: formatNumber(data.bucket_seconds) })));
      }
      const recent = [...data.buckets].reverse().slice(0, HISTORY_ROWS);
      const head = el(
        "tr",
        undefined,
        ...(["time", "sessions", "state", "duration", "transaction", "locks", "query"] as const).map((key) =>
          el("th", ["sessions", "duration", "transaction"].includes(key) ? "num" : undefined, t(`clients.history.col.${key}`)),
        ),
      );
      parts.push(
        el("h4", undefined, t("clients.history.latest")),
        el("div", "ti-table-wrap", el("table", "ti-table client-history-table", el("thead", undefined, head), el("tbody", undefined, ...recent.map((b) => bucketRow(b, showPoint))))),
      );
    }
    root.replaceChildren(...parts);
  }
  bind(root, () => render());

  function showPoint(bucket: HistoryBucket): void {
    mode = "session";
    point = bucket;
    pidFilter = null;
    void loadSessions();
    render();
  }

  function sessionView(): HTMLElement[] {
    const parts: HTMLElement[] = [];
    const filter = el("select", "field-input");
    filter.name = "history-session";
    filter.setAttribute("aria-label", t("clients.history.view.filter"));
    filter.append(optionOf("", t("clients.history.view.allSessions")), ...allPids.map((pid) => optionOf(String(pid), t("clients.history.view.session", { pid: String(pid) }))));
    filter.value = pidFilter === null ? "" : String(pidFilter);
    filter.addEventListener("change", () => {
      pidFilter = filter.value === "" ? null : Number(filter.value);
      void loadSessions();
      render();
    });
    const bar = el("div", "client-history-filter", filter);
    if (point) {
      const clear = el("button", "btn btn-small", t("clients.history.view.allPeriod"));
      clear.type = "button";
      clear.dataset.action = "clear-point";
      clear.addEventListener("click", () => {
        point = null;
        void loadSessions();
        render();
      });
      bar.append(el("span", "muted", t("clients.history.view.onlyPoint", { time: hourLabel(point.start) })), clear);
    }
    parts.push(bar);
    if (!sessions) {
      parts.push(el("p", "muted", t("clients.history.loading")));
    } else if (!sessions.rows.length) {
      parts.push(el("p", "diag-empty client-history-empty", t("clients.history.view.sessionsEmpty")));
    } else {
      const head = el(
        "tr",
        undefined,
        ...(["time", "colSession", "colState", "colDuration", "colXact", "colLocks", "query"] as const).map((key) => {
          const text = key === "time" ? t("clients.history.col.time") : key === "query" ? t("clients.history.col.query") : t(`clients.history.view.${key}` as MessageKey);
          return el("th", ["colDuration", "colXact"].includes(key) ? "num" : undefined, text);
        }),
      );
      if (sessions.truncated) parts.push(el("p", "muted", t("clients.history.view.truncated", { count: formatNumber(sessions.rows.length) })));
      parts.push(el("div", "ti-table-wrap", el("table", "ti-table client-history-table client-session-table", el("thead", undefined, head), el("tbody", undefined, ...sessions.rows.map(sampleRow)))));
    }
    return parts;
  }

  async function loadSessions(): Promise<void> {
    if (!target) return;
    const row = target;
    sessions = null;
    const res = await client.call("clients.history_sessions", {
      id: deps.connectionId(),
      user: row.user,
      application: row.application,
      client: row.client,
      hours,
      ...(pidFilter !== null ? { pid: pidFilter } : {}),
      ...(point ? { start: point.start, end: point.end } : {}),
    });
    if (target !== row) return;
    if (!res.ok) {
      showToast(res.error.message, { kind: "error" });
      return;
    }
    sessions = res.result;
    if (pidFilter === null && !point) allPids = [...new Set(res.result.rows.map((r) => r.pid))].sort((a, b) => a - b);
    else if (!allPids.length) allPids = [...new Set(res.result.rows.map((r) => r.pid))].sort((a, b) => a - b);
    render();
  }

  const panel: HistoryPanel = {
    root,
    async open(row) {
      target = row;
      data = null;
      mode = "client";
      sessions = null;
      pidFilter = null;
      point = null;
      allPids = [];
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
      sessions = null;
      root.hidden = true;
      root.replaceChildren();
    },
  };
  return panel;
}
