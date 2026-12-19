import { t, type MessageKey } from "../i18n";
import { el } from "./dom";
import { openModal } from "./modal";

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
 * Diálogo modal nativo (`<dialog>`). Resolve com o texto digitado (quando há `input`), `true` ao confirmar sem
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
    const title = el("h2", undefined, options.title);
    const form = el(
      "form",
      "dialog",
      title,
      ...(options.body ? [el("p", undefined, options.body)] : []),
      ...(options.content ? [options.content] : []),
      ...(input ? [input] : []),
      el("div", "dialog-actions", ...(cancel ? [cancel] : []), confirm),
    );
    let result: string | true | null = null;
    // Esc e clique fora fecham sem resposta (null); o navegador devolve o foco a quem abriu.
    const modal = openModal(form, { closedBy: "any", title, host: options.host, onClose: () => resolve(result) });
    form.addEventListener("submit", (event) => {
      event.preventDefault();
      result = input ? input.value : true;
      modal.close();
    });
    cancel?.addEventListener("click", () => modal.close());
    const first = input ?? cancel ?? confirm;
    first.autofocus = true;
    first.focus();
  });
}
