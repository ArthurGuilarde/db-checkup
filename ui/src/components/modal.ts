/**
 * Janela modal nativa: `<dialog>` aberto com `showModal()`. O navegador cuida do que
 * antes era feito à mão: a tela de trás fica inerte (Tab e clique não chegam lá), Esc fecha,
 * o diálogo fica na camada de cima e o foco volta ao botão que o abriu.
 *
 * `closedby` diz como o usuário pode fechar: "any" (Esc e clique fora), "closerequest" (só Esc)
 * ou "none" (só pelos botões do próprio diálogo).
 */
export type ModalCloseBy = "any" | "closerequest" | "none";

let nextId = 0;

export interface ModalOptions {
  closedBy: ModalCloseBy;
  /** Título que dá nome ao diálogo (aria-labelledby). */
  title?: HTMLElement;
  /** Classe extra no `<dialog>`. */
  className?: string;
  /** Chamado uma vez quando o diálogo fecha, por qualquer caminho. */
  onClose?: () => void;
  host?: HTMLElement;
}

export interface Modal {
  dialog: HTMLDialogElement;
  /** Fecha já: tira o `<dialog>` da página na hora (o evento close do navegador vem depois). */
  close(): void;
}

/** Abre `content` num `<dialog>` modal; ao fechar, por qualquer caminho, o `<dialog>` sai da página. */
export function openModal(content: HTMLElement, options: ModalOptions): Modal {
  const dialog = document.createElement("dialog");
  dialog.className = options.className ? `modal ${options.className}` : "modal";
  dialog.setAttribute("closedby", options.closedBy);
  if (options.title) {
    options.title.id ||= `modal-title-${++nextId}`;
    dialog.setAttribute("aria-labelledby", options.title.id);
  }
  // Sem closedby (navegador antigo) o Esc fecharia mesmo com "none": o cancel segura.
  if (options.closedBy === "none") dialog.addEventListener("cancel", (event) => event.preventDefault());
  let closed = false;
  const finish = (): void => {
    if (closed) return;
    closed = true;
    dialog.remove();
    options.onClose?.();
  };
  dialog.addEventListener("close", finish);
  dialog.append(content);
  // a tela de origem pode ter saído da página (resultado aberto pela bandeja): usa o body
  const host = options.host?.isConnected ? options.host : document.body;
  host.append(dialog);
  dialog.showModal();
  return {
    dialog,
    close() {
      if (dialog.open) dialog.close();
      finish();
    },
  };
}
