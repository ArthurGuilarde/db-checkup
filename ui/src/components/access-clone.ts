import type { BridgeClient, BridgeResult } from "../bridge/client";
import type { AccessRole, ClonePlan, InterventionPreview, CloneWarning, ConnectionRecord, Engine, InterventionParams } from "../bridge/commands";
import { t, type MessageKey } from "../i18n";
import { openDialog } from "./dialog";
import { el } from "./dom";
import { showExecution } from "./execution-panel";
import { createSqlBlock } from "./sql-block";
import { showToast } from "./toast";

/**
 * Clonar permissões: o destino fica com as mesmas permissões diretas da origem.
 * Lê o plano (`access.clone_plan`), mostra UMA prévia com todos os comandos e os avisos, pede UMA
 * confirmação e roda cada passo pelo `interventions.run` (modo seguro e histórico por passo), na
 * ordem do plano e sem diálogo por passo. O primeiro passo que falha para os seguintes.
 */

export interface CloneSubject {
  name: string;
  /** MySQL: host da conta; PostgreSQL: vazio. */
  host?: string;
}

export interface CloneDeps {
  connection: ConnectionRecord;
  subject: CloneSubject;
  engine: Engine;
  askPassword: (record: ConnectionRecord) => Promise<string | null>;
  host?: HTMLElement;
  /** Depois de rodar ao menos um passo: a tela relê as permissões e a lista de usuários. */
  onChange?: () => Promise<void> | void;
}

export interface CloneTarget {
  name: string;
  host: string;
  /** O que a lista mostra: `nome` no PostgreSQL, `usuário@host` no MySQL. */
  label: string;
  kind: "user" | "group";
}

/** Usuários e grupos da conexão que podem ser destino: todos menos a própria origem e os papéis de sistema. */
export function cloneTargets(roles: { users: AccessRole[]; groups: AccessRole[] }, subject: CloneSubject, engine: Engine): CloneTarget[] {
  const host = (r: AccessRole): string => (engine === "mysql" ? r.host : "");
  return [...roles.users, ...roles.groups]
    .filter((r) => !r.system && !(r.name === subject.name && host(r) === (engine === "mysql" ? (subject.host ?? "") : "")))
    .map((r) => ({
      name: r.name,
      host: host(r),
      label: engine === "mysql" ? `${r.name}@${r.host}` : r.name,
      kind: r.kind,
    }))
    .sort((a, b) => a.label.localeCompare(b.label));
}

/** O texto de um aviso do plano, no idioma da tela, com a contagem e os números de cada lado. */
export function warningText(warning: CloneWarning): string {
  const details = warning.details;
  const list = Array.isArray(details.privileges) ? details.privileges.map(String).join(", ") : "";
  return t(`accessMatrix.clone.warning.${warning.code}` as MessageKey, {
    count: String(warning.count),
    source: String(details.source ?? 0),
    target: String(details.target ?? 0),
    privileges: list,
  });
}

/** Todos os comandos do plano, na ordem, como um script que se copia inteiro. */
export function planSql(plan: ClonePlan): string {
  return plan.actions.map((a) => `${a.summary};`).join("\n");
}

/** Params da ação como o `interventions.run` recebe: listas de permissões viram texto com vírgula. */
export function stepParams(params: Record<string, unknown>): InterventionParams {
  return Object.fromEntries(Object.entries(params).map(([k, v]) => [k, Array.isArray(v) ? v.join(",") : (v as string | number)]));
}

function messageOf(error: { code: string; message: string }): string {
  const known = t(`interventions.errors.${error.code}` as MessageKey);
  return known === `interventions.errors.${error.code}` ? error.message : known;
}

