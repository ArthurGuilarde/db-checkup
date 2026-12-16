import { t } from "../i18n";

export type ToastKind = "info" | "success" | "warning" | "error";

export interface ToastOptions {
  kind?: ToastKind;
  /** Tempo na tela em ms; 0 deixa o aviso até o usuário fechar. */
  durationMs?: number;
}

const DEFAULT_DURATION_MS = 4000;
const REGION_ID = "toast-region";

function region(): HTMLElement {
  let el = document.getElementById(REGION_ID);
  if (!el) {
    el = document.createElement("div");
    el.id = REGION_ID;
    el.className = "toast-region";
    el.setAttribute("aria-live", "polite");
    document.body.append(el);
  }
  return el;
}

/**
 * Mostra um aviso rápido no canto da tela. Devolve a função que o fecha.
 * A mensagem já vem traduzida (use t()).
 */
export function showToast(message: string, options: ToastOptions = {}): () => void {
  const { kind = "info", durationMs = DEFAULT_DURATION_MS } = options;
  const toast = document.createElement("div");
  toast.className = `toast toast-${kind}`;
  toast.setAttribute("role", kind === "error" ? "alert" : "status");
  toast.textContent = message;
  toast.title = t("toast.close");

  let timer: ReturnType<typeof setTimeout> | undefined;
  const close = (): void => {
    if (timer !== undefined) clearTimeout(timer);
    toast.remove();
  };
  toast.addEventListener("click", close);
  if (durationMs > 0) timer = setTimeout(close, durationMs);

  region().append(toast);
  return close;
}
