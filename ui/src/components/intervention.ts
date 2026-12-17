import type { BridgeClient, BridgeError } from "../bridge/client";
import type {
  ConnectionRecord,
  InterventionFailure,
  InterventionParams,
  InterventionPreview,
  InterventionRun,
  InterventionStep,
  SettingChange,
} from "../bridge/commands";
import { getLanguage, t, type MessageKey } from "../i18n";
import { openDialog } from "./dialog";
import { withExecution } from "./execution-panel";
import { el } from "./dom";
import { formatLimitText } from "./limit-format";
import { maintenanceReport } from "./maintenance-report";
import { techName } from "./tech";
import { showToast } from "./toast";

export interface InterventionDeps {
  /** Pede a senha quando ela não está no cofre; `null` = cancelou. */
  askPassword: (record: ConnectionRecord) => Promise<string | null>;
  host?: HTMLElement;
  /** Conteúdo a mais no diálogo de confirmação (ex.: o comando para recriar o índice). */
  extra?: () => HTMLElement;
}

export type InterventionOutcome = "done" | "cancelled" | "blocked" | "failed";

function errorText(error: BridgeError): string {
  for (const key of [`interventions.errors.${error.code}`, `connections.error.${error.code}`] as MessageKey[]) {
    const known = t(key);
    if (known !== key) return known;
  }
  return error.message;
}

/** O que o diálogo de confirmação mostra: descrição, efeito esperado e o comando exato. */
export function interventionDetails(preview: InterventionPreview): HTMLElement {
  const lang = getLanguage();
  const info = preview.intervention;
  const command = el("pre", "intervention-sql", techName(preview.sql));
  command.dataset.sql = preview.sql;
  const applies = info.applies
    ? [el("p", "field-label", t("interventions.applies")), el("p", "intervention-applies", info.applies[lang])]
    : [];
  return el(
    "div",
    "intervention-details",
    el("p", undefined, info.description[lang]),
    el("p", "field-label", t("interventions.effect")),
    el("p", "intervention-effect", info.effect[lang]),
    ...applies,
    el("p", "field-label", t("interventions.command")),
    command,
    el("p", "intervention-logged", t("interventions.logged")),
  );
}

/**
 * Fluxo de toda intervenção: mostra o comando exato; com o modo seguro ligado só explica
 * como desligar; senão roda depois da confirmação explícita e avisa o resultado (que fica no
 * registro local).
 */
export async function runIntervention(
  client: BridgeClient,
  connectionId: number,
  interventionId: string,
  params: InterventionParams,
  deps: InterventionDeps,
): Promise<InterventionOutcome> {
  const previewRes = await client.call("interventions.preview", {
    id: connectionId,
    intervention: interventionId,
    params,
  });
  if (!previewRes.ok) {
    showToast(errorText(previewRes.error), { kind: "error", durationMs: 0 });
    return "failed";
  }
  const preview = previewRes.result;
  const record = preview.connection;
  const title = preview.intervention.title[getLanguage()];
  if (preview.blocked) {
    await openDialog({
      title: t("interventions.blockedTitle", { name: record.name }),
      body: t("interventions.blockedBody"),
      confirm: "interventions.blockedOk",
      host: deps.host,
    });
    return "blocked";
  }
  const answer = await openDialog({
    title: t("interventions.confirmTitle", { title, name: record.name }),
    body: "",
    content: deps.extra ? el("div", undefined, interventionDetails(preview), deps.extra()) : interventionDetails(preview),
    confirm: "interventions.run",
    cancel: "interventions.cancel",
    danger: true,
    host: deps.host,
  });
  if (answer === null) return "cancelled";
  const args = { id: connectionId, intervention: interventionId, params, confirmed: true };
  const execTitle = t("interventions.executing", { title, name: record.name });
  let res = await withExecution(client, execTitle, (run_id) => client.call("interventions.run", { ...args, run_id }), deps.host);
  if (!res.ok && res.error.code === "password_required") {
    const password = await deps.askPassword(record);
    if (password === null) return "cancelled";
    res = await withExecution(client, execTitle, (run_id) => client.call("interventions.run", { ...args, password, run_id }), deps.host);
  }
  if (!res.ok) {
    showToast(t("interventions.failed", { title, message: errorText(res.error) }), { kind: "error" });
    // não espera o diálogo fechar: a tela por trás já pode reler o banco
    void openDialog({
      title: t("interventions.result.failedTitle", { title, name: record.name }),
      body: errorText(res.error),
      content: failureReport(res.error),
      confirm: "interventions.result.close",
      host: deps.host,
    });
    return "failed";
  }
  showToast(t("interventions.done", { title, result: res.result.result }), { kind: "success" });
  void openDialog({
    title: t("interventions.result.doneTitle", { title, name: record.name }),
    body: "",
    content: doneReport(preview, res.result),
    confirm: "interventions.result.close",
    host: deps.host,
  });
  return "done";
}

