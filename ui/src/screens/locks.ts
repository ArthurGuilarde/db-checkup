import { CircleCheck, Lock, RefreshCw } from "lucide";
import type { BridgeClient } from "../bridge/client";
import type { ConnectionRecord, DiagnosticsResult, Finding } from "../bridge/commands";
import type { InspectionItem } from "../components/inspection";
import { el } from "../components/dom";
import { createLoadingArea, withLoadingArea } from "../components/loading";
import { createSqlBlock } from "../components/sql-block";
import { createDataGrid, type GridColumn } from "../components/data-grid";
import { diagnosticsModule } from "../components/table-export";
import { createFinding, severityBadge } from "../components/finding";
import type { BackgroundTasks } from "../components/background";
import { icon } from "../components/icons";
import { sessionActions } from "../components/session-actions";
import { fillTemplate, isBlankValue, techName } from "../components/tech";
import { bind, bindAttr, bindText, t } from "../i18n";
import { renderError } from "./connections";
import { ruleErrorItem } from "./rule-errors";
import { formatDateTime } from "./tables-indexes";

/** Intervalos da atualização automática, em segundos (curtos: bloqueio muda rápido). */
export const AUTO_INTERVALS = [5, 10, 30] as const;

export interface LockSession {
  pid: string;
  user: string;
  app: string;
  query: string;
  state?: string;
  seconds?: string;
}

/** Sessão que bloqueia outras, com quem ela bloqueia (e quem estes bloqueiam, em cadeia). */
export interface LockNode {
  session: LockSession;
  /** Achado da espera desta sessão pela de cima (nulo na raiz). */
  finding: Finding | null;
  children: LockNode[];
}

function blocker(f: Finding): LockSession {
  const v = f.values;
  return {
    pid: v.blocking_pid ?? "?",
    user: v.blocking_user ?? "—",
    app: v.blocking_app ?? "—",
    query: v.blocking_query ?? "",
    state: v.blocking_state,
    seconds: v.blocking_seconds,
  };
}

function blocked(f: Finding): LockSession {
  const v = f.values;
  return { pid: v.blocked_pid ?? "?", user: v.blocked_user ?? "—", app: v.blocked_app ?? "—", query: v.blocked_query ?? "" };
}

/**
 * Monta as cadeias de bloqueio a partir dos achados (um por par bloqueadora → bloqueada).
 * Raízes são bloqueadoras que não esperam ninguém; num ciclo (deadlock), a de maior espera vira raiz.
 */
export function buildLockTree(findings: Finding[]): LockNode[] {
  const edges = findings.filter((f) => f.area === "locks" && f.values.blocking_pid && f.values.blocked_pid);
  const byBlocker = new Map<string, Finding[]>();
  const blockedPids = new Set<string>();
  for (const f of edges) {
    const pid = f.values.blocking_pid ?? "";
    byBlocker.set(pid, [...(byBlocker.get(pid) ?? []), f]);
    blockedPids.add(f.values.blocked_pid ?? "");
  }
  const wait = (f: Finding): number => Number(f.values.wait_seconds ?? 0);
  const visited = new Set<string>();
  const grow = (session: LockSession, finding: Finding | null): LockNode => {
    visited.add(session.pid);
    const children = (byBlocker.get(session.pid) ?? [])
      .filter((f) => !visited.has(f.values.blocked_pid ?? ""))
      .sort((a, b) => wait(b) - wait(a))
      .map((f) => grow(blocked(f), f));
    return { session, finding, children };
  };
  const roots: LockNode[] = [];
  const rootEdges = edges.filter((f) => !blockedPids.has(f.values.blocking_pid ?? ""));
  // ciclos: nenhuma bloqueadora livre; começa pela espera mais longa
  const pending = [...rootEdges, ...edges.toSorted((a, b) => wait(b) - wait(a))];
  for (const f of pending) {
    const pid = f.values.blocking_pid ?? "";
    if (visited.has(pid)) continue;
    roots.push(grow(blocker(f), null));
  }
  const longest = (node: LockNode): number =>
    Math.max(node.finding ? wait(node.finding) : 0, ...node.children.map(longest));
  return roots.sort((a, b) => longest(b) - longest(a));
}

