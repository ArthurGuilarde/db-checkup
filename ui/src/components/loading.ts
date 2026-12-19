/**
 * Indicador de carregamento padrão: cobre só a área que está carregando (o resto da
 * tela segue usável), gira, mostra a etapa atual quando a tela informa e o tempo decorrido a partir
 * de 2 s. Erro e tempo limite aparecem em linguagem simples, com Tentar de novo. As telas não montam
 * "Lendo..." à mão: usam `createLoadingArea` e `runLoading`.
 */
import { RotateCw } from "lucide";
import { bind, t, type MessageKey } from "../i18n";
import { el } from "./dom";
import { icon } from "./icons";

/** A partir deste tempo (ms) o indicador mostra os segundos decorridos. */
export const ELAPSED_SHOW_MS = 2000;
/** Intervalo de atualização do relógio, em ms. */
const TICK_MS = 500;

export type LoadingState = "idle" | "loading" | "error" | "timeout";

export interface LoadingOptions {
  /** Tempo limite em ms; sem ele a leitura espera sem limite. */
  timeoutMs?: number;
  /** Botão Tentar de novo (erro e tempo limite). */
  onRetry?: () => void;
}

export interface LoadingArea {
  /** Área que a tela põe na página: o conteúdo mais o cobertor de carregamento. */
  root: HTMLElement;
  /** Onde a tela coloca o conteúdo carregado. */
  content: HTMLElement;
  state(): LoadingState;
  /** Conta quantas vezes começou: separa uma leitura da seguinte. */
  generation(): number;
  /** Começa a carregar (zera o relógio e a etapa). */
  start(step?: string | null): void;
  /** Etapa atual, ex.: "Lendo as tabelas". Aceita função para acompanhar o idioma. */
  setStep(step: string | (() => string) | null): void;
  /** Terminou bem: tira o cobertor. */
  done(): void;
  /** Terminou com erro: mostra a mensagem. */
  fail(message: string): void;
  /** Estourou o tempo limite. */
  timeout(): void;
  /** Para o relógio (a tela foi embora). */
  destroy(): void;
}

function formatSeconds(ms: number): string {
  return String(Math.floor(ms / 1000));
}

/** Mensagem simples de um erro qualquer. */
export function errorMessage(error: unknown): string {
  if (error instanceof Error && error.message) return error.message;
  if (typeof error === "string" && error) return error;
  return t("loading.unknownError");
}

export function createLoadingArea(options: LoadingOptions = {}): LoadingArea {
  let state: LoadingState = "idle";
  let step: string | (() => string) | null = null;
  let message = "";
  let startedAt = 0;
  let ticker: ReturnType<typeof setInterval> | undefined;
  let limit: ReturnType<typeof setTimeout> | undefined;
  let token = 0;

  const content = el("div", "loading-content");
  const spinner = el("span", "progress-spinner loading-spinner");
  spinner.setAttribute("aria-hidden", "true");
  const label = el("span", "loading-label");
  const stepText = el("span", "loading-step muted");
  const elapsed = el("span", "loading-elapsed muted");
  const text = el("span", undefined, "");
  const retryLabel = el("span");
  const retry = el("button", "btn btn-small loading-retry", icon(RotateCw), retryLabel);
  retry.type = "button";
  retry.dataset.action = "retry-loading";
  retry.addEventListener("click", () => options.onRetry?.());
  const cover = el("div", "loading-cover", spinner, el("div", "loading-text", label, stepText, elapsed), text, retry);
  cover.setAttribute("role", "status");
  cover.setAttribute("aria-live", "polite");
  cover.hidden = true;
  const root = el("div", "loading-area", content, cover);
  root.dataset.state = state;

  const stepString = (): string => (typeof step === "function" ? step() : (step ?? ""));
  const elapsedMs = (): number => Date.now() - startedAt;

  function paint(): void {
    root.dataset.state = state;
    root.setAttribute("aria-busy", String(state === "loading"));
    cover.hidden = state === "idle";
    cover.dataset.state = state;
    const busy = state === "loading";
    spinner.hidden = !busy;
    retry.hidden = busy;
    retryLabel.textContent = t("loading.retry");
    label.textContent = busy ? t("loading.loading") : "";
    stepText.textContent = busy ? stepString() : "";
    stepText.hidden = !busy || stepString() === "";
    const ms = elapsedMs();
    elapsed.hidden = !busy || ms < ELAPSED_SHOW_MS;
    elapsed.textContent = t("loading.elapsed", { seconds: formatSeconds(ms) });
    text.textContent =
      state === "error" ? t("loading.error", { message }) : state === "timeout" ? t("loading.timeout", { seconds: formatSeconds(options.timeoutMs ?? 0) }) : "";
    text.hidden = state !== "error" && state !== "timeout";
  }

  function stopClocks(): void {
    clearInterval(ticker);
    clearTimeout(limit);
    ticker = undefined;
    limit = undefined;
  }

  const area: LoadingArea = {
    root,
    content,
    state: () => state,
    generation: () => token,
    start(first = null) {
      stopClocks();
      token += 1;
      state = "loading";
      step = first;
      startedAt = Date.now();
      ticker = setInterval(paint, TICK_MS);
      if (options.timeoutMs) limit = setTimeout(() => area.timeout(), options.timeoutMs);
      paint();
    },
    setStep(next) {
      step = next;
      paint();
    },
    done() {
      stopClocks();
      state = "idle";
      paint();
    },
    fail(next) {
      stopClocks();
      state = "error";
      message = next;
      paint();
    },
    timeout() {
      stopClocks();
      state = "timeout";
      paint();
    },
    destroy: stopClocks,
  };
  bind(root, paint);
  return area;
}

