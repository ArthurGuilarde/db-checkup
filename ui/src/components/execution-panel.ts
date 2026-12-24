import type { BridgeClient } from "../bridge/client";
import type { ProgressInfo } from "../bridge/commands";
import { bind, getLanguage, t } from "../i18n";
import { el } from "./dom";
import { Minimize2, Square } from "lucide";
import { icon } from "./icons";
import { openModal, type Modal } from "./modal";
import { addToDock, type DockItem } from "./task-dock";
import { showToast } from "./toast";
import { createSqlBlock } from "./sql-block";
import { newRunId, PROGRESS_POLL_MS } from "./progress";

export interface ExecutionHandle {
  /** Fecha a janela (ou tira da bandeja) e para de consultar o andamento. */
  stop(): void;
  /** O usuário minimizou a janela para a bandeja. */
  readonly minimized: boolean;
  /** Andamento contado pelo próprio app (ex.: passo 2 de 5 de um clone), com o comando atual. */
  setStep(index: number, total: number, command: string): void;
  /**
   * A ação terminou: fecha a janela e mostra o resultado. Aberta, `openResult` roda na hora;
   * minimizada, o item da bandeja vira "Concluído"/"Falhou" e o resultado abre quando o usuário pedir.
   */
  finish(ok: boolean, openResult: () => void): void;
}

function seconds(ms: number): string {
  return new Intl.NumberFormat(getLanguage(), { minimumFractionDigits: 1, maximumFractionDigits: 1 }).format(ms / 1000);
}

interface Step {
  index: number;
  total: number;
  command: string;
}

/**
 * Janela de "executando" de uma ação longa: indicador girando, tempo decorrido,
 * o comando atual e, só quando há, o andamento real (barra): o informado pelo banco (com `runId`)
 * ou o passo contado pelo app (`setStep`). Nunca uma barra inventada. O botão Minimizar (e o Esc)
 * leva a janela para a bandeja no canto da tela; a ação continua e a janela volta pelo Abrir.
 */
export interface ExecutionOptions {
  /** Começa já na bandeja (ex.: o próximo passo de uma sequência que o usuário minimizou). */
  startMinimized?: boolean;
  /** Mostra o botão Parar, que chama `commands.cancel` com o `run_id`. */
  stoppable?: boolean;
}