/** Escolha do destino. Devolve o destino, ou null se cancelou (ou não há para quem clonar). */
async function askTarget(client: BridgeClient, deps: CloneDeps): Promise<CloneTarget | null> {
  const { connection, subject, engine } = deps;
  const res = await client.call("access.roles", { id: connection.id });
  if (!res.ok) {
    showToast(t("accessMatrix.clone.failed", { message: res.error.message }), { kind: "error", durationMs: 8000 });
    return null;
  }
  const targets = cloneTargets(res.result, subject, engine);
  const label = engine === "mysql" ? `${subject.name}@${subject.host ?? ""}` : subject.name;
  if (targets.length === 0) {
    await openDialog({
      title: t("accessMatrix.clone.title", { name: label }),
      body: t("accessMatrix.clone.noTargets"),
      confirm: "interventions.result.close",
      host: deps.host,
    });
    return null;
  }
  const select = el("select", "field-input am-clone-target");
  select.name = "am-clone-target";
  targets.forEach((target, i) => select.append(Object.assign(el("option", undefined, target.label), { value: String(i) })));
  const answer = await openDialog({
    title: t("accessMatrix.clone.title", { name: label }),
    body: t("accessMatrix.clone.body", { name: label }),
    content: el("div", "am-dialog", el("label", "field am-field", el("span", "field-label", t("accessMatrix.clone.targetLabel")), select)),
    confirm: "accessMatrix.clone.check",
    cancel: "interventions.cancel",
    host: deps.host,
  });
  if (answer === null) return null;
  return targets[Number(select.value)] ?? null;
}

/** O fluxo inteiro: destino, plano, prévia única, confirmação única e execução passo a passo. */
export async function cloneFlow(client: BridgeClient, deps: CloneDeps): Promise<void> {
  const { connection, subject, engine } = deps;
  const target = await askTarget(client, deps);
  if (!target) return;
  const mysql = engine === "mysql";
  const sourceLabel = mysql ? `${subject.name}@${subject.host ?? ""}` : subject.name;
  const targetLabel = target.label;
  const names = { source: sourceLabel, target: targetLabel };
  // ler o plano e conferir o modo seguro pode demorar: janela de andamento, minimizável
  const reading = showExecution(client, t("accessMatrix.clone.readingTitle", names), null, deps.host);
  let res: BridgeResult<ClonePlan>;
  let check: BridgeResult<InterventionPreview> | null = null;
  try {
    res = await client.call("access.clone_plan", {
      id: connection.id,
      source: subject.name,
      target: target.name,
      ...(mysql ? { source_host: subject.host ?? "", target_host: target.host } : {}),
    });
    // o modo seguro vale para a conexão toda: a prévia do primeiro passo diz se bloqueia
    const first = res.ok ? res.result.actions[0] : undefined;
    if (first) check = await client.call("interventions.preview", { id: connection.id, intervention: first.intervention, params: stepParams(first.params) });
  } catch (error) {
    reading.stop();
    throw error;
  }
  let next: Promise<void> = Promise.resolve();
  reading.finish(res.ok && (check === null || check.ok), () => {
    next = afterPlan(client, deps, target, names, res, check);
  });
  await next;
}

