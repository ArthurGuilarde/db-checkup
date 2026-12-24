import type { BridgeClient, BridgeError } from "../bridge/client";
import type {
  AccountImpact,
  ConnectionRecord,
  GroupCheck,
  InterventionFailure,
  InterventionParams,
  InterventionPreview,
  InterventionRun,
  InterventionStep,
  SettingChange,
} from "../bridge/commands";
import { getLanguage, t, type MessageKey } from "../i18n";
import { openDialog } from "./dialog";
import { runExecution } from "./execution-panel";
import { el } from "./dom";
import { createSecretField } from "./secret-field";
import { createSqlBlock } from "./sql-block";
import { formatLimitText } from "./limit-format";
import { maintenanceReport } from "./maintenance-report";
import { techName } from "./tech";
import { showToast } from "./toast";
import { interventionBlockReason } from "./privileges";

export interface InterventionDeps {
  /** Pede a senha quando ela não está no cofre; `null` = cancelou. */
  askPassword: (record: ConnectionRecord) => Promise<string | null>;
  host?: HTMLElement;
  /** Conteúdo a mais no diálogo de confirmação (ex.: o comando para recriar o índice). */
  extra?: () => HTMLElement;
  /**
   * Parâmetro `secret` da intervenção (a senha): o diálogo pede o valor (com mostrar/ocultar
   * e Gerar senha) antes da prévia e o põe em `params[name]`. Ele só existe na memória da tela e
   * é apagado ao fim, seja qual for o resultado.
   */
  secret?: { name: string; subject?: string };
}

export type InterventionOutcome = "done" | "cancelled" | "blocked" | "failed";

function errorText(error: BridgeError): string {
  for (const key of [`interventions.errors.${error.code}`, `connections.error.${error.code}`] as MessageKey[]) {
    const known = t(key);
    if (known !== key) return known;
  }
  return error.message;
}

/** Excluir grupo: quantos membros e objetos dependem do grupo e, se for o caso, por que não roda. */
export function groupCheckNote(check: GroupCheck): HTMLElement {
  const lang = getLanguage();
  const box = el("div", "intervention-group-check");
  box.dataset.blocked = String(check.blocked);
  if (check.message) {
    box.append(el("p", check.blocked ? "rules-warning" : "muted", check.message[lang]));
  } else if (check.supported && check.exists !== false && check.group !== null) {
    // sem grupo consultado (ex.: Adicionar a grupo) não há contagem: mostrar zeros seria mentira
    box.append(
      el(
        "p",
        undefined,
        t("interventions.groupCheck.counts", {
          members: String(check.members ?? "?"),
          objects: String(check.owned_objects ?? 0),
          privileges: String(check.privileges ?? "?"),
        }),
      ),
    );
  }
  if (check.blocked && !check.message) box.append(el("p", "rules-warning", t("interventions.groupCheck.blocked")));
  return box;
}

/** Remover ou inativar contas: avisa o que cada conta deixa para trás ou impede. */
function accountImpactNotes(impacts: AccountImpact[]): HTMLElement[] {
  const notes = impacts.flatMap((impact) => {
    const name = impact.host ? `${impact.name}@${impact.host}` : impact.name;
    const parts: string[] = [];
    if (impact.definers) parts.push(t("interventions.accountImpact.definers", { n: String(impact.definers) }));
    if (impact.owned_objects || impact.privileges) {
      parts.push(t("interventions.accountImpact.depends", { objects: String(impact.owned_objects ?? 0), privileges: String(impact.privileges ?? 0) }));
    }
    if (impact.sessions) parts.push(t("interventions.accountImpact.sessions", { n: String(impact.sessions) }));
    return parts.length ? [el("li", undefined, el("strong", undefined, techName(name)), `: ${parts.join(" ")}`)] : [];
  });
  if (!notes.length) return [];
  return [el("div", "rules-warning intervention-account-impact", el("p", undefined, t("interventions.accountImpact.title")), el("ul", undefined, ...notes))];
}