/** Transação aberta que segura locks, com ou sem gente esperando por ela. */
export function lockHolders(findings: Finding[]): Finding[] {
  return findings
    .filter((f) => f.area === "locks" && f.values.holder_pid !== undefined)
    .sort((a, b) => Number(b.values.rows_locked ?? b.values.locks_held ?? 0) - Number(a.values.rows_locked ?? a.values.locks_held ?? 0));
}

function holdersSection(
  findings: Finding[],
  actions?: BlockerActions,
  inspect?: LocksDeps["inspect"],
): HTMLElement | null {
  const holders = lockHolders(findings);
  if (!holders.length) return null;
  const mysql = holders.some((f) => f.values.rows_locked !== undefined);
  const isRolling = (f: Finding): boolean => (f.values.holder_state ?? "").toUpperCase() === "ROLLING BACK";
  const columns: GridColumn<Finding>[] = [
    {
      key: "session",
      label: "locks.colSession",
      value: (f) => Number(f.values.holder_pid) || 0,
      render: (f) => el("span", "cell-badge", severityBadge(f.severity), techName(f.values.holder_pid ?? "?")),
    },
    { key: "user", label: "locks.colUser", value: (f) => f.values.holder_user ?? "—" },
    { key: "app", label: "locks.colApp", value: (f) => f.values.holder_app ?? "—" },
    {
      key: "state",
      label: "locks.colState",
      value: (f) => f.values.holder_state ?? "—",
      render: (f) => el("span", isRolling(f) ? "holder-state-rolling" : undefined, f.values.holder_state ?? "—"),
    },
    {
      key: "age",
      label: "locks.colAge",
      numeric: true,
      value: (f) => Number(f.values.xact_seconds ?? 0),
      render: (f) => t("locks.ageSeconds", { seconds: f.values.xact_seconds ?? "0" }),
    },
    {
      key: "locked",
      label: mysql ? "locks.colRows" : "locks.colLocks",
      numeric: true,
      value: (f) => Number(f.values.rows_locked ?? f.values.locks_held ?? 0),
      render: (f) => f.values.rows_locked ?? f.values.locks_held ?? "—",
    },
    { key: "tables", label: "locks.colTables", value: (f) => f.values.tables_locked ?? "—" },
    { key: "waiters", label: "locks.colWaiters", numeric: true, value: (f) => Number(f.values.waiters ?? 0), render: (f) => String(Number(f.values.waiters ?? 0)) },
    {
      key: "query",
      label: "locks.colLastQuery",
      value: (f) => f.values.holder_query ?? "",
      hint: (f) => f.values.holder_query || null,
      render: (f) => {
        const query = f.values.holder_query ?? "";
        const cell = el("span", "holder-query", techName(query.split("\n")[0]?.slice(0, 90) ?? ""));
        return cell;
      },
    },
    {
      key: "actions",
      label: "locks.colActions",
      value: (f) => Number(Number(f.values.waiters ?? 0) > 0),
      render: (f) => {
        const v = f.values;
        const last = el("span", "holder-actions");
        if (Number(v.waiters ?? 0) > 0) {
          const link = bindText(el("button", "btn btn-small"), "locks.seeWaiters");
          link.type = "button";
          link.dataset.action = "see-waiters";
          link.addEventListener("click", () => {
            const node = document.querySelector(`.lock-node[data-pid="${v.holder_pid}"]`);
            node?.scrollIntoView({ block: "center" });
          });
          last.append(link);
        }
        if (isRolling(f)) {
          last.append(bindText(el("span", "muted holder-rolling"), "locks.rollingBack"));
        } else if (actions && /^\d+$/.test(v.holder_pid ?? "")) {
          last.append(actions(Number(v.holder_pid)));
        }
        return last;
      },
    },
  ];
  // Clicar na linha abre os detalhes da transação e a ação de encerrar na Inspeção
  const grid = createDataGrid<Finding>({
    id: "lock-holders",
    // Exportar na barra da grade, com módulo e tabela no arquivo
    exportOrigin: () => ({ module: diagnosticsModule("locks"), table: t("tableExport.tables.lockHolders") }),
    columns,
    rowKey: (f) => f.values.holder_pid ?? "",
    rowAttrs: (f) => ({ pid: f.values.holder_pid ?? "" }),
    tableAttrs: { kind: "holders" },
    onSelect(found) {
      if (!found) {
        inspect?.(null);
        return;
      }
      const v = found.values;
      const rolling = isRolling(found);
      inspect?.(() => ({
        kind: "holder",
        title: `${t("locks.colSession")} ${v.holder_pid} · ${v.holder_user ?? "—"}`,
        fields: [
          { label: t("locks.colApp"), value: v.holder_app ?? "—" },
          { label: t("locks.colState"), value: v.holder_state ?? "—" },
          { label: t("locks.colAge"), value: t("locks.ageSeconds", { seconds: v.xact_seconds ?? "0" }) },
          { label: t(v.rows_locked !== undefined ? "locks.colRows" : "locks.colLocks"), value: v.rows_locked ?? v.locks_held ?? "—" },
          { label: t("locks.colTables"), value: v.tables_locked ?? "—" },
          { label: t("locks.colWaiters"), value: v.waiters ?? "0" },
        ],
        query: v.holder_query ? { label: t("locks.colLastQuery"), sql: v.holder_query } : undefined,
        findings: [found],
        actions: !rolling && actions && /^\d+$/.test(v.holder_pid ?? "") ? actions(Number(v.holder_pid)) : null,
      }));
    },
  });
  grid.setRows(holders);
  return el(
    "section",
    "lock-holders",
    bindText(el("h3"), "locks.holdersTitle"),
    bindText(el("p", "muted"), "locks.holdersIntro"),
    grid.root,
  );
}

