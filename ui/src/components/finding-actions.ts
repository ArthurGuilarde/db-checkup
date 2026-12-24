/** Botão Executar dos achados: mostra o comando, pede sim/não e mostra o resultado. */
import type { BridgeClient, BridgeError } from "../bridge/client";
import type { ConnectionRecord, Finding, FindingPreview, FindingRun, StatementResult } from "../bridge/commands";
import { t, type MessageKey } from "../i18n";
import { openDialog } from "./dialog";
import { runExecution } from "./execution-panel";
import { el } from "./dom";
import { createSqlBlock } from "./sql-block";
import { createResultGrid } from "./result-grid";
import { diagnosticsModule } from "./table-export";
import { splitStatements, type Dialect } from "./sql-split";
import { techName } from "./tech";
import { showToast } from "./toast";

export interface FindingExecutor {
  client: BridgeClient;
  connectionId: () => number;
  connection: (id: number) => ConnectionRecord | undefined;
  askPassword: (record: ConnectionRecord) => Promise<string | null>;
  /** Depois de um comando que alterou o banco: a tela relê o diagnóstico. */
  onDone: () => void;
  host?: HTMLElement;
}

let executor: FindingExecutor | null = null;

/** A tela de Diagnóstico liga o botão Executar de todos os achados; `null` desliga. */
export function setFindingExecutor(value: FindingExecutor | null): void {
  executor = value;
}

export function getFindingExecutor(): FindingExecutor | null {
  return executor;
}

/** Comando com trecho `<para preencher>`: não dá para rodar daqui. */
export function hasPlaceholder(sql: string): boolean {
  return /<[a-z_ ]+>/i.test(sql);
}

export function errorText(error: BridgeError): string {
  for (const key of [`interventions.errors.${error.code}`, `connections.error.${error.code}`] as MessageKey[]) {
    const known = t(key);
    if (known !== key) return known;
  }
  return error.message;
}

export function commandList(statements: string[]): HTMLElement {
  const box = el("div", "intervention-details");
  for (const sql of statements) {
    box.append(createSqlBlock({ sql, expanded: true, className: "intervention-sql" }).root);
  }
  return box;
}

function resultItem(result: StatementResult): HTMLElement {
  const item = el("li", "intervention-step");
  item.dataset.status = result.error ? "error" : "ok";
  item.append(createSqlBlock({ sql: result.sql, className: "intervention-sql" }).root);
  if (result.error) {
    item.append(el("pre", "intervention-error", techName(result.error.detail || result.error.message)));
    return item;
  }
  const answer = result.columns.length
    ? t("findingRun.rows", { count: String(result.row_count) })
    : result.row_count
      ? t("findingRun.rows", { count: String(result.row_count) })
      : t("findingRun.ok");
  item.append(el("p", "intervention-answer", t("interventions.result.answer", { ms: String(result.duration_ms) }), " ", answer));
  if (result.columns.length) {
    // O resultado do Executar também exporta, com o SQL no topo do arquivo
    const grid = createResultGrid(result, {
      exportOrigin: () => ({
        module: diagnosticsModule("overview"),
        table: t("tableExport.tables.findingResult"),
        details: [{ label: t("tableExport.origin.sql"), value: result.sql.slice(0, 2000) }],
      }),
    });
    item.append(el("div", "finding-run-grid", grid.root));
    if (result.truncated) item.append(el("p", "muted", t("findingRun.truncated", { max: String(result.row_count) })));
  }
  return item;
}

export function runReport(run: FindingRun): HTMLElement {
  const parts: HTMLElement[] = [
    el("p", "intervention-summary", t("findingRun.summary", { count: String(run.results.length), ms: String(run.duration_ms) })),
    el("ol", "intervention-steps", ...run.results.map(resultItem)),
  ];
  if (run.kind === "write") parts.push(el("p", "intervention-logged", t("findingRun.refreshed")));
  return el("div", "intervention-report", ...parts);
}

export type FindingOutcome = "done" | "cancelled" | "blocked" | "failed";

/** Fluxo do botão Executar: preview, confirmação sim/não, execução e janela de resultado. */
export async function executeFinding(finding: Finding, deps: FindingExecutor): Promise<FindingOutcome> {
  const id = deps.connectionId();
  const record = deps.connection(id);
  if (!finding.suggested_sql || !record) return "failed";
  const dialect: Dialect = record.engine === "mysql" ? "mysql" : "postgresql";
  const statements = splitStatements(finding.suggested_sql, dialect).map((s) => s.text);
  const { client } = deps;
  const previewRes = await client.call("findings.preview", { id, statements });
  if (!previewRes.ok) {
    showToast(errorText(previewRes.error), { kind: "error", durationMs: 0 });
    return "failed";
  }
  const preview: FindingPreview = previewRes.result;
  const name = preview.connection.name;
  if (preview.blocked) {
    await openDialog({
      title: t("interventions.blockedTitle", { name }),
      body: t("interventions.blockedBody"),
      confirm: "interventions.blockedOk",
      host: deps.host,
    });
    return "blocked";
  }
  const write = preview.kind === "write";
  const answer = await openDialog({
    title: t(write ? "findingRun.confirmWrite" : "findingRun.confirmRead", { name }),
    body: "",
    content: el(
      "div",
      undefined,
      el("p", "field-label", t("interventions.command")),
      commandList(preview.statements),
      el("p", write ? "intervention-logged" : "muted", t(write ? "findingRun.writeNote" : "findingRun.readNote")),
    ),
    confirm: "findingRun.run",
    cancel: "findingRun.cancel",
    danger: write,
    host: deps.host,
  });
  if (answer === null) return "cancelled";
  const args = { id, statements: preview.statements, rule_id: finding.rule_id, confirmed: true };
  const execTitle = t("findingRun.executing", { name });
  // no MySQL o comando que escreve não tem tempo limite; a janela oferece Parar
  const options = { stoppable: write && preview.connection.engine === "mysql" };
  let exec = await runExecution(client, execTitle, (run_id) => client.call("findings.run", { ...args, run_id }), deps.host, options);
  if (!exec.value.ok && exec.value.error.code === "password_required") {
    exec.dismiss();
    const password = await deps.askPassword(record);
    if (password === null) return "cancelled";
    exec = await runExecution(client, execTitle, (run_id) => client.call("findings.run", { ...args, password, run_id }), deps.host, options);
  }
  const res = exec.value;
  if (!res.ok) {
    exec.dismiss();
    showToast(errorText(res.error), { kind: "error" });
    return "failed";
  }
  const run = res.result;
  const failed = run.results.some((r) => r.error);
  exec.show(!failed, () =>
    void openDialog({
      title: t(failed ? "findingRun.failedTitle" : "findingRun.doneTitle", { name }),
      body: "",
      content: runReport(run),
      confirm: "findingRun.close",
      host: deps.host,
    }),
  );
  // escrita pode ter mudado algo mesmo com erro no meio (cada comando roda sozinho)
  if (write && run.results.some((r) => !r.error)) deps.onDone();
  return failed ? "failed" : "done";
}
