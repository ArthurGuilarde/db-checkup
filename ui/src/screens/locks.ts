import { CircleCheck, Lock, RefreshCw } from "lucide";
import type { BridgeClient } from "../bridge/client";
import type { ConnectionRecord, DiagnosticsResult, Finding } from "../bridge/commands";
import { el } from "../components/dom";
import { createFinding } from "../components/finding";
import { icon } from "../components/icons";
import { sessionActions } from "../components/session-actions";
import { fillTemplate, techName } from "../components/tech";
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
  const pending = [...rootEdges, ...[...edges].sort((a, b) => wait(b) - wait(a))];
  for (const f of pending) {
    const pid = f.values.blocking_pid ?? "";
    if (visited.has(pid)) continue;
    roots.push(grow(blocker(f), null));
  }
  const longest = (node: LockNode): number =>
    Math.max(node.finding ? wait(node.finding) : 0, ...node.children.map(longest));
  return roots.sort((a, b) => longest(b) - longest(a));
}

function sessionLine(session: LockSession, role: "blocker" | "blocked"): HTMLElement {
  const line = el("div", `lock-session lock-${role}`);
  bind(line, (node) => {
    const key = role === "blocker" ? "locks.blocker" : "locks.blocked";
    node.replaceChildren(
      el("span", "lock-role", icon(Lock), t(key)),
      fillTemplate(t("locks.session"), {
        pid: techName(session.pid),
        user: techName(session.user),
        app: techName(session.app),
      }),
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
  return el("pre", "finding-sql lock-query", techName(query));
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
}

export interface LocksView {
  root: HTMLElement;
  refresh(): Promise<DiagnosticsResult | null>;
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
  const root = el(
    "div",
    "lock-view",
    el("div", "ti-header lock-header", refreshButton, readAt, el("span", "spacer"), auto, autoInterval),
    bindText(el("p", "muted lock-intro"), "locks.intro"),
    status,
    output,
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
    if (tree.length) {
      const waiting = new Set(result.findings.map((f) => f.values.blocked_pid)).size;
      const summary = bind(el("p", "lock-summary"), (node) => {
        node.textContent = t("locks.summary", { blocked: String(waiting), chains: String(tree.length) });
      });
      const actions: BlockerActions = (pid) => sessionActions(client, actionDeps, pid);
      parts.push(summary, el("ul", "lock-tree", ...tree.map((node) => renderNode(node, actions))));
    } else if (!result.errors.length) {
      parts.push(
        result.rules_run
          ? el("p", "diag-empty lock-none", icon(CircleCheck), bindText(el("span"), "locks.none"))
          : bindText(el("p", "diag-empty"), "diagnostics.noRules"),
      );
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
      bindText(refreshLabel, "locks.refreshing");
      const result = await load();
      busy = false;
      refreshButton.disabled = false;
      bindText(refreshLabel, "locks.refresh");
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
      autoToggle.checked = seconds !== null;
      if (seconds === null) return;
      autoInterval.value = String(seconds);
      timer = setInterval(() => {
        // tela fechada: para sozinho
        if (!root.isConnected) {
          view.stop();
          return;
        }
        void view.refresh();
      }, seconds * 1000);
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
  return view;
}
