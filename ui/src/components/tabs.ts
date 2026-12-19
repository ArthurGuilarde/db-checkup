/**
 * Teclado e semântica das abas, iguais em toda tela: só a aba escolhida entra na ordem
 * do Tab; setas esquerda e direita vão para a anterior e a próxima (dando a volta), Home e End
 * para a primeira e a última, e a aba ativa ao receber o foco (as telas abrem rápido). Aba
 * desligada é pulada. Cada painel ligado é um `tabpanel` com nome pela sua aba.
 *
 * A tela continua montando os botões e marcando `aria-selected`; depois de marcar, chama `sync()`.
 */
export interface TabsHandle {
  /** Acerta qual aba recebe o Tab (a de `aria-selected="true"`). */
  sync(): void;
  /** Liga o painel à aba: `role="tabpanel"` com `aria-labelledby` apontando a aba. */
  linkPanel(tab: HTMLElement, panel: HTMLElement): void;
}

let nextId = 0;

const tabsOf = (list: HTMLElement): HTMLButtonElement[] =>
  [...list.querySelectorAll<HTMLButtonElement>('[role="tab"]')].filter((tab) => tab.closest('[role="tablist"]') === list);

export function setupTabs(list: HTMLElement, label?: string): TabsHandle {
  list.setAttribute("role", "tablist");
  if (label) list.setAttribute("aria-label", label);

  const sync = (): void => {
    const tabs = tabsOf(list);
    const selected = tabs.find((tab) => tab.getAttribute("aria-selected") === "true") ?? tabs.find((tab) => !tab.disabled);
    for (const tab of tabs) {
      tab.id ||= `tab-${++nextId}`;
      tab.tabIndex = tab === selected ? 0 : -1;
    }
  };

  list.addEventListener("keydown", (event) => {
    const keys = ["ArrowRight", "ArrowLeft", "Home", "End"];
    if (!keys.includes(event.key)) return;
    // Aba desligada (ou indisponível, aria-disabled) é pulada pelas setas
    const tabs = tabsOf(list).filter((tab) => !tab.disabled && tab.getAttribute("aria-disabled") !== "true");
    const index = tabs.indexOf(document.activeElement as HTMLButtonElement);
    if (index < 0 || tabs.length === 0) return;
    const next =
      event.key === "ArrowRight" ? (index + 1) % tabs.length
      : event.key === "ArrowLeft" ? (index - 1 + tabs.length) % tabs.length
      : event.key === "Home" ? 0
      : tabs.length - 1;
    event.preventDefault();
    const target = tabs[next];
    if (!target || next === index) return;
    target.focus();
    target.click();
    sync();
  });

  sync();
  return {
    sync,
    linkPanel(tab, panel) {
      tab.id ||= `tab-${++nextId}`;
      panel.setAttribute("role", "tabpanel");
      panel.setAttribute("aria-labelledby", tab.id);
    },
  };
}
