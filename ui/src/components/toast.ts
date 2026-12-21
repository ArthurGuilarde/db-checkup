/**
 * Avisos rápidos no canto da tela (guia "persistent-toast-notifications").
 *
 * - Todos ficam numa região única com nome ("Notificações"), sempre no mesmo lugar da página.
 * - Cada aviso é popover="manual": fica na camada de cima, não fecha com clique fora e vários
 *   convivem. Os avisos são empilhados de baixo para cima pelo script.
 * - O texto é anunciado com document.ariaNotify() quando existe; sem ela, o aviso tem role
 *   status (ou alert, no erro).
 * - Tem botão Fechar alcançável por Tab, mas não pega o foco ao aparecer. Com o foco dentro, o
 *   tempo para; ao fechar pelo botão, o foco vai para o próximo aviso ou volta de onde veio.
 * - Com um diálogo modal aberto, o aviso espera ele fechar (atrás do modal ninguém veria).
 */
import { X } from "lucide";
import { bind, bindAttr, t } from "../i18n";
import { icon } from "./icons";
import { DOCK_RESIZE_EVENT, dockHeight } from "./task-dock";

export type ToastKind = "info" | "success" | "warning" | "error";

export interface ToastOptions {
  kind?: ToastKind;
  /** Tempo na tela em ms; 0 deixa o aviso até o usuário fechar. */
  durationMs?: number;
}

if (typeof document !== "undefined") document.addEventListener(DOCK_RESIZE_EVENT, () => stack());

const DEFAULT_DURATION_MS = 4000;
const REGION_ID = "toast-region";
const EDGE_PX = 16;
const GAP_PX = 8;

type Notify = (message: string, options?: { priority?: "normal" | "high" }) => void;

function region(): HTMLElement {
  let el = document.getElementById(REGION_ID);
  if (!el) {
    el = document.createElement("div");
    el.id = REGION_ID;
    el.className = "toast-region";
    el.setAttribute("role", "region");
    bindAttr(el, "aria-label", "toast.region");
    document.body.append(el);
  }
  return el;
}

/** Empilha os avisos abertos de baixo para cima: o mais novo embaixo. */
function stack(): void {
  const open = [...region().querySelectorAll<HTMLElement>(".toast[data-shown]")];
  // acima da bandeja de ações minimizadas, que fica no mesmo canto
  const dock = dockHeight();
  let bottom = EDGE_PX + (dock > 0 ? dock + GAP_PX : 0);
  for (const toast of open.reverse()) {
    toast.style.setProperty("--toast-bottom", `${bottom}px`);
    bottom += toast.getBoundingClientRect().height + GAP_PX;
  }
}

function modalOpen(): HTMLDialogElement | null {
  return document.querySelector<HTMLDialogElement>("dialog[open]");
}

/**
 * Mostra um aviso rápido no canto da tela. Devolve a função que o fecha.
 * A mensagem já vem traduzida (use t()).
 */
export function showToast(message: string, options: ToastOptions = {}): () => void {
  const { kind = "info", durationMs = DEFAULT_DURATION_MS } = options;
  const host = region();
  const toast = document.createElement("div");
  toast.className = `toast toast-${kind}`;
  toast.setAttribute("popover", "manual");
  const text = document.createElement("span");
  text.className = "toast-text";
  text.textContent = message;
  const closeButton = document.createElement("button");
  closeButton.type = "button";
  closeButton.className = "toast-close";
  closeButton.append(icon(X));
  bind(closeButton, (node) => {
    node.setAttribute("aria-label", t("toast.close"));
    node.title = t("toast.close");
  });
  toast.append(text, closeButton);

  const notify = (document as Document & { ariaNotify?: Notify }).ariaNotify;
  if (!notify) toast.setAttribute("role", kind === "error" ? "alert" : "status");

  let timer: ReturnType<typeof setTimeout> | undefined;
  let closed = false;
  let returnFocus: Element | null = null;
  let waitingOn: HTMLDialogElement | null = null;

  const startTimer = (): void => {
    if (durationMs > 0 && !closed) timer = setTimeout(close, durationMs);
  };
  const stopTimer = (): void => {
    if (timer !== undefined) clearTimeout(timer);
    timer = undefined;
  };

  function close(): void {
    if (closed) return;
    closed = true;
    stopTimer();
    waitingOn?.removeEventListener("close", show);
    const hadFocus = toast.contains(document.activeElement);
    const next = [...host.querySelectorAll<HTMLElement>(".toast[data-shown]")].find((other) => other !== toast);
    if (toast.hasAttribute("data-shown")) toast.hidePopover();
    toast.remove();
    stack();
    if (hadFocus) {
      const target = next?.querySelector<HTMLElement>(".toast-close") ?? (returnFocus instanceof HTMLElement && returnFocus.isConnected ? returnFocus : null);
      target?.focus();
    }
  }

  function show(): void {
    if (closed) return;
    const dialog = modalOpen();
    if (dialog) {
      // o aviso espera o diálogo fechar
      waitingOn = dialog;
      dialog.addEventListener("close", show, { once: true });
      return;
    }
    waitingOn = null;
    returnFocus = document.activeElement;
    host.append(toast);
    toast.showPopover();
    toast.dataset.shown = "true";
    stack();
    if (notify) notify.call(document, message, { priority: kind === "error" ? "high" : "normal" });
    startTimer();
  }

  closeButton.addEventListener("click", (event) => {
    event.stopPropagation();
    close();
  });
  toast.addEventListener("click", close);
  // com o foco no aviso (por Tab), o tempo para; ao sair, volta a contar
  toast.addEventListener("focusin", stopTimer);
  toast.addEventListener("focusout", (event) => {
    if (!toast.contains(event.relatedTarget as Node | null)) startTimer();
  });

  show();
  return close;
}
