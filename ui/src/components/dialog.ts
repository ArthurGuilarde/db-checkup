import { t, type MessageKey } from "../i18n";
import { el } from "./dom";

export interface DialogOptions {
  /** Textos já traduzidos (use t()). */
  title: string;
  body: string;
  confirm: MessageKey;
  /** Sem `cancel`, o diálogo é só um aviso: um botão, que fecha (Esc e clique fora também). */
  cancel?: MessageKey;
  /** Botão de confirmar em vermelho (ações que apagam). */
  danger?: boolean;
  /** Pede um texto ao usuário; "password" esconde o que é digitado. */
  input?: "password" | "text";
  /** Conteúdo extra abaixo do texto (ex.: o comando exato de uma intervenção). */
  content?: HTMLElement;
  host?: HTMLElement;
}

/**
 * Diálogo modal. Resolve com o texto digitado (quando há `input`), `true` ao confirmar sem
 * input, ou `null` ao cancelar (botão, Esc ou clique fora).
 */
export function openDialog(options: DialogOptions): Promise<string | true | null> {
  return new Promise((resolve) => {
    const input = options.input ? el("input", "field-input") : null;
    if (input) {
      input.type = options.input === "password" ? "password" : "text";
      input.autocomplete = "off";
    }
    const confirm = el("button", options.danger ? "btn btn-danger" : "btn btn-primary", t(options.confirm));
    confirm.type = "submit";
    confirm.dataset.action = "confirm";
    const cancel = options.cancel ? el("button", "btn", t(options.cancel)) : null;
    if (cancel) {
      cancel.type = "button";
      cancel.dataset.action = "cancel";
    }
    const form = el(
      "form",
      "dialog",
      el("h2", undefined, options.title),
      ...(options.body ? [el("p", undefined, options.body)] : []),
      ...(options.content ? [options.content] : []),
      ...(input ? [input] : []),
      el("div", "dialog-actions", ...(cancel ? [cancel] : []), confirm),
    );
    form.setAttribute("role", "dialog");
    form.setAttribute("aria-modal", "true");
    const overlay = el("div", "overlay", form);
    const close = (value: string | true | null): void => {
      overlay.remove();
      resolve(value);
    };
    form.addEventListener("submit", (event) => {
      event.preventDefault();
      close(input ? input.value : true);
    });
    cancel?.addEventListener("click", () => close(null));
    overlay.addEventListener("click", (event) => {
      if (event.target === overlay) close(null);
    });
    form.addEventListener("keydown", (event) => {
      if (event.key === "Escape") close(null);
    });
    (options.host ?? document.body).append(overlay);
    (input ?? cancel ?? confirm).focus();
  });
}
