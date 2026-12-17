import type { BridgeClient } from "../bridge/client";
import type { ProgressInfo } from "../bridge/commands";
import { bind, getLanguage, t, type MessageKey } from "../i18n";
import { el } from "./dom";

/** Intervalo da leitura do andamento, em ms. */
export const PROGRESS_POLL_MS = 300;

export function newRunId(): string {
  const random = typeof crypto !== "undefined" && "randomUUID" in crypto ? crypto.randomUUID() : String(Math.random()).slice(2);
  return `run-${random}`;
}

function seconds(ms: number): string {
  return new Intl.NumberFormat(getLanguage(), { maximumFractionDigits: 1 }).format(ms / 1000);
}

export interface ProgressHandle {
  /** Remove o painel e para de consultar. */
  stop(): void;
}

/**
 * Painel de andamento de um diagnóstico: indicador girando, barra em %, nome da regra em
 * execução e tempo decorrido, com botão de cancelar. Consulta `progress.get` enquanto o comando
 * principal roda; some sozinho quando `stop()` é chamado.
 */
export function showProgress(client: BridgeClient, host: HTMLElement, runId: string): ProgressHandle {
  const spinner = el("span", "progress-spinner");
  spinner.setAttribute("aria-hidden", "true");
  const title = el("span", "progress-title");
  const percent = el("span", "progress-percent", "0%");
  const fill = el("div", "progress-fill");
  const bar = el("div", "progress-bar", fill);
  bar.setAttribute("role", "progressbar");
  bar.setAttribute("aria-valuemin", "0");
  bar.setAttribute("aria-valuemax", "100");
  bar.setAttribute("aria-valuenow", "0");
  const detail = el("span", "progress-detail muted");
  const cancel = el("button", "btn btn-small");
  cancel.type = "button";
  let last: ProgressInfo | null = null;
  let cancelling = false;
  cancel.addEventListener("click", () => {
    cancelling = true;
    cancel.disabled = true;
    paint();
    void client.call("progress.cancel", { run_id: runId });
  });
  // os textos acompanham a troca de idioma (bind roda de novo a cada troca)
  function paint(): void {
    cancel.textContent = t(cancelling ? "progress.cancelling" : "progress.cancel");
    if (last?.title) {
      const name = last.title[getLanguage() === "en" ? "en" : "pt"] ?? last.title.pt ?? "";
      title.replaceChildren(name, ...(last.technical_term ? [" ", el("span", "tech", last.technical_term)] : []));
    } else {
      title.textContent = t("progress.starting");
    }
    const stage = last?.stage === "read" || last?.stage === "format" ? t(`progress.stage.${last.stage}`) : "";
    detail.textContent = last
      ? [stage, t("progress.detail", { done: String(last.done), total: String(last.total), time: seconds(last.elapsed_ms) })]
          .filter(Boolean)
          .join(" · ")
      : "";
  }
  const panel = el("div", "progress-panel", el("div", "progress-head", spinner, title, percent, cancel), bar, detail);
  panel.dataset.run = runId;
  bind(panel, paint);
  host.hidden = false;
  host.replaceChildren(panel);

  let stopped = false;
  let busy = false;
  async function poll(): Promise<void> {
    if (stopped || busy) return;
    busy = true;
    const res = await client.call("progress.get", { run_id: runId });
    busy = false;
    if (stopped || !res.ok || !res.result) return;
    last = res.result;
    const value = Math.min(100, Math.max(0, last.percent));
    fill.style.width = `${value}%`;
    bar.setAttribute("aria-valuenow", String(value));
    percent.textContent = `${value}%`;
    paint();
  }
  const timer = setInterval(() => void poll(), PROGRESS_POLL_MS);
  void poll();
  return {
    stop() {
      stopped = true;
      clearInterval(timer);
      if (host.contains(panel)) {
        panel.remove();
        host.hidden = host.childElementCount === 0;
      }
    },
  };
}

/** Roda `task` com o painel de andamento em `host`; o `run_id` vai para o comando. */
export async function withProgress<T>(client: BridgeClient, host: HTMLElement, task: (runId: string) => Promise<T>): Promise<T> {
  const runId = newRunId();
  const handle = showProgress(client, host, runId);
  try {
    return await task(runId);
  } finally {
    handle.stop();
  }
}

/**
 * Painel simples para uma etapa sem andamento medido (ex.: gravar o arquivo): indicador girando e
 * o texto da etapa. `stop()` remove.
 */
export function showStatus(host: HTMLElement, key: MessageKey): ProgressHandle {
  const spinner = el("span", "progress-spinner");
  spinner.setAttribute("aria-hidden", "true");
  const text = bind(el("span", "progress-title"), (node) => {
    node.textContent = t(key);
  });
  const panel = el("div", "progress-panel", el("div", "progress-head", spinner, text));
  host.hidden = false;
  host.replaceChildren(panel);
  return {
    stop() {
      if (host.contains(panel)) {
        panel.remove();
        host.hidden = host.childElementCount === 0;
      }
    },
  };
}