/** O que o diálogo de confirmação mostra: descrição, efeito esperado e o comando exato. */
export function interventionDetails(preview: InterventionPreview): HTMLElement {
  const lang = getLanguage();
  const info = preview.intervention;
  const command = createSqlBlock({ sql: preview.sql, expanded: true, className: "intervention-sql" }).root;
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
    ...(preview.group_check ? [groupCheckNote(preview.group_check)] : []),
    ...accountImpactNotes(preview.account_impact ?? []),
    ...(info.engine === "mysql" && info.params.some((p) => p.kind === "secret")
      ? [el("p", "rules-warning intervention-secret-log", t("interventions.secret.mysqlLog"))]
      : []),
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
  if (!deps.secret) return runWithParams(client, connectionId, interventionId, params, deps);
  const field = createSecretField();
  const own: InterventionParams = { ...params };
  try {
    for (;;) {
      const asked = await openDialog({
        title: deps.secret.subject
          ? t("interventions.secret.title", { name: deps.secret.subject })
          : t("interventions.secret.label"),
        body: t("interventions.secret.body"),
        content: field.root,
        confirm: "interventions.secret.next",
        cancel: "interventions.cancel",
        host: deps.host,
      });
      if (asked === null) return "cancelled";
      if (field.value() !== "") break;
      showToast(t("interventions.secret.empty"), { kind: "error" });
    }
    own[deps.secret.name] = field.value();
    // o campo some da tela já aqui: daqui em diante o valor só vive em `own`
    field.clear();
    return await runWithParams(client, connectionId, interventionId, own, deps);
  } finally {
    field.clear();
    own[deps.secret.name] = "";
  }
}

async function runWithParams(
  client: BridgeClient,
  connectionId: number,
  interventionId: string,
  params: InterventionParams,
  deps: InterventionDeps,
): Promise<InterventionOutcome> {
  // Rede de segurança para qualquer botão que não esteja opaco: sem permissão, nem chega ao banco
  const reason = interventionBlockReason(connectionId, interventionId);
  if (reason) {
    showToast(reason, { kind: "warning" });
    return "blocked";
  }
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
  // no MySQL o comando que escreve não tem tempo limite; a janela oferece Parar
  const options = { stoppable: record.engine === "mysql" };
  let run = await runExecution(client, execTitle, (run_id) => client.call("interventions.run", { ...args, run_id }), deps.host, options);
  if (!run.value.ok && run.value.error.code === "password_required") {
    run.dismiss();
    const password = await deps.askPassword(record);
    if (password === null) return "cancelled";
    run = await runExecution(client, execTitle, (run_id) => client.call("interventions.run", { ...args, password, run_id }), deps.host, options);
  }
  const res = run.value;
  if (!res.ok) {
    showToast(t("interventions.failed", { title, message: errorText(res.error) }), { kind: "error" });
    // não espera o diálogo fechar: a tela por trás já pode reler o banco
    run.show(false, () =>
      void openDialog({
        title: t("interventions.result.failedTitle", { title, name: record.name }),
        body: errorText(res.error),
        content: failureReport(res.error, record, params),
        confirm: "interventions.result.close",
        host: deps.host,
      }),
    );
    return "failed";
  }
  // Lote com algum comando que falhou: o aviso sai como erro, com quantos deram certo
  const partial = res.result.steps.some((step) => step.error);
  showToast(t("interventions.done", { title, result: res.result.result }), { kind: partial ? "error" : "success" });
  const outcome = res.result;
  run.show(!partial, () =>
    void openDialog({
      title: t("interventions.result.doneTitle", { title, name: record.name }),
      body: "",
      content: doneReport(preview, outcome),
      confirm: "interventions.result.close",
      host: deps.host,
    }),
  );
  return "done";
}