async function afterPlan(
  client: BridgeClient,
  deps: CloneDeps,
  target: CloneTarget,
  names: { source: string; target: string },
  res: BridgeResult<ClonePlan>,
  check: BridgeResult<InterventionPreview> | null,
): Promise<void> {
  const mysql = deps.engine === "mysql";
  if (!res.ok) {
    const reason = (res.error.details as { reason?: unknown } | undefined)?.reason;
    if (res.error.code === "protected_target" && typeof reason === "string" && ["connection_user", "superuser", "admin", "source_superuser", "source_admin"].includes(reason)) {
      // Destino protegido (usuário da conexão, root, ou admin de um lado só)
      await openDialog({
        title: t("accessMatrix.clone.protectedTitle"),
        body: t(`accessMatrix.clone.protected.${reason}` as MessageKey, { target: mysql ? `${target.name}@${target.host}` : target.name }),
        confirm: "interventions.result.close",
        host: deps.host,
      });
      return;
    }
    showToast(t("accessMatrix.clone.failed", { message: res.error.message }), { kind: "error", durationMs: 8000 });
    return;
  }
  const plan = res.result;
  const warnings = plan.warnings.map((w) => el("li", `am-clone-warning am-clone-warning-${w.code}`, warningText(w)));
  const warningBox = warnings.length ? [el("p", "field-label", t("accessMatrix.clone.warningsTitle")), el("ul", "am-clone-warnings", ...warnings)] : [];
  if (plan.actions.length === 0) {
    await openDialog({
      title: t("accessMatrix.clone.identicalTitle"),
      body: t("accessMatrix.clone.identical", names),
      content: warningBox.length ? el("div", "am-clone-preview", ...warningBox) : undefined,
      confirm: "interventions.result.close",
      host: deps.host,
    });
    return;
  }
  if (check) {
    if (!check.ok) {
      showToast(messageOf(check.error), { kind: "error", durationMs: 0 });
      return;
    }
    if (check.result.blocked) {
      await openDialog({
        title: t("interventions.blockedTitle", { name: check.result.connection.name }),
        body: t("interventions.blockedBody"),
        confirm: "interventions.blockedOk",
        host: deps.host,
      });
      return;
    }
  }
  const sql = createSqlBlock({ sql: planSql(plan), expanded: true, className: "intervention-sql am-clone-sql" });
  const counts = plan.counts;
  const confirmed = await openDialog({
    title: t("accessMatrix.clone.previewTitle", names),
    body: t("accessMatrix.clone.previewBody", names),
    content: el(
      "div",
      "am-clone-preview",
      el("p", "am-clone-summary", t("accessMatrix.clone.summary", { grant: String(counts.grant), revoke: String(counts.revoke), join: String(counts.join), leave: String(counts.leave) })),
      ...warningBox,
      el("p", "field-label", t("accessMatrix.clone.sqlTitle")),
      sql.root,
    ),
    confirm: "accessMatrix.clone.apply",
    cancel: "interventions.cancel",
    danger: true,
    host: deps.host,
  });
  if (confirmed === null) return;
  await runPlan(client, deps, plan, names);
}

async function runPlan(client: BridgeClient, deps: CloneDeps, plan: ClonePlan, names: { source: string; target: string }): Promise<void> {
  const total = plan.actions.length;
  // a janela de executando de todo o app, com o passo, o comando e a barra; minimizável
  const panel = showExecution(client, t("accessMatrix.clone.runningTitle", names), null, deps.host);
  let ran = 0;
  let failure: { step: number; sql: string; message: string } | null = null;
  let password: string | null = null;
  try {
    for (const [index, action] of plan.actions.entries()) {
      panel.setStep(index + 1, total, action.summary);
      const args = { id: deps.connection.id, intervention: action.intervention, params: stepParams(action.params), confirmed: true };
      let out = await client.call("interventions.run", args);
      if (!out.ok && out.error.code === "password_required") {
        password = password ?? (await deps.askPassword(deps.connection));
        if (password === null) {
          failure = { step: index + 1, sql: action.summary, message: t("connections.error.password_required") };
          break;
        }
        out = await client.call("interventions.run", { ...args, password });
      }
      if (!out.ok) {
        failure = { step: index + 1, sql: action.summary, message: messageOf(out.error) };
        break;
      }
      ran += 1;
    }
  } catch (error) {
    panel.stop();
    throw error;
  }
  const body = failure
    ? t("accessMatrix.clone.resultFailed", { n: String(ran), total: String(total), step: String(failure.step), message: failure.message })
    : t("accessMatrix.clone.resultOk", { n: String(ran), ...names });
  showToast(body, { kind: failure ? "error" : "success", durationMs: failure ? 0 : 5000 });
  const failed = failure;
  let result: Promise<unknown> = Promise.resolve();
  panel.finish(failed === null, () => {
    result = openDialog({
      title: t("accessMatrix.clone.resultTitle", names),
      body,
      content: failed
        ? el("div", "am-clone-result", el("p", "field-label", t("accessMatrix.clone.failedCommand")), createSqlBlock({ sql: failed.sql, expanded: true, className: "intervention-sql" }).root)
        : undefined,
      confirm: "interventions.result.close",
      host: deps.host,
    });
  });
  if (ran > 0) await deps.onChange?.();
  await result;
}