function sessionLine(session: LockSession, role: "blocker" | "blocked"): HTMLElement {
  const line = el("div", `lock-session lock-${role}`);
  bind(line, (node) => {
    const key = role === "blocker" ? "locks.blocker" : "locks.blocked";
    node.replaceChildren(
      el("span", "lock-role", icon(Lock), t(key)),
      // Usuário ou programa vazio não deixa "· —" solto na linha
      fillTemplate(t("locks.session"), { pid: techName(session.pid) }),
      ...[session.user, session.app].filter((v) => !isBlankValue(v)).flatMap((v) => [" · ", techName(v)]),
    );
    if (role === "blocker" && session.state) {
      node.append(
        " · ",
        fillTemplate(t("locks.blockerState", { seconds: session.seconds ?? "0" }), { state: techName(session.state) }),
      );
    }
  });
  return line;
}

function queryBlock(query: string): HTMLElement | null {
  if (!query) return null;
  return createSqlBlock({ sql: query, className: "finding-sql lock-query" }).root;
}

/** Ações de uma sessão bloqueadora; nula quando o pid não é um número. */
export type BlockerActions = (pid: number) => HTMLElement;

function renderNode(node: LockNode, actions?: BlockerActions): HTMLElement {
  const parts: (HTMLElement | null)[] = [];
  if (node.finding) {
    const v = node.finding.values;
    const wait = el("div", "lock-wait");
    bind(wait, (target) => {
      target.replaceChildren(
        fillTemplate(t("locks.waiting", { seconds: v.wait_seconds ?? "0" }), {
          object: techName(v.locked_object ?? "—"),
          mode: techName(v.lock_mode ?? "—"),
        }),
      );
    });
    parts.push(sessionLine(node.session, "blocked"), wait, queryBlock(node.session.query), createFinding(node.finding));
  } else {
    parts.push(sessionLine(node.session, "blocker"), queryBlock(node.session.query));
  }
  // quem bloqueia outras (a raiz ou o meio de uma cadeia) ganha Cancelar consulta e Encerrar sessão
  if (actions && node.children.length && /^\d+$/.test(node.session.pid)) {
    const bar = el("div", "lock-actions", actions(Number(node.session.pid)));
    parts.splice(1, 0, bar);
  }
  const children = node.children.map((child) => renderNode(child, actions));
  const item = el(
    "li",
    node.finding ? "lock-node lock-node-blocked" : "lock-node lock-node-root",
    ...parts.filter((p): p is HTMLElement => p !== null),
  );
  item.dataset.pid = node.session.pid;
  if (children.length) item.append(el("ul", "lock-children", ...children));
  return item;
}

