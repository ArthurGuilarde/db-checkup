import { afterEach, describe, expect, it, vi } from "vitest";
import { setLanguage } from "../i18n";
import { showToast } from "./toast";

const toasts = (): HTMLElement[] => [...document.querySelectorAll<HTMLElement>(".toast")];
const shown = (el: Element | undefined): boolean => (el as HTMLElement | undefined)?.dataset.popoverOpen === "true";

afterEach(() => {
  vi.useRealTimers();
  setLanguage("pt");
  delete (document as { ariaNotify?: unknown }).ariaNotify;
  document.body.replaceChildren();
});

describe("showToast", () => {
  it("mostra o aviso e some sozinho depois do tempo", () => {
    vi.useFakeTimers();
    showToast("Conexão salva", { kind: "success", durationMs: 1000 });
    const toast = document.querySelector(".toast-success");
    expect(toast?.querySelector(".toast-text")?.textContent).toBe("Conexão salva");
    expect(toast?.getAttribute("role")).toBe("status");
    vi.advanceTimersByTime(1000);
    expect(document.querySelector(".toast")).toBeNull();
  });

  it("erro usa role alert e fecha no clique", () => {
    showToast("Falhou", { kind: "error", durationMs: 0 });
    const toast = document.querySelector<HTMLElement>(".toast-error");
    expect(toast?.getAttribute("role")).toBe("alert");
    toast?.click();
    expect(document.querySelector(".toast")).toBeNull();
  });

  it("a função devolvida fecha o aviso", () => {
    const close = showToast("Oi");
    close();
    expect(document.querySelector(".toast")).toBeNull();
  });
});

describe("Avisos acessíveis", () => {
  it("Ficam numa região única com nome, cada um é popover manual aberto, e vários convivem", () => {
    showToast("Um", { durationMs: 0 });
    showToast("Dois", { durationMs: 0 });
    const regions = document.querySelectorAll('[role="region"]#toast-region');
    expect(regions).toHaveLength(1);
    expect(regions[0]?.getAttribute("aria-label")).toBe("Notificações");
    expect(toasts()).toHaveLength(2);
    for (const toast of toasts()) {
      expect(toast.parentElement).toBe(regions[0]);
      expect(toast.getAttribute("popover")).toBe("manual");
      expect(shown(toast)).toBe(true);
    }
    // clique fora e Esc não fecham um popover manual
    document.body.click();
    document.dispatchEvent(new KeyboardEvent("keydown", { key: "Escape" }));
    expect(toasts().filter(shown)).toHaveLength(2);
    setLanguage("en");
    expect(regions[0]?.getAttribute("aria-label")).toBe("Notifications");
    expect(toasts()[0]?.querySelector(".toast-close")?.getAttribute("aria-label")).toBe("Close notice");
  });

  it("Tem botão Fechar alcançável por Tab e não rouba o foco ao aparecer", () => {
    const field = document.createElement("input");
    document.body.append(field);
    field.focus();
    showToast("Salvo", { durationMs: 0 });
    expect(document.activeElement).toBe(field);
    const close = toasts()[0]?.querySelector<HTMLButtonElement>("button.toast-close");
    expect(close?.getAttribute("aria-label")).toBe("Fechar aviso");
    expect(close?.tabIndex).toBe(0);
    close?.click();
    expect(toasts()).toHaveLength(0);
  });

  it("Com o foco no aviso o tempo para; fechar pelo botão leva o foco ao próximo aviso e depois de volta", () => {
    vi.useFakeTimers();
    const field = document.createElement("input");
    document.body.append(field);
    field.focus();
    showToast("Primeiro", { durationMs: 1000 });
    showToast("Segundo", { durationMs: 0 });
    const [first, second] = toasts();
    first?.querySelector<HTMLButtonElement>(".toast-close")?.focus();
    vi.advanceTimersByTime(5000);
    expect(first?.isConnected).toBe(true);
    first?.querySelector<HTMLButtonElement>(".toast-close")?.click();
    expect(document.activeElement).toBe(second?.querySelector(".toast-close"));
    second?.querySelector<HTMLButtonElement>(".toast-close")?.click();
    expect(document.activeElement).toBe(field);
  });

  it("Com um diálogo modal aberto, o aviso espera ele fechar", async () => {
    const dialog = document.createElement("dialog");
    document.body.append(dialog);
    dialog.showModal();
    showToast("Depois do diálogo", { durationMs: 0 });
    expect(toasts()).toHaveLength(0);
    dialog.close();
    await new Promise((r) => setTimeout(r, 0));
    expect(toasts()).toHaveLength(1);
    expect(shown(toasts()[0])).toBe(true);
  });

  it("Com ariaNotify, anuncia só o texto (erro com prioridade alta) e o aviso fica sem role", () => {
    const notify = vi.fn();
    (document as { ariaNotify?: unknown }).ariaNotify = notify;
    showToast("Conexão salva", { durationMs: 0 });
    showToast("Falhou", { kind: "error", durationMs: 0 });
    expect(notify.mock.calls).toEqual([
      ["Conexão salva", { priority: "normal" }],
      ["Falhou", { priority: "high" }],
    ]);
    expect(toasts().every((toast) => !toast.hasAttribute("role"))).toBe(true);
  });
});
