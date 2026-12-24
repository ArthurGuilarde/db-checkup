/** Implantação guiada da auditoria: o plano, a aplicação confirmada e o passo a passo. */
import { ClipboardList, Play } from "lucide";
import type { BridgeClient } from "../bridge/client";
import type { AuditReadinessResult, AuditRolloutItem, AuditRolloutResult, ConnectionRecord, FindingRun } from "../bridge/commands";
import { bindText, t } from "../i18n";
import { openDialog } from "./dialog";
import { el } from "./dom";
import { runExecution } from "./execution-panel";
import { commandList, errorText } from "./finding-actions";
import { icon } from "./icons";
import { showToast } from "./toast";
import { blockReason, gateControl } from "./privileges";

export interface AuditRolloutDeps {
  connectionId: () => number;
  connection: (id: number) => ConnectionRecord | undefined;
  askPassword: (record: ConnectionRecord) => Promise<string | null>;
  /** Senha já digitada nesta tela, se houver. */
  password: () => string | undefined;
  /** Depois de aplicar algo: a tela reavalia a prontidão. */
  onApplied: () => void;
  host?: HTMLElement;
}

export interface AuditRollout {
  root: HTMLElement;
  /** Define a prontidão de onde o plano sai (null limpa). */
  setReadiness(result: AuditReadinessResult | null): void;
  plan(): AuditRolloutResult | null;
  generate(): Promise<AuditRolloutResult | null>;
  /** Pede confirmação e aplica os itens, na ordem; devolve quantos rodaram com sucesso. */
  apply(items: AuditRolloutItem[]): Promise<number>;
}

