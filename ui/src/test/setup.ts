import { beforeEach } from "vitest";
import { clearPrivileges } from "../components/privileges";

// As preferências das grades ficam no localStorage: cada teste começa sem herdar as do anterior.
beforeEach(() => {
  window.localStorage.clear();
  clearPrivileges();
});

// O jsdom não implementa <dialog> modal. Este calço imita o navegador no que os testes
// usam: showModal() abre, close() fecha e dispara "close" depois (como o navegador, numa tarefa
// seguinte), e requestClose() faz o caminho do Esc (evento "cancel" que pode ser impedido).
if (typeof HTMLDialogElement !== "undefined" && !HTMLDialogElement.prototype.showModal) {
  Object.assign(HTMLDialogElement.prototype, {
    showModal(this: HTMLDialogElement) {
      this.setAttribute("open", "");
      this.dataset.modal = "true";
    },
    close(this: HTMLDialogElement, value?: string) {
      if (!this.hasAttribute("open")) return;
      this.removeAttribute("open");
      if (value !== undefined) this.returnValue = value;
      setTimeout(() => this.dispatchEvent(new Event("close")), 0);
    },
    requestClose(this: HTMLDialogElement) {
      if (!this.hasAttribute("open")) return;
      if (this.dispatchEvent(new Event("cancel", { cancelable: true }))) this.close();
    },
  });
}

// O jsdom também não tem a Popover API. O calço faz o que o navegador faz com
// popover="auto": showPopover/hidePopover disparam "toggle" com newState, o botão com
// popoverTargetElement abre e fecha no clique, clique fora e Esc fecham, e abrir um fecha os
// Outros. popover="manual" (avisos) não fecha com clique fora nem Esc e não fecha os outros.
// O estado aberto fica em data-popover-open, só para os testes lerem.
if (typeof HTMLElement !== "undefined" && !("showPopover" in HTMLElement.prototype)) {
  const openSet = new Set<HTMLElement>();
  // A folha padrão do jsdom esconde [popover] fechado (e ele não sabe que abriu), o que impede o foco.
  const shown = (): void => {
    if (document.getElementById("popover-shim")) return;
    const style = document.createElement("style");
    style.id = "popover-shim";
    style.textContent = "[popover][data-popover-open] { display: block !important; }";
    document.head.append(style);
  };
  const invokers = new WeakMap<HTMLElement, HTMLElement>();
  const fire = (el: HTMLElement, newState: "open" | "closed"): void => {
    el.dispatchEvent(Object.assign(new Event("toggle"), { newState, oldState: newState === "open" ? "closed" : "open" }));
  };
  const hide = (el: HTMLElement): void => {
    if (!openSet.delete(el)) return;
    delete el.dataset.popoverOpen;
    const invoker = invokers.get(el);
    if (invoker && el.contains(document.activeElement)) invoker.focus();
    fire(el, "closed");
  };
  const isAuto = (el: HTMLElement): boolean => el.getAttribute("popover") !== "manual";
  const show = (el: HTMLElement): void => {
    if (openSet.has(el)) return;
    if (isAuto(el)) for (const other of [...openSet]) if (isAuto(other) && !other.contains(el)) hide(other);
    openSet.add(el);
    shown();
    el.dataset.popoverOpen = "true";
    fire(el, "open");
  };
  Object.assign(HTMLElement.prototype, {
    showPopover(this: HTMLElement) {
      show(this);
    },
    hidePopover(this: HTMLElement) {
      hide(this);
    },
    togglePopover(this: HTMLElement) {
      if (openSet.has(this)) hide(this);
      else show(this);
    },
  });
  Object.defineProperty(HTMLButtonElement.prototype, "popoverTargetElement", {
    configurable: true,
    get(this: HTMLButtonElement) {
      return (this as unknown as { _popTarget?: HTMLElement })._popTarget ?? null;
    },
    set(this: HTMLButtonElement, target: HTMLElement | null) {
      (this as unknown as { _popTarget?: HTMLElement | null })._popTarget = target;
      if (target) invokers.set(target, this);
    },
  });
  document.addEventListener("click", (event) => {
    const target = event.target as Element | null;
    const invoker = target?.closest?.("button") as HTMLButtonElement | null;
    const popTarget = invoker?.popoverTargetElement as HTMLElement | null | undefined;
    if (invoker && popTarget && !invoker.disabled) {
      popTarget.togglePopover();
      return;
    }
    for (const open of [...openSet]) if (isAuto(open) && (!target || !open.contains(target))) hide(open);
  });
  document.addEventListener("keydown", (event) => {
    if (event.key !== "Escape") return;
    const last = [...openSet].filter(isAuto).pop();
    if (last) hide(last);
  });
}
