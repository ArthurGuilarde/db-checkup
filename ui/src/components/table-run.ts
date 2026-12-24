/** Depois do editor: a janela de verificação, a execução com Parar e o relatório. */
import { Check, CircleX, TriangleAlert } from "lucide";
import type { BridgeClient, BridgeError } from "../bridge/client";
import type { DesignChanges, DesignCheck, DesignPlan, DesignRun, TableDesign } from "../bridge/commands";
import { getLanguage, t, type MessageKey } from "../i18n";
import { formatNumber } from "../screens/tables-indexes";
import { openDialog } from "./dialog";
import { el } from "./dom";
import { runExecution } from "./execution-panel";
import { icon } from "./icons";
import { openModal } from "./modal";
import { createSqlBlock } from "./sql-block";
import { formatDuration, msgText } from "./table-editor-messages";
import { techName } from "./tech";
import { showToast } from "./toast";

/** 48000000 -> "48 milhões de" (antes de "linhas") / "48 million". */
export function formatRows(rows: number): string {
  const text = new Intl.NumberFormat(getLanguage(), { notation: "compact", compactDisplay: "long", maximumFractionDigits: 1 }).format(rows);
  return getLanguage() === "pt" && rows >= 1_000_000 ? `${text} de` : text;
}

const seconds = (ms: number): string =>
  new Intl.NumberFormat(getLanguage(), { minimumFractionDigits: 1, maximumFractionDigits: 1 }).format(ms / 1000);

export function errorText(error: BridgeError): string {
  const key = `erTable.errors.${error.code}` as MessageKey;
  const known = t(key);
  return known === key ? error.message : known;
}

export interface CheckContext {
  connectionName: string;
  design: TableDesign;
  plan: DesignPlan;
  check: DesignCheck;
  lockWait: number;
}

type Level = "ok" | "warn" | "danger" | "error";

function checkItem(level: Level, title: string, details: string[] = []): HTMLElement {
  const mark = el("span", "te-check-mark", icon(level === "ok" ? Check : level === "error" ? CircleX : TriangleAlert));
  mark.setAttribute("aria-hidden", "true");
  const word = level === "ok" ? "erTable.levelOk" : level === "error" ? "erTable.levelError" : "erTable.levelWarn";
  const item = el(
    "li",
    "te-check-item",
    mark,
    el("p", "te-check-title", el("span", "te-sr", `${t(word)} `), title),
    ...details.map((text) => el("p", "te-check-detail", text)),
  );
  item.dataset.level = level;
  return item;
}

/** O que trava, em uma linha, a partir do plano. */
function lockSummary(ctx: CheckContext): HTMLElement {
  const locks = ctx.plan.statements.map((s) => s.lock);
  const table = ctx.design.table;
  const lock = locks.includes("all") ? "all" : locks.includes("writes") ? "writes" : "none";
  if (lock === "none") return checkItem("ok", t("erTable.summaryNone"), [t("erTable.summaryNoneText")]);
  // PostgreSQL: a tabela do outro lado da chave estrangeira trava junto
  const related = ctx.plan.statements
    .flatMap((s) => s.notes)
    .filter((note) => note.code === "locks_related")
    .map((note) => t("erTable.summaryRelated", { tables: String(note.params.tables) }));
  const rows = ctx.design.rows_estimate;
  return checkItem("danger", t(lock === "all" ? "erTable.summaryAll" : "erTable.summaryWrites", { table }), [
    rows === null ? t("erTable.summaryNoRows") : t("erTable.summaryRows", { rows: formatRows(rows) }),
    ...related,
  ]);
}

/** Janela "Executar em X?": resolve com o que foi digitado (ou null) ao confirmar; `undefined` = voltar. */
export function openCheckWindow(ctx: CheckContext): Promise<{ typedName: string | null } | undefined> {
  return new Promise((resolve) => {
    const { design, plan, check } = ctx;
    const items = check.items.map((item) => {
      const details =
        item.msg.code === "open_transactions"
          ? [
              ...check.sessions.map((s) => t("erTable.session", { pid: String(s.pid), user: s.user, time: formatDuration(s.seconds) })),
              t("erTable.sessionWait", { seconds: String(ctx.lockWait) }),
            ]
          : [];
      return checkItem(item.level, msgText(item.msg), details);
    });
    if (plan.lossy) items.push(checkItem("warn", t("erTable.lossy"), plan.warnings.map(msgText)));
    items.push(lockSummary(ctx));

    const blocked = check.items.some((item) => item.level === "error");
    const run = el("button", "btn btn-danger", t("erTable.run"));
    run.type = "submit";
    run.dataset.action = "run-design";
    const back = el("button", "btn", t("erTable.back"));
    back.type = "button";
    back.dataset.action = "check-back";
    const name = plan.needs_name ? el("input", "field-input") : null;
    let nameField: HTMLElement | null = null;
    if (name) {
      name.name = "typed_name";
      name.autocomplete = "off";
      name.spellcheck = false;
      nameField = el("label", "te-field", el("span", "field-label", t("erTable.typeName", { table: design.table })), name);
    }
    const paint = (): void => {
      run.disabled = blocked || (name !== null && name.value !== design.table);
    };
    name?.addEventListener("input", paint);
    paint();
    const title = el("h2", undefined, t("erTable.executeTitle", { name: ctx.connectionName }));
    const form = el(
      "form",
      "dialog te-check",
      el("header", "te-head", title, el("span", "muted te-head-meta", techName(`${design.schema}.${design.table}`))),
      el("div", "te-check-body", el("ul", "te-check-list", ...items), ...(nameField ? [nameField] : [])),
      el("div", "dialog-actions te-foot", back, run),
    );
    let result: { typedName: string | null } | undefined;
    const modal = openModal(form, { closedBy: "closerequest", title, onClose: () => resolve(result) });
    form.addEventListener("submit", (event) => {
      event.preventDefault();
      if (run.disabled) return;
      result = { typedName: name ? name.value : null };
      modal.close();
    });
    back.addEventListener("click", () => modal.close());
    const first = name && !blocked ? name : back;
    first.autofocus = true;
    first.focus();
  });
}

