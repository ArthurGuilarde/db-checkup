import { ChartLine, CircleStop, History, Pause, Play, RefreshCw, Search, Settings2, Unplug, X } from "lucide";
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
  type QueryTextLimit,
  type SamplerStatus,
  type SeenClient,
  type SessionHistory,
  type SessionLimit,
  type SessionLimits,
  type SessionSample,
} from "../bridge/commands";
import { createDataGrid, type GridColumn } from "../components/data-grid";
import { createDomTableExport, diagnosticsModule, type ExportOrigin } from "../components/table-export";
import { createInlineLoading, createLoadingArea, withLoadingArea } from "../components/loading";
import type { InspectionItem } from "../components/inspection";
import { el } from "../components/dom";
import { createFindingList } from "../components/finding-list";
import type { BackgroundTasks } from "../components/background";
import { icon } from "../components/icons";
import { loadPref, savePref } from "../components/prefs";
import { sessionActions, type SessionAction } from "../components/session-actions";
import { openTrackSessionDialog } from "../components/tracking-dialog";
import { runIntervention } from "../components/intervention";
import { createCopySqlButton } from "../components/sql-block";
import { abortReasonText } from "./users";
import { isBlankValue, joinTechNames, querySummary, techName } from "../components/tech";
import { showToast } from "../components/toast";
import { bind, bindAttr, bindText, getLanguage, t, type MessageKey } from "../i18n";
import { renderError } from "./connections";
import { ruleErrorItem } from "./rule-errors";
import { formatDateTime, formatNumber, quality, worst } from "./tables-indexes";
import { gateIntervention } from "../components/privileges";

/** Intervalos da atualização automática, em segundos. O primeiro é o padrão. */
export const CLIENT_INTERVALS = [5, 10, 30] as const;
export const STATES: ClientState[] = ["active", "idle_in_transaction", "rolling_back", "idle", "other"];
/** Opções da configuração do histórico. Padrão decidido: 30 s e 7 dias. */
export const SAMPLING_INTERVALS = [10, 30, 60, 300] as const;
export const SAMPLING_RETENTIONS = [1, 7, 30, 90] as const;
/** Filtro de duração mínima, em segundos (0 = qualquer). */
export const DURATIONS = [0, 10, 60, 300] as const;
/**
 * Duração comparada ao limite de tempo do servidor, com a margem de Configurações:
 * `below` a partir de X% abaixo do limite; `near` entre X% abaixo e X% acima; `above` X% acima ou mais.
 */
export const RELATIVE_DURATIONS = ["below", "near", "above"] as const;
export type RelativeDuration = (typeof RELATIVE_DURATIONS)[number];

/** Segundos de um limite: o do servidor ou, sem ele, o do app que entra no lugar. */
export function limitSeconds(limit: SessionLimit | null | undefined): number | null {
  return limit?.seconds ?? limit?.app_reference?.seconds ?? null;
}

/** O limite que vale para a sessão no estado dela, em segundos; null se não há. */
export function referenceSeconds(session: ClientSession, limits: SessionLimits | null | undefined): number | null {
  if (!limits) return null;
  const state = session.state;
  if (state !== "active" && state !== "idle" && state !== "idle_in_transaction") return null;
  return limitSeconds(limits[state]);
}

/** A sessão cai na faixa escolhida em torno do limite? Sem limite no servidor nem no app, não cai. */
export function matchesRelative(
  session: ClientSession,
  choice: RelativeDuration,
  limits: SessionLimits | null | undefined,
  marginPct: number,
): boolean {
  const reference = referenceSeconds(session, limits);
  const seconds = duration(session);
  if (reference === null || seconds === null) return false;
  const margin = Math.max(0, marginPct) / 100;
  const low = reference * (1 - margin);
  const high = reference * (1 + margin);
  if (choice === "below") return seconds >= low;
  if (choice === "near") return seconds >= low && seconds <= high;
  return seconds >= high;
}

export interface ClientFilters {
  /**
   * Estados mostrados (um ou mais); lista vazia = todos. "Todos exceto parados" é
   * a lista sem `idle`.
   */
  states: ClientState[];
  user: string;
  minSeconds: number;
  /** Faixa em torno do limite do servidor; null = a duração fixa de `minSeconds` vale. */
  relative?: RelativeDuration | null;
  /** Limites do servidor e margem em %, para `relative`. */
  limits?: SessionLimits | null;
  marginPct?: number;
  search: string;
}

/** Chave da preferência do filtro de estado, uma por conexão. */
const statePrefKey = (id: number): string => `clients.state.${id}`;

/** Todos exceto as sessões paradas (Sleep no MySQL, idle no PostgreSQL). */
export const NOT_IDLE: ClientState[] = STATES.filter((s) => s !== "idle");

/** Estados sem repetição, na ordem da tela; todos marcados é o mesmo que nenhum (todos). */
export function normalizeStates(list: readonly string[]): ClientState[] {
  const picked = STATES.filter((s) => list.includes(s));
  return picked.length === STATES.length ? [] : picked;
}

/** Lê a preferência (lista em JSON; a antiga era "all", "not_idle" ou um estado). */
export function parseStatePref(saved: string | null): ClientState[] {
  if (!saved || saved === "all") return [];
  if (saved === "not_idle") return [...NOT_IDLE];
  if ((STATES as string[]).includes(saved)) return [saved as ClientState];
  try {
    const list: unknown = JSON.parse(saved);
    return Array.isArray(list) ? normalizeStates(list.map(String)) : [];
  } catch {
    return [];
  }
}

/** Duração que a tela mostra: a da consulta se ativa, senão o tempo no estado. */
export function duration(session: ClientSession): number | null {
  return session.state === "active" ? (session.query_seconds ?? session.state_seconds) : session.state_seconds;
}