/**
 * Roda `task` com o indicador: começa, e termina em concluído ou erro. Se o tempo limite estourou
 * (ou a área recomeçou) antes de a tarefa acabar, o resultado atrasado é descartado e devolve
 * `undefined`.
 */
export async function runLoading<T>(area: LoadingArea, task: () => Promise<T>, step?: string): Promise<T | undefined> {
  area.start(step ?? null);
  const mine = area.generation();
  const current = (): boolean => area.generation() === mine && area.state() === "loading";
  try {
    const result = await task();
    if (!current()) return undefined;
    area.done();
    return result;
  } catch (error) {
    if (!current()) return undefined;
    area.fail(errorMessage(error));
    return undefined;
  }
}

/**
 * Põe o indicador padrão numa leitura de tela: `refresh` roda dentro de `runLoading`, e se o
 * tempo limite estourou antes de ela acabar o resultado atrasado é descartado (devolve null).
 * `skip` deixa passar sem indicador (a atualização automática não pisca a tela).
 */
export function withLoadingArea<A extends unknown[], T>(
  area: LoadingArea,
  refresh: (...args: A) => Promise<T | null>,
  step: () => string,
  skip?: (...args: A) => boolean,
): (...args: A) => Promise<T | null> {
  return async (...args: A): Promise<T | null> => {
    if (skip?.(...args)) return refresh(...args);
    const result = await runLoading(area, () => refresh(...args), step());
    return result ?? null;
  };
}

/**
 * Aviso de carregamento em linha, para trechos pequenos (um painel, uma lista): gira, mostra o
 * texto e, a partir de 2 s, o tempo decorrido. Para sozinho quando sai da tela.
 */
export function createInlineLoading(key: MessageKey): HTMLElement {
  const startedAt = Date.now();
  const spinner = el("span", "progress-spinner loading-inline-spinner");
  spinner.setAttribute("aria-hidden", "true");
  const text = el("span", "loading-inline-text");
  const elapsed = el("span", "loading-elapsed muted");
  const root = el("div", "loading-inline muted", spinner, text, elapsed);
  root.setAttribute("role", "status");
  root.setAttribute("aria-live", "polite");
  const paint = (): void => {
    text.textContent = t(key);
    const ms = Date.now() - startedAt;
    elapsed.hidden = ms < ELAPSED_SHOW_MS;
    elapsed.textContent = t("loading.elapsed", { seconds: formatSeconds(ms) });
  };
  paint();
  bind(root, paint);
  const ticker = setInterval(() => {
    if (!root.isConnected && Date.now() - startedAt > TICK_MS * 2) clearInterval(ticker);
    else paint();
  }, TICK_MS);
  return root;
}