export function runReport(run: DesignRun, statements: string[]): HTMLElement {
  const done = run.steps.filter((step) => !step.error).length;
  const steps = run.steps.map((step) => {
    const item = el(
      "li",
      "intervention-step",
      createSqlBlock({ sql: step.sql, className: "intervention-sql" }).root,
      el(
        "p",
        step.error ? "intervention-answer intervention-step-error" : "intervention-answer",
        t(step.error ? (run.status === "cancelled" ? "erTable.stepStopped" : "erTable.stepError") : "erTable.stepOk", { time: seconds(step.duration_ms) }),
        " ",
        techName(step.error ?? step.result),
      ),
    );
    item.dataset.status = step.error ? "error" : "ok";
    return item;
  });
  const rest = statements.slice(run.steps.length);
  return el(
    "div",
    "intervention-report te-report",
    el("p", "intervention-summary", t("erTable.resultSummary", { done: String(done), total: String(statements.length), time: seconds(run.duration_ms) })),
    ...(run.msg ? [el("p", "rules-warning", msgText(run.msg))] : []),
    ...(steps.length ? [el("ol", "intervention-steps", ...steps)] : []),
    ...(rest.length
      ? [
          el("p", "field-label", t("erTable.notRun")),
          // continua a numeração dos comandos que rodaram
          Object.assign(el("ol", "intervention-steps", ...rest.map((sql) => el("li", "intervention-step", createSqlBlock({ sql, className: "intervention-sql" }).root))), {
            start: run.steps.length + 1,
          }),
        ]
      : []),
    ...(run.leftover_index
      ? [
          el("p", "rules-warning te-leftover", t("erTable.leftover", { name: run.leftover_index.name })),
          createSqlBlock({ sql: run.leftover_index.drop_sql, className: "intervention-sql", expanded: true }).root,
        ]
      : []),
    el("p", "intervention-logged", t("erTable.logged")),
  );
}

export interface ExecuteOptions {
  connectionId: number;
  connectionName: string;
  design: TableDesign;
  changes: DesignChanges;
  statements: string[];
  typedName: string | null;
  /** O banco pode ter mudado (mesmo em erro ou parada): reler a tabela. */
  onChanged: () => void;
  /** Nada rodou (erro da ponte): a pessoa quer voltar ao editor. */
  onBack: () => void;
}

export async function executeDesign(client: BridgeClient, options: ExecuteOptions): Promise<void> {
  const { design, statements } = options;
  const table = `${design.schema}.${design.table}`;
  const run = await runExecution(
    client,
    t("erTable.executing", { table, name: options.connectionName }),
    (id) =>
      client.call("table.design_run", {
        id: options.connectionId,
        schema: design.schema,
        table: design.table,
        changes: options.changes,
        statements,
        confirmed: true,
        typed_name: options.typedName,
        run_id: id,
      }),
    undefined,
    { stoppable: true },
  );
  const res = run.value;
  if (!res.ok) {
    // estes códigos o Python devolve antes de rodar qualquer comando
    const refused = `erTable.errors.${res.error.code}` as MessageKey;
    const nothingRan = t(refused) !== refused;
    if (!nothingRan) options.onChanged();
    const message = nothingRan ? errorText(res.error) : t("erTable.runFailed", { message: res.error.message });
    showToast(message, { kind: "error" });
    run.show(false, () => {
      void openDialog({
        title: nothingRan ? t("erTable.notRunTitle") : t("erTable.resultError", { table }),
        body: message,
        confirm: "erTable.backToEditor",
        cancel: "erTable.close",
      }).then((answer) => {
        if (answer) options.onBack();
      });
    });
    return;
  }
  const result = res.result;
  options.onChanged();
  const key = result.status === "ok" ? "erTable.resultOk" : result.status === "cancelled" ? "erTable.resultCancelled" : "erTable.resultError";
  const title = t(key, { table });
  showToast(title, { kind: result.status === "ok" ? "success" : result.status === "cancelled" ? "warning" : "error" });
  run.show(result.status === "ok", () => {
    void openDialog({ title, body: "", content: runReport(result, statements), confirm: "erTable.close" });
  });
}

export const countText = (count: number): string =>
  count === 0 ? t("erTable.pendingNone") : count === 1 ? t("erTable.pendingOne") : t("erTable.pendingMany", { count: formatNumber(count) });