export function createAuditRollout(client: BridgeClient, deps: AuditRolloutDeps): AuditRollout {
  let readiness: AuditReadinessResult | null = null;
  let current: AuditRolloutResult | null = null;
  let busy = false;

  const generateButton = el("button", "btn", icon(ClipboardList), bindText(el("span"), "audit.rollout.generate"));
  generateButton.type = "button";
  generateButton.dataset.action = "rollout-generate";
  generateButton.disabled = true;
  generateButton.addEventListener("click", () => void api.generate());
  const body = el("div", "audit-rollout-plan");
  const root = el(
    "section",
    "card audit-rollout",
    bindText(el("h3"), "audit.rollout.title"),
    bindText(el("p", "muted"), "audit.rollout.intro"),
    el("div", "audit-rollout-bar", generateButton),
    body,
  );
  root.hidden = true;

  function itemCard(item: AuditRolloutItem, plan: AuditRolloutResult): HTMLElement {
    const card = el("article", `audit-rollout-item audit-rollout-${item.kind}`, el("h4", undefined, item.title), el("p", "muted", item.description));
    card.dataset.item = item.id;
    if (item.kind === "apply") {
      card.append(commandList(item.statements));
      const run = el("button", "btn btn-primary", icon(Play), el("span", undefined, t("audit.rollout.apply")));
      run.type = "button";
      run.dataset.action = "rollout-apply";
      run.disabled = plan.safe_mode;
      run.title = plan.safe_mode ? t("audit.rollout.blockedHint") : "";
      gateControl(run, deps.connectionId, (id) => blockReason(id, "audit.rollout"));
      run.addEventListener("click", () => void api.apply([item]));
      card.append(run);
    } else {
      card.append(el("p", "audit-rollout-manual-note", t("audit.rollout.manualNote")));
      card.append(el("ol", "audit-rollout-steps", ...item.steps.map((s) => el("li", undefined, s))));
    }
    return card;
  }

  function render(): void {
    if (!current) {
      body.replaceChildren();
      return;
    }
    if (current.items.length === 0) {
      body.replaceChildren(bindText(el("p", "audit-nothing"), "audit.rollout.nothing"));
      return;
    }
    const plan = current;
    const applicable = plan.items.filter((i) => i.kind === "apply");
    const parts: HTMLElement[] = [];
    if (plan.safe_mode && applicable.length) parts.push(bindText(el("p", "audit-rollout-safe"), "audit.rollout.safeMode"));
    if (applicable.length > 1) {
      const all = el("button", "btn btn-primary", icon(Play), el("span", undefined, t("audit.rollout.applyAll", { count: String(applicable.length) })));
      all.type = "button";
      all.dataset.action = "rollout-apply-all";
      all.disabled = plan.safe_mode;
      gateControl(all, deps.connectionId, (id) => blockReason(id, "audit.rollout"));
      all.addEventListener("click", () => void api.apply(applicable));
      parts.push(el("div", "audit-rollout-bar", all));
    }
    body.replaceChildren(...parts, ...plan.items.map((i) => itemCard(i, plan)));
  }

  async function blocked(name: string): Promise<void> {
    await openDialog({
      title: t("interventions.blockedTitle", { name }),
      body: t("interventions.blockedBody"),
      confirm: "interventions.blockedOk",
      host: deps.host,
    });
  }

  const api: AuditRollout = {
    root,
    setReadiness(result) {
      readiness = result;
      current = null;
      generateButton.disabled = result === null;
      root.hidden = result === null;
      render();
    },
    plan: () => current,
    async generate() {
      const id = deps.connectionId();
      const record = deps.connection(id);
      if (!readiness || !record || busy) return null;
      busy = true;
      generateButton.disabled = true;
      try {
        let password = deps.password();
        const args = () => ({ id, result: readiness as AuditReadinessResult, ...(password === undefined ? {} : { password }) });
        let res = await client.call("audit.rollout_plan", args());
        if (!res.ok && res.error.code === "password_required") {
          const asked = await deps.askPassword(record);
          if (asked === null) return null;
          password = asked;
          res = await client.call("audit.rollout_plan", args());
        }
        if (!res.ok) {
          showToast(t("audit.rollout.planFailed", { message: errorText(res.error) }), { kind: "error", durationMs: 8000 });
          return null;
        }
        current = res.result;
        render();
        return res.result;
      } finally {
        busy = false;
        generateButton.disabled = readiness === null;
      }
    },
    async apply(items) {
      const id = deps.connectionId();
      const record = deps.connection(id);
      if (!record || items.length === 0 || busy) return 0;
      const name = record.name;
      if (current ? current.safe_mode : record.safe_mode) {
        await blocked(name);
        return 0;
      }
      const answer = await openDialog({
        title: t("audit.rollout.confirmTitle", { name }),
        body: "",
        content: el(
          "div",
          undefined,
          el("p", "field-label", t("interventions.command")),
          commandList(items.flatMap((i) => i.statements)),
          el("p", "intervention-logged", t("findingRun.writeNote")),
        ),
        confirm: "findingRun.run",
        cancel: "findingRun.cancel",
        danger: true,
        host: deps.host,
      });
      if (answer === null) return 0;
      busy = true;
      minimizedRun = false;
      let done = 0;
      let failure: string | null = null;
      try {
        for (const item of items) {
          const run = await runItem(id, record, item);
          if (typeof run === "string") {
            failure = `${item.title}: ${run}`;
            break;
          }
          if (run === null) break;
          if (run.results.some((r) => r.error)) {
            failure = `${item.title}: ${run.results.find((r) => r.error)?.error?.detail ?? ""}`;
            break;
          }
          done += 1;
        }
      } finally {
        busy = false;
      }
      if (failure !== null) {
        showToast(t("audit.rollout.failed", { done: String(done), message: failure }), { kind: "error", durationMs: 0 });
      } else if (done > 0) {
        showToast(t("audit.rollout.done", { count: String(done) }), { kind: "success", durationMs: 8000 });
      }
      if (done > 0) deps.onApplied();
      return done;
    },
  };

  let minimizedRun = false;

  /** Roda um item: FindingRun, `null` se desistiu da senha, ou o texto do erro. */
  async function runItem(id: number, record: ConnectionRecord, item: AuditRolloutItem): Promise<FindingRun | string | null> {
    const args = { id, statements: item.statements, rule_id: `audit.rollout:${item.id}`, confirmed: true };
    const title = t("findingRun.executing", { name: record.name });
    let password = deps.password();
    // minimizou um passo: os próximos já começam na bandeja
    const call = async (): Promise<Awaited<ReturnType<typeof client.call<"findings.run">>>> => {
      const run = await runExecution(
        client,
        title,
        (run_id) => client.call("findings.run", { ...args, ...(password === undefined ? {} : { password }), run_id }),
        deps.host,
        { startMinimized: minimizedRun, stoppable: record.engine === "mysql" },
      );
      minimizedRun = run.minimized;
      run.dismiss();
      return run.value;
    };
    let res = await call();
    if (!res.ok && res.error.code === "password_required") {
      const asked = await deps.askPassword(record);
      if (asked === null) return null;
      password = asked;
      res = await call();
    }
    return res.ok ? res.result : errorText(res.error);
  }

  return api;
}
