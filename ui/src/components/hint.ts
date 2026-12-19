/**
 * Dica que o teclado alcança, no lugar do `title` onde a informação importa: abre no
 * mouse (com um respiro) e no foco, fica aberta enquanto o mouse passa por cima dela, fecha com
 * Esc (popover="hint" fecha sozinho) e é ligada ao gatilho por `aria-describedby`.
 *
 * Uma dica só serve a vários gatilhos (cada grade tem a sua): ela se ancora no gatilho da vez
 * por anchor positioning (`anchor-name` no gatilho, `position-anchor` na dica).
 */
const OPEN_DELAY_MS = 350;
const CLOSE_DELAY_MS = 150;

let nextId = 0;

export interface Hint {
  root: HTMLElement;
  /** Mostra `text` ancorada em `anchor`. */
  showFor(anchor: HTMLElement, text: string): void;
  hide(): void;
  /** Liga um gatilho: mouse e foco abrem com o texto da hora (null = sem dica). */
  wire(trigger: HTMLElement, text: () => string | null): void;
}

export function createHint(className = ""): Hint {
  const id = `hint-${++nextId}`;
  const anchorName = `--${id}`;
  const root = document.createElement("div");
  root.id = id;
  root.className = `hint anchored anchored-start ${className}`.trim();
  root.setAttribute("popover", "hint");
  root.setAttribute("role", "tooltip");
  root.style.setProperty("position-anchor", anchorName);
  let anchor: HTMLElement | null = null;
  let open = false;
  let timer: ReturnType<typeof setTimeout> | null = null;
  const clear = (): void => {
    if (timer) clearTimeout(timer);
    timer = null;
  };

  root.addEventListener("toggle", (event) => {
    open = (event as ToggleEvent).newState === "open";
    if (!open) release();
  });
  const release = (): void => {
    if (!anchor) return;
    anchor.style.removeProperty("anchor-name");
    if (anchor.getAttribute("aria-describedby") === id) anchor.removeAttribute("aria-describedby");
    anchor = null;
  };

  const hint: Hint = {
    root,
    showFor(target, text) {
      clear();
      if (!root.isConnected) (target.closest("dialog") ?? document.body).append(root);
      if (anchor !== target) {
        release();
        anchor = target;
        target.style.setProperty("anchor-name", anchorName);
      }
      if (!target.hasAttribute("aria-describedby")) target.setAttribute("aria-describedby", id);
      root.textContent = text;
      if (!open) root.showPopover();
    },
    hide() {
      clear();
      if (open) root.hidePopover();
      else release();
    },
    wire(trigger, text) {
      const later = (fn: () => void, ms: number): void => {
        clear();
        timer = setTimeout(fn, ms);
      };
      const show = (): void => {
        const value = text();
        if (value) hint.showFor(trigger, value);
      };
      trigger.addEventListener("mouseenter", () => later(show, OPEN_DELAY_MS));
      trigger.addEventListener("mouseleave", () => later(() => hint.hide(), CLOSE_DELAY_MS));
      trigger.addEventListener("focus", show);
      trigger.addEventListener("blur", () => hint.hide());
    },
  };
  // o mouse pode passar para cima da dica sem ela sumir (WCAG 1.4.13)
  root.addEventListener("mouseenter", clear);
  root.addEventListener("mouseleave", () => {
    clear();
    timer = setTimeout(() => hint.hide(), CLOSE_DELAY_MS);
  });
  return hint;
}

let unavailableHint: Hint | null = null;
const wired = new WeakSet<HTMLElement>();

/**
 * Deixa um controle indisponível sem tirá-lo do Tab: `aria-disabled="true"`, clique
 * bloqueado e o motivo numa dica que abre no foco e no mouse. Com `reason` null volta ao normal.
 * Função única para qualquer motivo (sem conexão, sem privilégio...): o motivo fica em
 * `data-disabled-reason`.
 */
export function markUnavailable(target: HTMLElement, reason: string | null): void {
  if (reason) {
    target.setAttribute("aria-disabled", "true");
    target.dataset.disabledReason = reason;
  } else {
    target.removeAttribute("aria-disabled");
    delete target.dataset.disabledReason;
  }
  if (wired.has(target)) return;
  wired.add(target);
  unavailableHint ??= createHint("hint-unavailable");
  unavailableHint.wire(target, () => target.dataset.disabledReason ?? null);
  // registrado antes dos outros cliques do controle: indisponível não age
  target.addEventListener(
    "click",
    (event) => {
      if (target.getAttribute("aria-disabled") !== "true") return;
      event.preventDefault();
      event.stopImmediatePropagation();
    },
    { capture: true },
  );
}
