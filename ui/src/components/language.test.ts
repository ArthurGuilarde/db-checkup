import { afterEach, describe, expect, it, vi } from "vitest";
import { setLanguage } from "../i18n";
import { chooseLanguage, createLanguageSwitch } from "./language";

afterEach(() => {
  document.body.replaceChildren();
  setLanguage("pt");
});

describe("chooseLanguage", () => {
  it("mostra a escolha nos dois idiomas e resolve com o idioma clicado", async () => {
    const promise = chooseLanguage("pt");
    const dialog = document.querySelector('[role="dialog"]');
    expect(dialog?.textContent).toContain("Escolha o idioma");
    expect(dialog?.textContent).toContain("Choose your language");
    document.querySelector<HTMLElement>('.lang-choice[data-language="en"]')?.click();
    expect(await promise).toBe("en");
    expect(document.querySelector(".overlay")).toBeNull();
  });
});

describe("createLanguageSwitch", () => {
  it("marca o idioma atual e avisa a troca", () => {
    const onSelect = vi.fn();
    const group = createLanguageSwitch(onSelect);
    const pressed = () => group.querySelector('[aria-pressed="true"]')?.getAttribute("data-language");
    expect(pressed()).toBe("pt");
    group.querySelector<HTMLElement>('[data-language="pt"]')?.click();
    expect(onSelect).not.toHaveBeenCalled();
    group.querySelector<HTMLElement>('[data-language="en"]')?.click();
    expect(onSelect).toHaveBeenCalledWith("en");
    setLanguage("en");
    expect(pressed()).toBe("en");
  });
});
