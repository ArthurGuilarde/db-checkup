import type { BridgeClient } from "../bridge/client";
import type { ProgressInfo } from "../bridge/commands";
import { bind, getLanguage, t } from "../i18n";
import { el } from "./dom";
import { openModal } from "./modal";
import { createSqlBlock } from "./sql-block";
import { newRunId, PROGRESS_POLL_MS } from "./progress";

export interface ExecutionHandle {
  /** Fecha a janela e para de consultar o andamento. */
  stop(): void;
}

function seconds(ms: number): string {
  return new Intl.NumberFormat(getLanguage(), { minimumFractionDigits: 1, maximumFractionDigits: 1 }).format(ms / 1000);
}

/**
 * Janela de "executando" de uma intervenção ou de um Executar de achado: indicador
 * girando, tempo decorrido, o comando atual e, só quando o banco informa, o andamento real
 * (barra). Sem andamento do banco mostra apenas o tempo, nunca uma barra inventada.
 */
export function showExecution(client: BridgeClient, title: string, runId: string, host: HTMLElement = document.body): ExecutionHandle {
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
  let last: ProgressInfo | null = null;

  function paint(): void {
    elapsed.textContent = t("execution.elapsed", { time: seconds(performance.now() - startedAt) });
    const total = last?.command_total ?? 0;
    commandLabel.textContent = last?.command && total > 1 ? t("execution.command", { index: String(last.command_index), total: String(total) }) : "";
    commandLabel.hidden = commandLabel.textContent === "";
    commandBlock.setSql(last?.command ?? "");
    command.hidden = !last?.command;
    const db = last?.db ?? null;
    const known = db !== null && db.percent !== null && db.percent !== undefined;
    bar.hidden = !known;
    if (known && db) {
      fill.style.width = `${db.percent}%`;
      bar.setAttribute("aria-valuenow", String(db.percent));
    }
    if (db && known) {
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
    hide.textContent = t("execution.hide");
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
    el("p", "muted execution-note", t("execution.closeNote")),
    el("div", "dialog-actions", hide),
  );
  bind(form, () => {
    paint();
    const note = form.querySelector(".execution-note");
    if (note) note.textContent = t("execution.closeNote");
  });
  // Esc esconde como o botão: o comando continua rodando. Clique fora não esconde.
  const modal = openModal(form, { closedBy: "closerequest", title: heading, host });
  hide.addEventListener("click", () => modal.close());
  hide.autofocus = true;
  hide.focus();

  let stopped = false;
  let busy = false;
  async function poll(): Promise<void> {
    if (stopped || busy) return;
    busy = true;
    const res = await client.call("progress.get", { run_id: runId });
    busy = false;
    if (stopped) return;
    if (res.ok && res.result) last = res.result;
    paint();
  }
  const timer = setInterval(() => void poll(), PROGRESS_POLL_MS);
  void poll();
  return {
    stop() {
      stopped = true;
      clearInterval(timer);
      modal.close();
    },
  };
}

/** Roda `task` com a janela de "executando"; o `run_id` vai para o comando. */
export async function withExecution<T>(
  client: BridgeClient,
  title: string,
  task: (runId: string) => Promise<T>,
  host?: HTMLElement,
): Promise<T> {
  const runId = newRunId();
  const handle = showExecution(client, title, runId, host);
  try {
    return await task(runId);
  } finally {
    handle.stop();
  }
}