export function filterSessions(sessions: ClientSession[], filters: ClientFilters): ClientSession[] {
  const search = filters.search.trim().toLowerCase();
  return sessions.filter((s) => {
    if (filters.states.length && !filters.states.includes(s.state)) return false;
    if (filters.user && s.user !== filters.user) return false;
    if (filters.relative) {
      if (!matchesRelative(s, filters.relative, filters.limits, filters.marginPct ?? 20)) return false;
    } else if (filters.minSeconds > 0 && (duration(s) ?? 0) < filters.minSeconds) return false;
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

/** Sessão parada: a consulta que ela guarda já terminou. */
export function isStopped(state: string): boolean {
  return state === "idle" || state === "idle_in_transaction" || state === "rolling_back";
}

/** Nome da coluna de consulta conforme a sessão: em execução ou o último comando. */
export function queryLabel(state: string): string {
  return t(isStopped(state) ? "clients.history.view.query_last" : "clients.history.view.query_running");
}

/**
 * Rótulo curto do que a coluna de consulta mostra: "Consulta em execução" se a sessão está
 * executando, "Último comando" se está parada. O estado em si fica só na coluna de estado.
 */
function queryKind(state: string): HTMLElement {
  const node = el("span", "client-query-kind", queryLabel(state));
  node.dataset.kind = isStopped(state) ? "last" : "running";
  return node;
}

/** o app traz no máximo tantos caracteres da consulta (`clients.reader.QUERY_MAX_CHARS`). */
export const QUERY_MAX_CHARS = 100_000;
/** O histórico guarda só o começo de cada consulta (`sampling.store.MAX_QUERY_CHARS`). */
export const HISTORY_QUERY_CHARS = 500;
/** A dica ao passar o mouse mostra no máximo tantos caracteres; a consulta inteira fica na Inspeção. */
const HINT_QUERY_CHARS = 2000;

/** Dica da coluna de consulta, sem colar dezenas de milhares de caracteres num title. */
function queryHint(label: string, query: string): string {
  return `${label}:\n${query.length > HINT_QUERY_CHARS ? `${query.slice(0, HINT_QUERY_CHARS)}…` : query}`;
}

/**
 * por que a consulta da sessão veio cortada e como vê-la inteira; null quando está inteira.
 * MySQL: a consulta em execução o app completa; a última de uma sessão parada só existe cortada.
 */
export function queryCutText(session: Pick<ClientSession, "query_cut" | "state">, engine: string, limit: QueryTextLimit | null | undefined): string | null {
  if (!session.query_cut) return null;
  if (session.query_cut === "app") return t("clients.queryCut.app", { chars: formatNumber(QUERY_MAX_CHARS) });
  const mysql = engine === "mysql";
  const name = limit?.name ?? (mysql ? "performance_schema_max_sql_text_length" : "track_activity_query_size");
  const bytes = limit ? formatNumber(limit.bytes) : "?";
  const why = t(mysql && isStopped(session.state) ? "clients.queryCut.serverIdle" : "clients.queryCut.server", { bytes, name });
  return `${why} ${t(mysql ? "clients.queryCut.howtoMysql" : "clients.queryCut.howtoPostgresql")}`;
}

/** Selo "cortada" ao lado da consulta, com o motivo na dica. */
export function queryCutBadge(reason: string): HTMLElement {
  const node = el("span", "client-query-cut", t("clients.queryCut.badge"));
  node.dataset.queryCut = "";
  node.title = reason;
  return node;
}

/** Consulta guardada pelo histórico que pode ter sido cortada no tamanho que ele guarda. */
function historyCut(query: string): string | null {
  return query.length >= HISTORY_QUERY_CHARS ? t("clients.queryCut.history", { chars: formatNumber(HISTORY_QUERY_CHARS) }) : null;
}

/** Consulta de uma linha do histórico: resumo, selo de cortada quando for o caso e Copiar. */
function historyQuery(cell: HTMLElement, state: string, query: string): void {
  const text = el("span", "client-query", techName(querySummary(query)));
  text.title = queryHint(queryLabel(state), query);
  const cut = historyCut(query);
  cell.append(text, ...(cut ? [queryCutBadge(cut)] : []), createCopySqlButton(query, undefined, cut ? () => cut : undefined));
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
  /** Abre Configurações no histórico da conexão e volta para Clientes ao salvar. */
  openSettings?: (connectionId: number) => void;
  /** Lista de leituras em segundo plano: a atualização periódica se registra aqui. */
  background?: BackgroundTasks;
  /** Depois de criar um acompanhamento a partir de uma sessão: abre a aba Acompanhar nele. */
  openTracking?: (trackingId: number) => void;
}

export interface ClientsView {
  root: HTMLElement;
  /** Lê de novo. `auto` (a atualização periódica) nem mexe no botão: só as linhas da grade mudam. */
  refresh(options?: { auto?: boolean }): Promise<ClientsResult | null>;
  /** Começa a atualização automática (a aba abriu), se não estiver pausada. */
  start(): void;
  /** Para a atualização automática sem pausar (ao sair da aba ou da tela). */
  stop(): void;
  /** Pausa ou retoma pelo botão. */
  setPaused(paused: boolean): void;
  running(): boolean;
  reset(): void;
  result(): ClientsResult | null;
  /** Abre o histórico de um usuário do banco, com todos os programas e origens, com ou sem sessão aberta. */
  openUserHistory(user: string): Promise<void>;
}

/** Tela de clientes conectados: sessões de agora, com atualização periódica e pausa. */
export function createClientsView(client: BridgeClient, deps: ClientsDeps): ClientsView {
  const now = deps.now ?? (() => new Date());
  let current: ClientsResult | null = null;
  let timer: ReturnType<typeof setInterval> | null = null;
  let paused = false;
  let busy = false;
  let readTime: Date | null = null;
  const filters: ClientFilters = { states: [], user: "", minSeconds: 0, search: "" };
  // Sessões marcadas para a ação em lote, pelo pid; vale só o que está à vista
  const marked = new Set<number>();
  let findingMap = new Map<string, Finding[]>();
  // senha digitada nesta tela, só em memória, para a atualização automática não pedir de novo
  const typed = new Map<number, string>();
  const actionDeps = { ...deps, onDone: () => void view.refresh() };

  /** Botão Acompanhar: só nas sessões com consulta em execução; o diálogo oferece juntar a um acompanhamento. */
  function withTrackButton(actions: HTMLElement, session: ClientSession): HTMLElement {
    if (session.own || session.state !== "active" || !session.query.trim()) return actions;
    const button = el("button", "btn btn-small btn-track", icon(ChartLine), bindText(el("span"), "tracking.track"));
    button.type = "button";
    button.dataset.action = "track-query";
    button.dataset.pid = String(session.pid);
    bindAttr(button, "title", "tracking.trackHint");
    button.addEventListener("click", () => {
      button.disabled = true;
      void openTrackSessionDialog(client, { ...deps, openTracking: deps.openTracking }, {
        pid: session.pid,
        query: session.query,
        user: session.user,
        host: session.client,
        seconds: session.query_seconds,
        rowsLocked: session.trx_rows_locked,
        tablesLocked: session.trx_tables_locked,
      }).finally(() => {
        button.disabled = false;
      });
    });
    actions.prepend(button);
    return actions;
  }

  // Clicar numa linha abre os detalhes e os achados só daquela sessão na Inspeção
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

  /** motivo da consulta cortada com o banco e o limite da última leitura. */
  function cutReason(session: ClientSession): string | null {
    return current ? queryCutText(session, current.clients.engine, current.clients.query_limit) : null;
  }
  function cutNote(session: ClientSession): HTMLElement | null {
    const reason = cutReason(session);
    if (!reason) return null;
    const note = el("p", "client-query-cut-note", reason);
    note.dataset.note = "query-cut";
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
      query: session.query ? { label: queryLabel(session.state), sql: session.query, note: cutNote(session) } : undefined,
      findings: own,
      actions: el("div", "session-inspect-actions", sessionActions(client, actionDeps, session.pid, session.own), ...[abortedNote(session.pid)].filter((n): n is HTMLElement => n !== null)),
    };
  }
  // O que a Inspeção mostra da sessão selecionada, para só refazê-la quando a sessão mudou
  let inspectedSignature: string | null = null;
  let lastSelected: ClientSession | null = null;
  let endedKey: string | null = null;
  /** A sessão selecionada terminou: a Inspeção diz isso em vez de fechar. */
  function endedItem(key: string): InspectionItem {
    const last = lastSelected && String(lastSelected.pid) === key ? lastSelected : null;
    return {
      kind: "session",
      title: `${t("clients.col.pid")} ${key}${last?.user ? ` · ${last.user}` : ""}`,
      fields: [{ label: t("clients.col.state"), value: t("clients.sessionEnded") }],
      findings: [],
    };
  }
  let refreshing = false;
  const grid = createDataGrid<ClientSession>({
    id: "clients",
    // Exportar na barra da grade, com módulo e tabela no arquivo
    exportOrigin: () => ({ module: diagnosticsModule("clients"), table: t("tableExport.tables.clients") }),
    exportClient: client,
    columns: gridColumnDefs(),
    rowKey: (r) => String(r.pid),
    defaultSort: { key: "duration", dir: "desc" },
    // Com a Inspeção aberta a grade não cabia; usuário e tempo de transação ficam no seletor de colunas
    defaultHidden: ["user", "transaction"],
    keepMissingSelection: true,
    rowAttrs: (r) => ({ pid: String(r.pid), state: r.state }),
    rowSignature: (r) => `${marked.has(r.pid) ? 1 : 0}${rowSignature(r)}`,
    onSelect(session, key) {
      if (key === null) {
        inspectedSignature = null;
        endedKey = null;
        deps.inspect?.(null);
        return;
      }
      if (!session || !current) {
        if (endedKey === key) return;
        endedKey = key;
        inspectedSignature = null;
        deps.inspect?.(() => endedItem(key));
        return;
      }
      endedKey = null;
      lastSelected = session;
      const signature = rowSignature(session);
      // Atualização automática: se a sessão selecionada não mudou, a Inspeção não é refeita
      if (refreshing && signature === inspectedSignature) return;
      inspectedSignature = signature;
      deps.inspect?.(() => sessionItem(session, findingMap.get(String(session.pid)) ?? []));
    },
  });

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
  // Estados como botões que ligam e desligam, um ou mais de uma vez, com a contagem
  const presetAll = el("button", "client-state-chip client-state-preset");
  presetAll.type = "button";
  presetAll.dataset.statePreset = "all";
  presetAll.addEventListener("click", () => setStates([]));
  const presetNotIdle = el("button", "client-state-chip client-state-preset");
  presetNotIdle.type = "button";
  presetNotIdle.dataset.statePreset = "not_idle";
  presetNotIdle.addEventListener("click", () => setStates(NOT_IDLE));
  const stateChips = new Map<ClientState, HTMLButtonElement>();
  for (const state of STATES) {
    const chip = el("button", `client-state-chip client-state-${state}`);
    chip.type = "button";
    chip.dataset.state = state;
    chip.addEventListener("click", () => {
      const on = filters.states.includes(state);
      // sem nenhum marcado aparecem todos: o primeiro clique mostra só aquele estado
      setStates(on ? filters.states.filter((s) => s !== state) : [...filters.states, state]);
    });
    stateChips.set(state, chip);
  }
  const stateGroup = el(
    "div",
    "client-states",
    bindText(el("span", "client-states-label muted"), "clients.states"),
    presetAll,
    presetNotIdle,
    el("span", "client-states-sep"),
    ...stateChips.values(),
  );
  stateGroup.setAttribute("role", "group");
  stateGroup.dataset.filter = "clients-state";
  bindAttr(stateGroup, "aria-label", "clients.filterState");
  bindAttr(stateGroup, "title", "clients.statesHint");

  function setStates(list: readonly string[]): void {
    filters.states = normalizeStates(list);
    // Lembrado por conexão
    savePref(statePrefKey(deps.connectionId()), JSON.stringify(filters.states));
    render();
  }

  /** Marca dos botões de estado e a contagem de cada um; os nós ficam os mesmos. */
  function updateStateChips(sessions: ClientSession[]): void {
    const same = (list: ClientState[]): boolean =>
      list.length === filters.states.length && list.every((s) => filters.states.includes(s));
    presetAll.textContent = t("clients.allStates");
    presetAll.setAttribute("aria-pressed", String(filters.states.length === 0));
    presetNotIdle.textContent = t(current?.clients.engine === "mysql" ? "clients.allExceptSleep" : "clients.allExceptIdle");
    presetNotIdle.setAttribute("aria-pressed", String(same(NOT_IDLE)));
    for (const [state, chip] of stateChips) {
      const count = sessions.filter((s) => s.state === state).length;
      const text = `${t(`clients.state.${state}` as MessageKey)} (${formatNumber(count)})`;
      if (chip.textContent !== text) chip.textContent = text;
      chip.setAttribute("aria-pressed", String(filters.states.includes(state)));
    }
  }

  // Barra das ações em lote, sobre a grade
  const bulkText = el("span", "client-bulk-count");
  const bulkButton = (action: SessionAction, label: MessageKey, data: string, iconNode: typeof CircleStop): HTMLButtonElement => {
    const button = el("button", "btn btn-small btn-danger-ghost", icon(iconNode), bindText(el("span"), label));
    button.type = "button";
    button.dataset.action = data;
    // O lote também depende de poder agir em sessões
    gateIntervention(button, deps.connectionId, () => `${deps.connection(deps.connectionId())?.engine ?? "postgresql"}.sessions.${action}_many`);
    button.addEventListener("click", () => void runBulk(action));
    return button;
  };
  const bulkCancel = bulkButton("cancel", "clients.bulk.cancel", "bulk-cancel", CircleStop);
  const bulkTerminate = bulkButton("terminate", "clients.bulk.terminate", "bulk-terminate", Unplug);
  const bulkClear = el("button", "btn btn-small", bindText(el("span"), "clients.bulk.clear"));
  bulkClear.type = "button";
  bulkClear.dataset.action = "bulk-clear";
  bulkClear.addEventListener("click", () => {
    marked.clear();
    syncMarks();
  });
  const bulkBar = el("div", "client-bulk", bulkText, el("span", "spacer"), bulkCancel, bulkTerminate, bulkClear);
  bulkBar.setAttribute("role", "region");
  bindAttr(bulkBar, "aria-label", "clients.bulk.hint");

  /** Sessões que podem ser marcadas: as que estão à vista (todas as páginas), menos as do app. */
  function markable(): ClientSession[] {
    return grid.rows().filter((r) => !r.own);
  }

  /** Marcadas que seguem à vista; o resto sai da marcação (terminou ou o filtro escondeu). */
  function markedSessions(): ClientSession[] {
    return markable().filter((r) => marked.has(r.pid));
  }

  /** Caixas da grade, a de marcar todas e a barra seguem `marked`. */
  function syncMarks(): void {
    const keep = new Set(markedSessions().map((r) => r.pid));
    for (const pid of [...marked]) if (!keep.has(pid)) marked.delete(pid);
    for (const box of root.querySelectorAll<HTMLInputElement>("input[data-mark-pid]")) {
      box.checked = marked.has(Number(box.dataset.markPid));
      box.closest("tr")?.classList.toggle("row-marked", box.checked);
    }
    const total = markable().length;
    const all = root.querySelector<HTMLInputElement>('input[name="clients-select-all"]');
    if (all) {
      all.checked = total > 0 && marked.size === total;
      all.indeterminate = marked.size > 0 && marked.size < total;
      all.disabled = total === 0;
    }
    const count = marked.size;
    bulkText.textContent = count === 0 ? t("clients.bulk.hint") : count === 1 ? t("clients.bulk.one") : t("clients.bulk.count", { count: formatNumber(count) });
    bulkText.classList.toggle("muted", count === 0);
    bulkBar.dataset.count = String(count);
    for (const button of [bulkCancel, bulkTerminate]) button.disabled = count === 0;
    bulkClear.hidden = count === 0;
  }

  function markCell(row: ClientSession): Node {
    if (row.own) return el("span", "client-mark-own muted", "—");
    const box = el("input", "client-mark");
    box.type = "checkbox";
    box.dataset.markPid = String(row.pid);
    box.checked = marked.has(row.pid);
    box.setAttribute("aria-label", t("clients.bulk.select", { pid: String(row.pid) }));
    box.addEventListener("change", () => {
      if (box.checked) marked.add(row.pid);
      else marked.delete(row.pid);
      syncMarks();
    });
    return box;
  }

  function markAllHeader(): Node {
    const box = el("input", "client-mark-all");
    box.type = "checkbox";
    box.name = "clients-select-all";
    box.setAttribute("aria-label", t("clients.bulk.selectAll"));
    box.title = t("clients.bulk.selectAll");
    box.addEventListener("change", () => {
      if (box.checked) for (const r of markable()) marked.add(r.pid);
      else marked.clear();
      syncMarks();
    });
    // a grade refaz o cabeçalho: o estado vem de `marked` logo depois
    queueMicrotask(syncMarks);
    return box;
  }

  /** Lista das sessões que recebem o comando, no diálogo de confirmação. */
  function bulkList(list: ClientSession[]): HTMLElement {
    const items = list.map((r) =>
      el(
        "li",
        undefined,
        el("strong", undefined, techName(String(r.pid))),
        ` · ${r.user || "—"} · ${t(`clients.state.${r.state}` as MessageKey)}`,
        r.query ? el("span", "muted", " · ", techName(querySummary(r.query))) : "",
      ),
    );
    return el(
      "div",
      "client-bulk-list",
      el("p", "field-label", t("clients.bulk.listTitle", { count: formatNumber(list.length) })),
      el("ul", undefined, ...items),
    );
  }

  /** Cancela ou encerra todas as marcadas com uma intervenção só (prévia, confirmação, histórico). */
  async function runBulk(action: SessionAction): Promise<void> {
    const list = markedSessions();
    const id = deps.connectionId();
    const record = deps.connection(id);
    if (!list.length || !record) return;
    for (const button of [bulkCancel, bulkTerminate]) button.disabled = true;
    try {
      const outcome = await runIntervention(
        client,
        id,
        `${record.engine}.sessions.${action}_many`,
        { pid: list.map((r) => r.pid) },
        { askPassword: deps.askPassword, extra: () => bulkList(list) },
      );
      if (outcome === "done") {
        marked.clear();
        await view.refresh();
      }
    } finally {
      syncMarks();
    }
  }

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
    const value = durationSelect.value;
    const relative = (RELATIVE_DURATIONS as readonly string[]).includes(value) ? (value as RelativeDuration) : null;
    filters.relative = relative;
    filters.minSeconds = relative ? 0 : Number(value);
    render();
  });
  // De onde vem a referência da duração (limite do servidor e margem)
  const durationRef = el("p", "muted client-duration-ref");
  durationRef.hidden = true;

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
      userSelect,
      durationSelect,
    ),
    stateGroup,
    durationRef,
    notes,
    bulkBar,
    tableHost,
    history.root,
    findingsHost,
  );
  body.hidden = true;
  // Indicador de carregamento padrão sobre a área da tela (a atualização automática não o usa)
  const loading = createLoadingArea({ timeoutMs: 120_000, onRetry: () => void view.refresh() });
  loading.content.append(body);
  const root = el(
    "div",
    "client-view",
    el("div", "ti-header lock-header", refreshButton, readAt, el("span", "spacer"), pauseButton, intervalSelect),
    bindText(el("p", "muted lock-intro"), "clients.intro"),
    samplingLine,
    status,
    loading.root,
  );
  // rótulos, números e datas mudam com o idioma
  bind(root, () => {
    if (current) render();
  });

  function gridColumnDefs(): GridColumn<ClientSession>[] {
    const own = (row: ClientSession): Finding[] => findingMap.get(String(row.pid)) ?? [];
    const dash = (text: string): Node | string => (text ? techName(text) : "—");
    return [
      { key: "pid", label: "clients.col.pid", numeric: true, value: (r) => r.pid, render: historyButton },
      { key: "user", label: "clients.col.user", value: (r) => r.user, render: (r) => dash(r.user) },
      {
        key: "application",
        label: "clients.col.from",
        value: (r) => `${r.application} ${r.client}`,
        // Parte vazia some; o "—" aparece uma vez só, quando faltam as três
        render: (r) => {
          const cell = el("span", "client-from");
          if (!isBlankValue(r.application)) cell.append(el("span", undefined, techName(r.application)));
          const detail = [r.client, r.database].filter((v) => !isBlankValue(v));
          if (detail.length) cell.append(el("span", "client-from-detail", ...joinTechNames(detail)));
          if (!cell.childNodes.length) cell.append("—");
          return cell;
        },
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
        hint: (r) => (r.query ? queryHint(queryLabel(r.state), r.query) : null),
        render: (r) => {
          if (!r.query) return "—";
          const node = el("span", "client-query", techName(querySummary(r.query)));
          const wrap = el("span", "client-query-cell");
          wrap.append(queryKind(r.state));
          wrap.append(node);
          // consulta cortada ganha o selo e, ao copiar, o aviso de que veio só o começo
          const reason = cutReason(r);
          if (reason) wrap.append(queryCutBadge(reason));
          wrap.append(createCopySqlButton(r.query, undefined, reason ? () => t("clients.queryCut.copied") : undefined));
          return wrap;
        },
      },
      // Cancelar consulta e Encerrar sessão; a sessão do próprio app não tem ações
      { key: "actions", label: "clients.col.actions", value: (r) => (r.own ? 1 : 0), render: (r) => withTrackButton(sessionActions(client, actionDeps, r.pid, r.own), r) },
      // Caixa para marcar a sessão (a do app não tem). Fica no fim da lista para não mudar a
      // Posição das outras nas preferências antigas, mas a grade a mostra sempre primeiro
      { key: "select", label: "clients.col.select", pinned: true, noExport: true, value: (r) => (marked.has(r.pid) ? 1 : 0), render: markCell, header: markAllHeader },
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

  function option(value: string, text: string): HTMLOptionElement {
    const node = el("option", undefined, text);
    node.value = value;
    return node;
  }

  function renderFilters(sessions: ClientSession[]): void {
    const users = [...new Set(sessions.map((s) => s.user).filter(Boolean))].sort();
    if (filters.user && !users.includes(filters.user)) users.push(filters.user);
    userSelect.replaceChildren(option("", t("clients.allUsers")), ...users.map((u) => option(u, u)));
    userSelect.value = filters.user;
  }

  /** Opções da Duração: Qualquer, as faixas pelo limite do servidor e as fixas. */
  function renderDuration(): void {
    const limits = filters.limits;
    const pct = formatNumber(filters.marginPct ?? 20);
    const hasLimit = !!limits && Object.values(limits).some((l) => limitSeconds(l) !== null);
    const relative = el("optgroup");
    relative.label = t(hasLimit ? "clients.duration.byServer" : "clients.duration.noServerLimit");
    for (const choice of RELATIVE_DURATIONS) {
      const node = option(choice, t(`clients.duration.${choice}` as MessageKey, { pct }));
      node.disabled = !hasLimit;
      relative.append(node);
    }
    const fixed = el("optgroup");
    fixed.label = t("clients.duration.fixed");
    fixed.append(...DURATIONS.filter((d) => d > 0).map((d) => option(String(d), t("clients.atLeast", { seconds: String(d) }))));
    durationSelect.replaceChildren(option("0", t("clients.anyDuration")), relative, fixed);
    if (filters.relative && !hasLimit) filters.relative = null;
    durationSelect.value = filters.relative ?? String(filters.minSeconds);
    durationRef.hidden = !filters.relative;
    durationRef.textContent = filters.relative ? referenceText(limits, pct) : "";
  }

  /**
   * "Referência: wait_timeout 28.800 s (parada, parada com transação aberta) · margem 20%". Sem limite
   * no servidor, diz qual limite de Configurações entrou no lugar e quais estados ficam de fora.
   */
  function referenceText(limits: SessionLimits | null | undefined, pct: string): string {
    const seconds = (value: number): string => t("clients.seconds", { seconds: formatNumber(value) });
    const byText = new Map<string, string[]>();
    const leftOut: string[] = [];
    for (const state of ["active", "idle", "idle_in_transaction"] as const) {
      const limit = limits?.[state];
      const stateName = t(`clients.state.${state}` as MessageKey);
      if (limitSeconds(limit) === null) leftOut.push(stateName);
      if (!limit) continue;
      const app = limit.seconds === null ? limit.app_reference : null;
      const text = app
        ? t("clients.duration.appReference", { name: limit.name || "—", label: app.label, seconds: seconds(app.seconds) })
        : `${limit.name} ${limit.seconds === null ? t("clients.duration.unlimited") : seconds(limit.seconds)}`;
      byText.set(text, [...(byText.get(text) ?? []), stateName]);
    }
    const parts = [...byText].map(([text, states]) => `${text} (${states.join(", ")})`);
    const out = t("clients.duration.reference", { limits: parts.join(" · "), pct });
    return leftOut.length ? `${out} ${t("clients.duration.leftOut", { states: leftOut.join(", ") })}` : out;
  }

  /** Troca o conteúdo de `host` só se o desenho mudou, para não recriar nós iguais. */
  function swapIfChanged(host: HTMLElement, nodes: Node[]): void {
    const opened = host.querySelector("details")?.open ?? false;
    if (opened) for (const node of nodes) if (node instanceof HTMLElement) node.querySelector("details")?.setAttribute("open", "");
    const html = (list: Node[]): string => list.map((n) => (n instanceof HTMLElement ? n.outerHTML : (n.textContent ?? ""))).join("");
    if (html([...host.childNodes]) === html(nodes)) return;
    host.replaceChildren(...nodes);
    for (const details of host.querySelectorAll("details")) details.open = opened;
  }

  /** Chave de uma linha: se não mudou, a linha em tela fica como está. */
  function rowSignature(row: ClientSession): string {
    return JSON.stringify([row, findingMap.get(String(row.pid)) ?? []]);
  }

  let lastUsers = "";
  let lastDurationKey = "";
  let lastSamplingKey = "";

  let stateRestoredFor: number | null = null;
  /** Restaura o filtro de estado lembrado da conexão; roda uma vez por conexão. */
  function restoreState(): void {
    const id = deps.connectionId();
    if (stateRestoredFor === id) return;
    stateRestoredFor = id;
    filters.states = parseStatePref(loadPref(statePrefKey(id)));
  }

  /** Mostra os dados de `current`. `data` troca só o que mudou (atualização automática); senão refaz tudo. */
  function render(mode: "full" | "data" = "full"): void {
    if (!current) return;
    restoreState();
    const { clients, findings, errors } = current;
    const sessions = clients.sessions;
    const count = (state: ClientState): string => formatNumber(sessions.filter((s) => s.state === state).length);
    summary.textContent = t("clients.summary", {
      total: formatNumber(sessions.length),
      active: count("active"),
      idle: count("idle"),
      idleTx: count("idle_in_transaction"),
    });
    const users = [...new Set(sessions.map((s) => s.user).filter(Boolean))].sort().join("\u0000");
    if (mode === "full" || users !== lastUsers) renderFilters(sessions);
    lastUsers = users;
    // Referência da Duração; as opções só são refeitas se o limite ou a margem mudaram
    filters.limits = current.session_limits ?? null;
    filters.marginPct = current.duration_margin_pct ?? 20;
    const durationKey = JSON.stringify([filters.limits, filters.marginPct, getLanguage()]);
    if (mode === "full" || durationKey !== lastDurationKey) renderDuration();
    lastDurationKey = durationKey;
    // a linha do histórico só é refeita se o intervalo ou a guarda mudaram; senão troca só o texto
    const samplingKey = `${current.sampling.interval_seconds}/${current.sampling.retention_days}`;
    if (mode === "full" || samplingKey !== lastSamplingKey || !samplingLine.querySelector("[data-sampling]")) {
      renderSampling(samplingLine, current.sampling, () => deps.openSettings?.(deps.connectionId()), () => void history.pick());
    } else {
      const text = samplingLine.querySelector<HTMLElement>("[data-sampling]");
      const next = samplingText(current.sampling);
      if (text && text.outerHTML !== next.outerHTML) text.replaceWith(next);
    }
    lastSamplingKey = samplingKey;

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
    if (mode === "full") notes.replaceChildren(...noteItems);
    else swapIfChanged(notes, noteItems);

    findingMap = findingsByPid(findings);
    grid.setFilter((row) => filterSessions([row], filters).length > 0);
    refreshing = mode === "data";
    grid.setRows(sessions);
    refreshing = false;
    updateStateChips(sessions);
    syncMarks();
    const shown = grid.rows().length;
    const want: HTMLElement = !sessions.length
      ? el("p", "diag-empty client-none", t("clients.none"))
      : shown
        ? grid.root
        : el("p", "diag-empty ti-empty", t("clients.noMatch"));
    const have = tableHost.firstElementChild;
    const same = want === grid.root ? have === grid.root : have !== grid.root && have?.className === want.className;
    if (!same) tableHost.replaceChildren(want);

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
    const findingsNodes = [
      ...findingsRest.filter(isError),
      el(
        "details",
        "ti-findings-details",
        el("summary", undefined, findingsTitle as HTMLElement),
        ...findingsRest.filter((n) => !isError(n)),
      ),
    ];
    if (mode === "full") findingsHost.replaceChildren(...findingsNodes);
    else swapIfChanged(findingsHost, findingsNodes);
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

  // A chave é da conexão; trocar de conexão e voltar nunca deixa dois relógios ligados
  let taskKey: string | null = null;

  function clearTimer(): void {
    if (timer !== null) clearInterval(timer);
    timer = null;
    if (taskKey !== null) deps.background?.unregister(taskKey);
    taskKey = null;
  }

  function schedule(): void {
    clearTimer();
    const seconds = Number(intervalSelect.value);
    // Segue rodando com a tela fechada: só para ao pausar, trocar de conexão ou o erro
    timer = setInterval(() => void view.refresh({ auto: true }), seconds * 1000);
    const id = deps.connectionId();
    taskKey = `clients:${id}`;
    deps.background?.register({
      key: taskKey,
      connectionId: id,
      label: t("background.clients"),
      connectionName: deps.connection(id)?.name ?? String(id),
      intervalSeconds: seconds,
      pause: () => view.setPaused(true),
    });
  }

  async function load(auto = false): Promise<ClientsResult | null> {
    const id = deps.connectionId();
    const saved = typed.get(id);
    let res = await client.call("clients.list", saved ? { id, password: saved } : { id });
    if (!res.ok && res.error.code === "password_required") {
      // Leitura em segundo plano nunca abre diálogo: pausa e espera o usuário
      if (auto && !root.isConnected) return null;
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
    async refresh(options = {}) {
      if (busy) return current;
      busy = true;
      // A atualização automática não mexe no botão: nada fora da grade pisca
      if (!options.auto) refreshButton.disabled = true;
      const result = await load(options.auto === true);
      busy = false;
      if (!options.auto) refreshButton.disabled = false;
      if (result) {
        status.hidden = true;
        const first = current === null || body.hidden;
        current = result;
        readTime = now();
        render(first ? "full" : "data");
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
      else schedule();
      updatePause();
    },
    async openUserHistory(user) {
      await history.open({ user, application: null, client: null });
    },
    reset() {
      clearTimer();
      current = null;
      stateRestoredFor = null;
      marked.clear();
      history.close();
      samplingLine.replaceChildren();
      body.hidden = true;
      status.hidden = true;
      readTime = null;
      updateReadAt();
    },
  };
  // Indicador padrão na leitura pedida pelo usuário; a automática segue sem piscar
  view.refresh = withLoadingArea(loading, view.refresh, () => t("clients.loadingStep"), (options) => options?.auto === true);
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

/**
 * Linha do histórico (ligado ou não) e o botão que abre a configuração. A configuração
 * mora em Configurações (intervalo, guarda e tamanho); o botão leva até lá, já na conexão ativa.
 */
function renderSampling(host: HTMLElement, sampling: SamplerStatus, onConfigure: () => void, onPick: () => void): void {
  const configure = el("button", "btn btn-small", icon(Settings2), el("span", undefined, t("clients.sampling.configure")));
  configure.type = "button";
  configure.dataset.action = "configure-sampling";
  configure.addEventListener("click", onConfigure);
  // Histórico de qualquer usuário gravado, mesmo sem sessão aberta agora
  const pick = el("button", "btn btn-small", icon(History), el("span", undefined, t("clients.history.pick.open")));
  pick.type = "button";
  pick.dataset.action = "open-user-history";
  pick.addEventListener("click", onPick);
  host.replaceChildren(el("div", "client-sampling-line", samplingText(sampling), pick, configure));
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
/** Origens de um ponto em texto curto: as primeiras e "+N" com o resto. */
export function hostsText(hosts: string[], max = 3): string {
  if (hosts.length <= max) return hosts.join(", ");
  return `${hosts.slice(0, max).join(", ")} ${t("clients.history.origins.more", { count: formatNumber(hosts.length - max) })}`;
}

/** Resumo das origens do período no histórico que junta todas: uma só, várias ou nenhuma. */
export function originsSummary(history: ClientHistory): HTMLElement {
  const hosts = [...new Set(history.buckets.flatMap((b) => b.hosts ?? []))].sort((a, b) => a.localeCompare(b));
  const text =
    hosts.length === 0
      ? t("clients.history.origins.none")
      : hosts.length === 1
        ? t("clients.history.origins.one", { host: hosts[0] ?? "" })
        : t("clients.history.origins.many", { count: formatNumber(hosts.length), hosts: hostsText(hosts, 10) });
  const p = el("p", "client-history-origins", text);
  p.title = t("clients.history.origins.hint");
  p.dataset.origins = String(hosts.length);
  return p;
}

export function renderTimeline(history: ClientHistory, onPoint?: (bucket: HistoryBucket) => void, showOrigins = false): HTMLElement {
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
    if (showOrigins && bucket.hosts?.length) block.title += ` · ${t("clients.history.pointOrigins", { hosts: hostsText(bucket.hosts) })}`;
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

/** "42 min", "15 s", "1 h": o tamanho de um ponto agrupado, em linguagem simples. */
export function humanSpan(seconds: number): string {
  const total = Math.max(1, Math.round(seconds));
  if (total < 60) return t("clients.history.span.seconds", { n: formatNumber(total) });
  if (total < 3600) return t("clients.history.span.minutes", { n: formatNumber(Math.round(total / 60)) });
  const hours = Math.floor(total / 3600);
  const minutes = Math.round((total % 3600) / 60);
  return minutes
    ? t("clients.history.span.hoursMinutes", { h: formatNumber(hours), m: formatNumber(minutes) })
    : t("clients.history.span.hours", { n: formatNumber(hours) });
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

/** Célula Origem do histórico que junta todas as origens. */
function originCell(hosts: string[]): HTMLElement {
  const cell = el("td", "client-origin", hosts.length ? techName(hostsText(hosts)) : "—");
  if (hosts.length > 1) cell.title = hosts.join(", ");
  return cell;
}

function bucketRow(bucket: HistoryBucket, onPoint: (bucket: HistoryBucket) => void, showOrigin = false): HTMLElement {
  const seconds = (value: number | null): string =>
    value === null ? "—" : t("clients.seconds", { seconds: formatNumber(value) });
  const view = (key: string, vars?: Record<string, string>): string => t(`clients.history.view.${key}` as MessageKey, vars);
  const query = el("span", "client-query-cell");
  if (bucket.query) {
    query.append(queryKind(bucket.query_state));
    historyQuery(query, bucket.query_state, bucket.query);
    // mesma sessão do estado: o estado já diz qual é
    if (bucket.query_pid !== null && bucket.query_pid !== bucket.worst_pid) {
      query.append(el("span", "client-from-detail", view("queryFrom", { pid: String(bucket.query_pid) })));
    }
  } else {
    query.append(el("span", "muted", bucket.worst_pid !== null ? view("noOwnQuery") : "—"));
  }
  const locks = el("span", undefined, locksText(bucket.max_rows_modified, bucket.max_rows_locked, bucket.max_tables_locked) || "—");
  if (bucket.locked_pid !== null) locks.title = view("locksFrom", { pid: String(bucket.locked_pid) });
  const when = el("button", "client-point-btn", hourLabel(bucket.start));
  when.type = "button";
  when.dataset.action = "open-point";
  when.title = view("openPoint");
  when.addEventListener("click", () => onPoint(bucket));
  const state = el("span", `client-state client-state-${bucket.state}`, el("span", "client-state-label", t(`clients.state.${bucket.state}` as MessageKey)));
  if (bucket.worst_pid !== null) {
    const same = bucket.query_pid === bucket.worst_pid;
    state.append(el("span", "client-state-raw", view(same ? "sameSession" : "worstFrom", { pid: String(bucket.worst_pid) })));
  }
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
    ...(showOrigin ? [originCell(bucket.hosts ?? [])] : []),
    el("td", undefined, state),
    el("td", "num", seconds(bucket.max_seconds)),
    el("td", "num", seconds(bucket.max_xact_seconds)),
    el("td", "client-locks", locks),
    el("td", undefined, query),
  );
  tr.dataset.start = bucket.start;
  return tr;
}

/** O que a visão aberta mostra de onde veio cada sessão: só quando o histórico junta várias. */
interface SampleOrigin {
  host: boolean;
  application: boolean;
}

function sampleRow(sample: SessionSample, origin: SampleOrigin = { host: false, application: false }): HTMLElement {
  const seconds = (value: number | null): string =>
    value === null ? "—" : t("clients.seconds", { seconds: formatNumber(value) });
  const state = (STATES as string[]).includes(sample.state) ? sample.state : "other";
  const query = el("span", "client-query-cell");
  if (sample.query) {
    query.append(queryKind(sample.state));
    historyQuery(query, sample.state, sample.query);
  } else {
    query.append(el("span", "muted", t("clients.history.view.noOwnQuery")));
  }
  const tr = el(
    "tr",
    undefined,
    el("td", undefined, hourLabel(sample.sampled_at)),
    el("td", undefined, techName(String(sample.pid))),
    ...(origin.host || origin.application ? [sampleOriginCell(sample, origin)] : []),
    el("td", undefined, el("span", `client-state client-state-${state}`, el("span", "client-state-label", t(`clients.state.${state}` as MessageKey)))),
    el("td", "num", seconds(sample.seconds)),
    el("td", "num", seconds(sample.xact_seconds)),
    el("td", "client-locks", locksText(sample.rows_modified, sample.rows_locked, sample.tables_locked) || "—"),
    el("td", undefined, query),
  );
  tr.dataset.pid = String(sample.pid);
  return tr;
}

function sampleOriginCell(sample: SessionSample, origin: SampleOrigin): HTMLElement {
  const cell = el("td", "client-origin");
  if (origin.host) cell.append(sample.client_host ? techName(sample.client_host) : el("span", "muted", t("clients.history.pick.noHost")));
  if (origin.application) cell.append(el("span", "client-from-detail", sample.application || t("clients.history.pick.noApp")));
  return cell;
}

/** Quantos pontos recentes a tabela do histórico mostra (a linha do tempo mostra todos). */
export const HISTORY_ROWS = 20;

interface HistoryPanel {
  root: HTMLElement;
  open(row: HistoryTarget): Promise<ClientHistory | null>;
  /** Abre só o seletor de usuário, para quem não tem sessão aberta agora. */
  pick(): Promise<void>;
  close(): void;
}

/** De quem é o histórico: programa e origem em null valem todos os do usuário. */
export interface HistoryTarget {
  user: string;
  application: string | null;
  client: string | null;
}

/** Separa usuário e cliente nas opções do seletor. */
const KEY_SEP = "\u0000";

/** Histórico de um cliente (usuário + programa + origem), lido das amostras locais. */
function createHistoryPanel(client: BridgeClient, deps: ClientsDeps): HistoryPanel {
  let target: HistoryTarget | null = null;
  // Quem aparece no histórico gravado: lido ao abrir o painel
  let seen: SeenClient[] | null = null;
  // a lista só decide "sem registros" se foi lida de verdade
  let seenRead = false;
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

  function whoOf(value: HistoryTarget): string {
    if (value.application === null && value.client === null) return `${value.user} · ${t("clients.history.pick.allClients")}`;
    return [value.user, value.application, value.client].filter(Boolean).join(" · ");
  }

  /** Seletores de usuário e de programa/origem com quem está no histórico gravado. */
  function pickers(): HTMLElement {
    const list = seen ?? [];
    const users = [...new Set(list.map((c) => c.user))].sort((a, b) => a.localeCompare(b));
    if (target && !users.includes(target.user)) users.unshift(target.user);
    const userSelect = el("select", "field-input");
    userSelect.name = "history-user";
    userSelect.setAttribute("aria-label", t("clients.history.pick.user"));
    if (!target) userSelect.append(optionOf("", t("clients.history.pick.choose")));
    userSelect.append(...users.map((u) => optionOf(u, u)));
    userSelect.value = target?.user ?? "";
    userSelect.addEventListener("change", () => {
      if (userSelect.value) void panel.open({ user: userSelect.value, application: null, client: null });
    });
    const parts: HTMLElement[] = [el("label", "client-history-pick", el("span", "muted", t("clients.history.pick.user")), userSelect)];
    if (target) {
      const user = target.user;
      const keySelect = el("select", "field-input");
      keySelect.name = "history-client";
      keySelect.setAttribute("aria-label", t("clients.history.pick.client"));
      keySelect.append(optionOf("", t("clients.history.pick.allClients")));
      const keys = list.filter((c) => c.user === user);
      const current = target.application === null && target.client === null ? "" : `${target.application ?? ""}${KEY_SEP}${target.client ?? ""}`;
      for (const c of keys) {
        const label = [c.application || t("clients.history.pick.noApp"), c.client_host || t("clients.history.pick.noHost")].join(" · ");
        keySelect.append(optionOf(`${c.application}${KEY_SEP}${c.client_host}`, label));
      }
      if (current && ![...keySelect.options].some((o) => o.value === current)) {
        keySelect.append(optionOf(current, [target.application, target.client].filter(Boolean).join(" · ")));
      }
      keySelect.value = current;
      keySelect.addEventListener("change", () => {
        if (!keySelect.value) {
          void panel.open({ user, application: null, client: null });
          return;
        }
        const [application = "", host = ""] = keySelect.value.split(KEY_SEP);
        void panel.open({ user, application, client: host });
      });
      parts.push(el("label", "client-history-pick", el("span", "muted", t("clients.history.pick.client")), keySelect));
    }
    return el("div", "client-history-pickers", ...parts);
  }

  function render(): void {
    const close = el("button", "btn btn-small", icon(X), el("span", undefined, t("clients.history.close")));
    close.type = "button";
    close.dataset.action = "close-history";
    close.addEventListener("click", () => panel.close());
    if (!target) {
      // Só o seletor: ninguém escolhido ainda
      const title = el("h3", "client-history-title", t("clients.history.pick.title"));
      const parts: HTMLElement[] = [el("div", "client-history-header", title, close)];
      if (!seen) parts.push(createInlineLoading("clients.history.loading"));
      else if (!seen.length) parts.push(el("p", "diag-empty client-history-empty", t("clients.history.pick.none")));
      else parts.push(pickers(), el("p", "muted", t("clients.history.pick.hint")));
      root.replaceChildren(...parts);
      return;
    }
    const who = whoOf(target);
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
      pickers(),
      el("div", "client-history-mode", modeButton("client", "clients.history.view.byClient"), modeButton("session", "clients.history.view.bySession")),
    ];
    if (mode === "session") {
      parts.push(...sessionView());
    } else if (!data) {
      parts.push(createInlineLoading("clients.history.loading"));
    } else if (!data.buckets.length) {
      // Usuário sem nenhuma gravação (aberto por Usuários ou Acessos) ganha a explicação própria
      const recorded = (seen ?? []).some((c) => c.user === target?.user);
      parts.push(el("p", "diag-empty client-history-empty", t(seenRead && !recorded ? "clients.history.pick.noRecords" : "clients.history.empty")));
    } else {
      const mixed = target.client === null;
      // o histórico que junta todas as origens diz de onde vieram as sessões
      if (mixed) parts.push(originsSummary(data));
      parts.push(renderTimeline(data, showPoint, mixed));
      const grouped = el("p", "muted client-history-grouped", t("clients.history.grouped", { span: humanSpan(data.bucket_seconds) }));
      grouped.dataset.bucketSeconds = String(data.bucket_seconds);
      parts.push(grouped);
      const recent = data.buckets.toReversed().slice(0, HISTORY_ROWS);
      const head = el(
        "tr",
        undefined,
        ...(["time", "sessions", ...(mixed ? (["origin"] as const) : []), "state", "duration", "transaction", "locks", "query"] as const).map((key) =>
          el("th", ["sessions", "duration", "transaction"].includes(key) ? "num" : undefined, t(`clients.history.col.${key}`)),
        ),
      );
      const table = el("table", "ti-table client-history-table", el("thead", undefined, head), el("tbody", undefined, ...recent.map((b) => bucketRow(b, showPoint, mixed))));
      // a tabela do histórico também exporta, com o cliente e a janela na origem
      const exportMenu = createDomTableExport(table, () => historyOrigin("tableExport.tables.clientHistory"), client);
      parts.push(el("div", "client-history-table-head", el("h4", undefined, t("clients.history.latest")), exportMenu), el("div", "ti-table-wrap", table));
    }
    root.replaceChildren(...parts);
  }
  bind(root, () => render());

  /** Origem das tabelas do histórico: cliente, janela e, no modo por sessão, o filtro. */
  function historyOrigin(table: "tableExport.tables.clientHistory" | "tableExport.tables.clientSessions"): ExportOrigin {
    const who = target ? whoOf(target) : "";
    const filters = [{ label: t(`clients.history.last.${hours}` as MessageKey), slug: `${hours}h` }];
    if (mode === "session" && pidFilter !== null) filters.push({ label: t("clients.history.view.session", { pid: String(pidFilter) }), slug: `pid-${pidFilter}` });
    if (mode === "session" && point) filters.push({ label: t("clients.history.view.onlyPoint", { time: hourLabel(point.start) }), slug: "ponto" });
    return { module: diagnosticsModule("clients"), table: t(table, { client: who }), filters };
  }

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
      parts.push(createInlineLoading("clients.history.loading"));
    } else if (!sessions.rows.length) {
      parts.push(el("p", "diag-empty client-history-empty", t("clients.history.view.sessionsEmpty")));
    } else {
      const origin: SampleOrigin = { host: target?.client === null, application: target?.application === null };
      const head = el(
        "tr",
        undefined,
        ...(["time", "colSession", ...(origin.host || origin.application ? (["colOrigin"] as const) : []), "colState", "colDuration", "colXact", "colLocks", "query"] as const).map((key) => {
          const text = key === "time" ? t("clients.history.col.time") : key === "query" ? t("clients.history.col.query") : t(`clients.history.view.${key}` as MessageKey);
          return el("th", ["colDuration", "colXact"].includes(key) ? "num" : undefined, text);
        }),
      );
      if (sessions.truncated) parts.push(el("p", "muted", t("clients.history.view.truncated", { count: formatNumber(sessions.rows.length) })));
      const table = el("table", "ti-table client-history-table client-session-table", el("thead", undefined, head), el("tbody", undefined, ...sessions.rows.map((row) => sampleRow(row, origin))));
      parts.push(el("div", "client-history-table-head", createDomTableExport(table, () => historyOrigin("tableExport.tables.clientSessions"), client)), el("div", "ti-table-wrap", table));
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
      ...(row.application !== null ? { application: row.application } : {}),
      ...(row.client !== null ? { client: row.client } : {}),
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

  /** Lê quem está no histórico gravado; falha aqui não impede abrir o histórico. */
  async function loadSeen(): Promise<void> {
    const res = await client.call("clients.history_clients", { id: deps.connectionId() });
    seen = res.ok ? res.result.clients : [];
    seenRead = res.ok;
    render();
  }

  const panel: HistoryPanel = {
    root,
    async pick() {
      target = null;
      data = null;
      sessions = null;
      seen = null;
      seenRead = false;
      root.hidden = false;
      render();
      root.scrollIntoView?.({ block: "nearest" });
      await loadSeen();
    },
    async open(row) {
      // só o que o painel usa: uma linha de Sessões traz muito mais campos
      row = { user: row.user, application: row.application, client: row.client };
      if (!seen) void loadSeen();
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
        ...(row.application !== null ? { application: row.application } : {}),
        ...(row.client !== null ? { client: row.client } : {}),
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
      seen = null;
      seenRead = false;
      root.hidden = true;
      root.replaceChildren();
    },
  };
  return panel;
}
