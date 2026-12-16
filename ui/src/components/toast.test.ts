import { afterEach, describe, expect, it, vi } from "vitest";
import { showToast } from "./toast";

afterEach(() => {
  vi.useRealTimers();
  document.body.replaceChildren();
});

describe("showToast", () => {
  it("mostra o aviso e some sozinho depois do tempo", () => {
    vi.useFakeTimers();
    showToast("Conexão salva", { kind: "success", durationMs: 1000 });
    const toast = document.querySelector(".toast-success");
    expect(toast?.textContent).toBe("Conexão salva");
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