function stepItem(step: InterventionStep): HTMLElement {
  const item = el("li", "intervention-step");
  item.dataset.status = "ok";
  item.append(
    el("pre", "intervention-sql", techName(step.sql)),
    el(
      "p",
      "intervention-answer",
      t("interventions.result.answer", { ms: String(step.duration_ms) }),
      " ",
      techName(step.result),
    ),
  );
  return item;
}

/** Antes e depois de um limite do servidor mudado por uma intervenção. */
export function settingChange(change: SettingChange): HTMLElement {
  const show = (value: string | null): string =>
    change.scope === "user" && value === "" ? t("users.limits.inherit") : formatLimitText(change.name, change.unit, value);
  const before = show(change.before);
  const after = show(change.after);
  const box = el(
    "div",
    "intervention-change",
    el("p", "field-label", t("interventions.result.changeTitle")),
    el(
      "dl",
      "intervention-change-values",
      el("dt", undefined, t("interventions.result.changeBefore")),
      el("dd", "change-before", techName(change.name), " = ", before),
      el("dt", undefined, t("interventions.result.changeAfter")),
      el("dd", "change-after", techName(change.name), " = ", after),
    ),
  );
  box.dataset.pending = String(change.pending_restart);
  if (change.pending_restart) {
    box.append(el("p", "rules-warning", t("interventions.result.changePending", { value: before })));
  } else if (change.before !== null && change.before === change.after) {
    box.append(el("p", "muted", t("interventions.result.changeSame")));
  }
  return box;
}

/** O que aconteceu no banco depois de uma intervenção que deu certo. */
export function doneReport(preview: InterventionPreview, run: InterventionRun): HTMLElement {
  const info = preview.intervention;
  const applies = info.applies
    ? [el("p", "field-label", t("interventions.applies")), el("p", "intervention-applies", info.applies[getLanguage()])]
    : [];
  return el(
    "div",
    "intervention-report",
    el("p", "intervention-summary", t("interventions.result.summary", { count: String(run.steps.length), ms: String(run.duration_ms) })),
    el("ol", "intervention-steps", ...run.steps.map(stepItem)),
    ...(run.maintenance ? [maintenanceReport(run.maintenance)] : []),
    ...(run.change ? [settingChange(run.change)] : []),
    el("p", "field-label", t("interventions.effect")),
    el("p", "intervention-effect", info.effect[getLanguage()]),
    ...applies,
    el("p", "intervention-logged", t("interventions.result.refreshed")),
  );
}

/** O que rodou antes do erro e o comando que o banco recusou. */
export function failureReport(error: BridgeError): HTMLElement {
  const details = (error.details ?? {}) as InterventionFailure;
  const parts: HTMLElement[] = [];
  const steps = details.steps ?? [];
  if (steps.length) {
    parts.push(el("p", "field-label", t("interventions.result.ranBefore")), el("ol", "intervention-steps", ...steps.map(stepItem)));
  }
  if (details.failed_sql) {
    const failed = el("li", "intervention-step");
    failed.dataset.status = "error";
    failed.append(el("pre", "intervention-sql", techName(details.failed_sql)));
    parts.push(el("p", "field-label", t("interventions.result.refused")), el("ol", "intervention-steps", failed));
  }
  if (details.detail) parts.push(el("p", "field-label", t("interventions.result.dbMessage")), el("pre", "intervention-error", techName(details.detail)));
  parts.push(el("p", "intervention-logged", t(steps.length ? "interventions.result.partial" : "interventions.result.nothingChanged")));
  return el("div", "intervention-report", ...parts);
}