function stepItem(step: InterventionStep): HTMLElement {
  const item = el("li", "intervention-step");
  if (step.error) {
    // Lote: este comando falhou e os outros seguiram
    item.dataset.status = "error";
    item.append(
      createSqlBlock({ sql: step.sql, className: "intervention-sql" }).root,
      el("p", "intervention-answer intervention-step-error", t("interventions.result.stepError", { ms: String(step.duration_ms) }), " ", techName(step.error)),
    );
    return item;
  }
  item.dataset.status = "ok";
  item.append(
    createSqlBlock({ sql: step.sql, className: "intervention-sql" }).root,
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

const LONG_BATCH = 10;

/** Os passos de uma execução; num lote grande os erros ficam à vista e o resto recolhido. */
function stepList(steps: InterventionStep[]): HTMLElement[] {
  if (steps.length <= LONG_BATCH) return [el("ol", "intervention-steps", ...steps.map(stepItem))];
  const failed = steps.filter((step) => step.error);
  const worked = steps.filter((step) => !step.error);
  const parts: HTMLElement[] = failed.length ? [el("ol", "intervention-steps", ...failed.map(stepItem))] : [];
  if (worked.length) {
    const more = el("details", "intervention-ok-steps", el("summary", undefined, t("interventions.result.okSteps", { n: String(worked.length) })));
    // só desenha ao abrir: um lote pode ter 2.000 comandos
    more.addEventListener("toggle", () => more.append(el("ol", "intervention-steps", ...worked.map(stepItem))), { once: true });
    parts.push(more);
  }
  return parts;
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
    ...stepList(run.steps),
    ...(run.maintenance ? [maintenanceReport(run.maintenance)] : []),
    ...(run.change ? [settingChange(run.change)] : []),
    el("p", "field-label", t("interventions.effect")),
    el("p", "intervention-effect", info.effect[getLanguage()]),
    ...applies,
    el("p", "intervention-logged", t("interventions.result.refreshed")),
  );
}

/** O que rodou antes do erro e o comando que o banco recusou. */
export function failureReport(error: BridgeError, record?: ConnectionRecord, params: InterventionParams = {}): HTMLElement {
  const details = (error.details ?? {}) as InterventionFailure;
  const parts: HTMLElement[] = [];
  const steps = details.steps ?? [];
  if (steps.length) {
    parts.push(el("p", "field-label", t("interventions.result.ranBefore")), el("ol", "intervention-steps", ...steps.map(stepItem)));
  }
  if (details.failed_sql) {
    const failed = el("li", "intervention-step");
    failed.dataset.status = "error";
    failed.append(createSqlBlock({ sql: details.failed_sql, className: "intervention-sql" }).root);
    parts.push(el("p", "field-label", t("interventions.result.refused")), el("ol", "intervention-steps", failed));
  }
  if (details.detail) parts.push(el("p", "field-label", t("interventions.result.dbMessage")), el("pre", "intervention-error", techName(details.detail)));
  // o MySQL recusou dar ou tirar a role; diz o que falta e o comando que resolve
  if (record?.engine === "mysql" && typeof params.group === "string" && details.detail?.includes("ROLE_ADMIN")) {
    const quote = (value: string): string => `'${value.replace(/\\/g, "\\\\").replace(/'/g, "''")}'`;
    const sql = `GRANT ${quote(params.group)} TO ${quote(record.username)}@'%' WITH ADMIN OPTION;`;
    parts.push(
      el("p", "field-label", t("interventions.result.roleAdminTitle")),
      el("p", "intervention-fix", t("interventions.result.roleAdmin", { user: record.username })),
      createSqlBlock({ sql, expanded: true, className: "intervention-sql" }).root,
    );
  }
  parts.push(el("p", "intervention-logged", t(steps.length ? "interventions.result.partial" : "interventions.result.nothingChanged")));
  return el("div", "intervention-report", ...parts);
}
