/**
 * Painel suspenso ligado a um botão: atributo `popover` nativo (camada de cima, clique
 * fora e Esc fecham, o foco volta ao botão) e posição pelo anchor positioning (abre embaixo e
 * vira para cima ou para o outro lado quando falta espaço; CSS em `styles/grid.css`, classe
 * `.anchored`). Substitui o `hidden` mais o listener de click no document inteiro.
 */
export interface PopoverOptions {
  /** Lado em que o painel se alinha ao botão: "start" (esquerda) ou "end" (direita). */
  align?: "start" | "end";
  /** Teclado de menu: setas, Home/End, foco no primeiro item ao abrir pelo teclado. */
  menuItems?: () => HTMLElement[];
}

export interface PopoverHandle {
  isOpen(): boolean;
  open(): void;
  close(): void;
}

export function attachPopover(button: HTMLButtonElement, panel: HTMLElement, options: PopoverOptions = {}): PopoverHandle {
  panel.setAttribute("popover", "auto");
  panel.classList.add("anchored", options.align === "end" ? "anchored-end" : "anchored-start");
  button.popoverTargetElement = panel;
  button.setAttribute("aria-expanded", "false");
  let open = false;
  let enterOnOpen = false;

  panel.addEventListener("toggle", (event) => {
    open = (event as ToggleEvent).newState === "open";
    button.setAttribute("aria-expanded", String(open));
    if (open && enterOnOpen) options.menuItems?.()[0]?.focus();
    enterOnOpen = false;
  });

  const items = (): HTMLElement[] => (options.menuItems?.() ?? []).filter((item) => !(item as HTMLButtonElement).disabled);

  if (options.menuItems) {
    // Abrir pelo teclado entra no menu; pelo mouse o foco fica no botão (padrão de menu).
    button.addEventListener("click", (event) => {
      enterOnOpen = !open && event.detail === 0;
    });
    button.addEventListener("keydown", (event) => {
      if (event.key !== "ArrowDown") return;
      event.preventDefault();
      if (open) items()[0]?.focus();
      else {
        enterOnOpen = true;
        panel.showPopover();
      }
    });
    panel.addEventListener("keydown", (event) => {
      const list = items();
      const index = list.indexOf(document.activeElement as HTMLElement);
      let next = -1;
      if (event.key === "ArrowDown") next = (index + 1) % list.length;
      else if (event.key === "ArrowUp") next = (index - 1 + list.length) % list.length;
      else if (event.key === "Home") next = 0;
      else if (event.key === "End") next = list.length - 1;
      if (next < 0) return;
      event.preventDefault();
      list[next]?.focus();
    });
  }

  // Tab para fora fecha: o foco nunca fica dentro de um painel escondido.
  panel.addEventListener("focusout", (event) => {
    const to = event.relatedTarget as Node | null;
    if (open && to && !panel.contains(to) && to !== button) panel.hidePopover();
  });

  return {
    isOpen: () => open,
    open() {
      if (!open) panel.showPopover();
    },
    close() {
      if (open) panel.hidePopover();
    },
  };
}