export function showExecution(
  client: BridgeClient,
  title: string,
  runId: string | null,
  host: HTMLElement = document.body,
  options: ExecutionOptions = {},
): ExecutionHandle {
  const startedAt = performance.now();
  const spinner = el("span", "progress-spinner");
  spinner.setAttribute("aria-hidden", "true");
  const elapsed = el("p", "execution-elapsed");
  const commandLabel = el("p", "field-label execution-command-label");
  const commandBlock = createSqlBlock({ sql: "", className: "intervention-sql execution-command" });
  const command = commandBlock.root;
  const dbLine = el("p", "execution-db muted");
  const fill = el("div", "progress-fill");
  const bar = el("div", "progress-bar", fill);
  bar.setAttribute("role", "progressbar");
  bar.setAttribute("aria-valuemin", "0");
  bar.setAttribute("aria-valuemax", "100");
  bar.hidden = true;
  const hide = el("button", "btn");
  hide.type = "button";
  hide.dataset.action = "hide-execution";
  const note = el("p", "muted execution-note");
  const stoppable = options.stoppable === true && runId !== null;
  const stopButton = el("button", "btn btn-danger");
  stopButton.type = "button";
  stopButton.dataset.action = "stop-execution";
  stopButton.hidden = !stoppable;
  let stopping = false;

  /** Parar: manda o banco interromper; false quando nada foi enviado. */
  async function requestStop(): Promise<boolean> {
    if (runId === null) return false;
    stopping = true;
    paint();
    const res = await client.call("commands.cancel", { run_id: runId });
    const accepted = res.ok && res.result.sent > 0;
    if (!res.ok) showToast(t("execution.stopFailed", { message: res.error.message }), { kind: "error" });
    if (!accepted) {
      stopping = false;
      if (!stopped) paint();
    }
    return accepted;
  }
  let last: ProgressInfo | null = null;
  let step: Step | null = null;

  /** Percentual conhecido: o do banco ou o dos passos do app; null quando não há. */
  function percent(): number | null {
    const db = last?.db;
    if (db && db.percent !== null && db.percent !== undefined) return db.percent;
    if (step && step.total > 0) return Math.round(((step.index - 1) / step.total) * 100);
    return null;
  }

  function stepText(): string {
    if (step) return t("execution.step", { index: String(step.index), total: String(step.total) });
    const total = last?.command_total ?? 0;
    return last?.command && total > 1 ? t("execution.command", { index: String(last.command_index), total: String(total) }) : "";
  }

  function paint(): void {
    elapsed.textContent = t("execution.elapsed", { time: seconds(performance.now() - startedAt) });
    commandLabel.textContent = stepText();
    commandLabel.hidden = commandLabel.textContent === "";
    const sql = step?.command ?? last?.command ?? "";
    commandBlock.setSql(sql);
    command.hidden = !sql;
    const known = percent();
    bar.hidden = known === null;
    if (known !== null) {
      fill.style.width = `${known}%`;
      bar.setAttribute("aria-valuenow", String(known));
    }
    const db = last?.db ?? null;
    dbLine.hidden = runId === null;
    if (db && db.percent !== null && db.percent !== undefined) {
      dbLine.textContent = t("execution.dbProgress", {
        phase: db.phase ?? db.source,
        done: String(db.done ?? 0),
        total: String(db.total ?? 0),
      });
    } else if (db?.unavailable === "stages_off") {
      dbLine.textContent = t("execution.stagesOff");
    } else if (db?.phase) {
      dbLine.textContent = t("execution.dbPhase", { phase: db.phase });
    } else {
      dbLine.textContent = t("execution.noProgress");
    }
    hide.replaceChildren(icon(Minimize2), t("execution.minimize"));
    stopButton.replaceChildren(icon(Square), t(stopping ? "execution.stopping" : "execution.stop"));
    stopButton.disabled = stopping;
    note.textContent = t("execution.closeNote");
    dockItem?.update({ title, detail: stepText(), percent: known });
  }

  const heading = el("h2", undefined, title);
  const form = el(
    "div",
    "dialog execution-panel",
    heading,
    el("div", "progress-head", spinner, elapsed),
    commandLabel,
    command,
    bar,
    dbLine,
    note,
    el("div", "dialog-actions", stopButton, hide),
  );

  let stopped = false;
  let modal: Modal | null = null;
  let dockItem: DockItem | null = null;

  function open(): void {
    // Esc minimiza como o botão: o comando continua rodando. Clique fora não fecha.
    modal = openModal(form, {
      closedBy: "closerequest",
      title: heading,
      host,
      onClose: () => {
        modal = null;
        if (!stopped) minimize();
      },
    });
    hide.autofocus = true;
    hide.focus();
  }

  function minimize(): void {
    if (stopped || dockItem) return;
    dockItem = addToDock(
      { title, detail: stepText(), percent: percent(), startedAt },
      () => {
        dockItem = null;
        if (!stopped) open();
      },
      stoppable ? { stop: requestStop } : {},
    );
  }

  hide.addEventListener("click", () => modal?.close());
  stopButton.addEventListener("click", () => void requestStop());
  bind(form, paint);
  if (options.startMinimized) minimize();
  else open();

  let busy = false;
  async function poll(): Promise<void> {
    if (stopped || busy || runId === null) return;
    busy = true;
    const res = await client.call("progress.get", { run_id: runId });
    busy = false;
    if (stopped) return;
    if (res.ok && res.result) last = res.result;
    paint();
  }
  const timer = setInterval(() => (runId === null ? paint() : void poll()), runId === null ? 1000 : PROGRESS_POLL_MS);
  void poll();

  function halt(): void {
    stopped = true;
    clearInterval(timer);
    modal?.close();
    modal = null;
  }

  return {
    get minimized() {
      return dockItem !== null;
    },
    setStep(index, total, sql) {
      step = { index, total, command: sql };
      paint();
    },
    stop() {
      halt();
      dockItem?.remove();
      dockItem = null;
    },
    finish(ok, openResult) {
      const item = dockItem;
      halt();
      if (item) item.finish(ok ? "done" : "failed", openResult);
      else openResult();
    },
  };
}

export interface ExecutionRun<T> {
  value: T;
  /** A janela estava minimizada quando a ação terminou. */
  minimized: boolean;
  /** Mostra o resultado: na hora, ou pela bandeja se a janela foi minimizada. */
  show(ok: boolean, openResult: () => void): void;
  /** Termina sem resultado para mostrar (ex.: vai pedir a senha e rodar de novo). */
  dismiss(): void;
}

/**
 * Roda `task` com a janela de "executando"; o `run_id` vai para o comando. A janela fecha quando
 * `task` termina; quem chama decide o resultado com `show` (ou `dismiss`).
 */
export async function runExecution<T>(
  client: BridgeClient,
  title: string,
  task: (runId: string) => Promise<T>,
  host?: HTMLElement,
  options: ExecutionOptions = {},
): Promise<ExecutionRun<T>> {
  const runId = newRunId();
  const handle = showExecution(client, title, runId, host, options);
  let value: T;
  try {
    value = await task(runId);
  } catch (error) {
    handle.stop();
    throw error;
  }
  let done = false;
  const minimized = handle.minimized;
  // a janela aberta fecha já; minimizada, o item fica na bandeja esperando o resultado
  if (!minimized) handle.stop();
  return {
    value,
    minimized,
    show(ok, openResult) {
      if (done) return;
      done = true;
      handle.finish(ok, openResult);
    },
    dismiss() {
      if (done) return;
      done = true;
      handle.stop();
    },
  };
}

/** Roda `task` com a janela de "executando" e fecha ao terminar, sem resultado pela bandeja. */
export async function withExecution<T>(
  client: BridgeClient,
  title: string,
  task: (runId: string) => Promise<T>,
  host?: HTMLElement,
  options: ExecutionOptions = {},
): Promise<T> {
  const run = await runExecution(client, title, task, host, options);
  run.dismiss();
  return run.value;
}