export interface LocksDeps {
  connectionId: () => number;
  connection: (id: number) => ConnectionRecord | undefined;
  askPassword: (record: ConnectionRecord) => Promise<string | null>;
  now?: () => Date;
  /** Mostra o item selecionado na Inspeção; null limpa. */
  inspect?: (build: (() => InspectionItem) | null) => void;
  /** Lista de leituras em segundo plano: a atualização automática se registra aqui. */
  background?: BackgroundTasks;
}

export interface LocksView {
  root: HTMLElement;
  /** `auto`: leitura da atualização automática, sem o indicador de carregamento. */
  refresh(options?: { auto?: boolean }): Promise<DiagnosticsResult | null>;
  /** Liga ou desliga a atualização automática (segundos; null desliga). */
  setAuto(seconds: number | null): void;
  /** Para a atualização automática (ao sair da aba ou da tela). */
  stop(): void;
  reset(): void;
  result(): DiagnosticsResult | null;
}

/** Tela de bloqueios: cadeia de quem bloqueia quem, há quanto tempo e em qual objeto. */
export function createLocksView(client: BridgeClient, deps: LocksDeps): LocksView {
  const now = deps.now ?? (() => new Date());
  let current: DiagnosticsResult | null = null;
  let timer: ReturnType<typeof setInterval> | null = null;
  let taskKey: string | null = null;
  let busy = false;
  let readTime: Date | null = null;
  // senha digitada nesta tela, só em memória, para a atualização automática não pedir de novo
  const typed = new Map<number, string>();
  const actionDeps = { ...deps, onDone: () => void view.refresh() };

  const refreshLabel = bindText(el("span"), "locks.refresh");
  const refreshButton = el("button", "btn btn-primary", icon(RefreshCw), refreshLabel);
  refreshButton.type = "button";
  refreshButton.dataset.action = "refresh-locks";
  refreshButton.addEventListener("click", () => void view.refresh());

  const autoToggle = el("input");
  autoToggle.type = "checkbox";
  autoToggle.name = "auto-refresh";
  const autoInterval = el("select", "field-input lock-interval");
  autoInterval.name = "auto-interval";
  bindAttr(autoInterval, "aria-label", "locks.interval");
  for (const seconds of AUTO_INTERVALS) {
    const option = bind(el("option"), (node) => {
      node.textContent = t("locks.everySeconds", { seconds: String(seconds) });
    });
    option.value = String(seconds);
    autoInterval.append(option);
  }
  const applyAuto = (): void => view.setAuto(autoToggle.checked ? Number(autoInterval.value) : null);
  autoToggle.addEventListener("change", applyAuto);
  autoInterval.addEventListener("change", () => {
    if (autoToggle.checked) applyAuto();
  });
  const auto = el(
    "label",
    "check lock-auto",
    autoToggle,
    bindText(el("span"), "locks.auto"),
  );

  const readAt = bind(el("span", "ti-read-at muted"), (node) => {
    node.textContent = readTime ? t("tablesIndexes.readAt", { time: formatDateTime(readTime.toISOString()) }) : "";
  });
  const status = el("div", "conn-status");
  status.hidden = true;
  const output = el("div", "lock-output");
  const loading = createLoadingArea({ timeoutMs: 120_000, onRetry: () => void view.refresh() });
  loading.content.append(output);
  const root = el(
    "div",
    "lock-view",
    el("div", "ti-header lock-header", refreshButton, readAt, el("span", "spacer"), auto, autoInterval),
    bindText(el("p", "muted lock-intro"), "locks.intro"),
    status,
    loading.root,
  );

  function render(result: DiagnosticsResult, at: Date): void {
    const parts: HTMLElement[] = [];
    if (result.errors.length) {
      parts.push(
        el(
          "section",
          "diag-errors",
          bindText(el("h3"), "diagnostics.errorsTitle"),
          el("ul", undefined, ...result.errors.map(ruleErrorItem)),
        ),
      );
    }
    const tree = buildLockTree(result.findings);
    const holders = holdersSection(result.findings, (pid) => sessionActions(client, actionDeps, pid), deps.inspect);
    if (tree.length) {
      const waiting = new Set(result.findings.map((f) => f.values.blocked_pid)).size;
      const summary = bind(el("p", "lock-summary"), (node) => {
        node.textContent = t("locks.summary", { blocked: String(waiting), chains: String(tree.length) });
      });
      const actions: BlockerActions = (pid) => sessionActions(client, actionDeps, pid);
      parts.push(summary, el("ul", "lock-tree", ...tree.map((node) => renderNode(node, actions))));
    }
    if (holders) parts.push(holders);
    if (!tree.length && !holders && !result.errors.length) {
      parts.push(
        result.rules_run
          ? el("p", "diag-empty lock-none", icon(CircleCheck), bindText(el("span"), "locks.none"))
          : bindText(el("p", "diag-empty"), "diagnostics.noRules"),
      );
    } else if (!tree.length && !holders && result.rules_run > result.errors.length) {
      // uma regra falhou, mas as outras rodaram; diz o que elas viram sem prometer "tudo limpo"
      parts.push(el("p", "diag-empty lock-partial", bindText(el("span"), "locks.nonePartial")));
    }
    output.replaceChildren(...parts);
    readTime = at;
    readAt.textContent = t("tablesIndexes.readAt", { time: formatDateTime(at.toISOString()) });
  }

  async function load(): Promise<DiagnosticsResult | null> {
    const id = deps.connectionId();
    const saved = typed.get(id);
    let res = await client.call("diagnostics.run", saved ? { id, area: "locks", password: saved } : { id, area: "locks" });
    if (!res.ok && res.error.code === "password_required") {
      view.setAuto(null);
      const record = deps.connection(id);
      const password = record ? await deps.askPassword(record) : null;
      if (password === null) return null;
      typed.set(id, password);
      res = await client.call("diagnostics.run", { id, area: "locks", password });
    }
    if (!res.ok) {
      renderError(status, res.error);
      return null;
    }
    return res.result;
  }

  const view: LocksView = {
    root,
    result: () => current,
    async refresh() {
      if (busy) return current;
      busy = true;
      refreshButton.disabled = true;
      const result = await load();
      busy = false;
      refreshButton.disabled = false;
      if (result) {
        status.hidden = true;
        current = result;
        render(result, now());
      } else {
        view.setAuto(null);
      }
      return result;
    },
    setAuto(seconds) {
      if (timer !== null) clearInterval(timer);
      timer = null;
      if (taskKey !== null) deps.background?.unregister(taskKey);
      taskKey = null;
      autoToggle.checked = seconds !== null;
      if (seconds === null) return;
      autoInterval.value = String(seconds);
      // Segue rodando com a tela fechada: só para ao pausar, trocar de conexão ou o erro
      timer = setInterval(() => void view.refresh({ auto: true }), seconds * 1000);
      const id = deps.connectionId();
      taskKey = `locks:${id}`;
      deps.background?.register({
        key: taskKey,
        connectionId: id,
        label: t("background.locks"),
        connectionName: deps.connection(id)?.name ?? String(id),
        intervalSeconds: seconds,
        pause: () => view.setAuto(null),
      });
    },
    stop() {
      view.setAuto(null);
    },
    reset() {
      view.stop();
      current = null;
      output.replaceChildren();
      status.hidden = true;
      readTime = null;
      readAt.textContent = "";
    },
  };
  view.refresh = withLoadingArea(loading, view.refresh, () => t("locks.loadingStep"), (options) => options?.auto === true);
  return view;
}
