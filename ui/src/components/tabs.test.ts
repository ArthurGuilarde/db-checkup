import { readFileSync } from "node:fs";
import { join } from "node:path";
import { afterEach, describe, expect, it } from "vitest";
import { setLanguage } from "../i18n";
import { el } from "./dom";
import { setupTabs } from "./tabs";

afterEach(() => {
  document.body.replaceChildren();
  setLanguage("pt");
});

const key = (node: Element, name: string): void => {
  node.dispatchEvent(new KeyboardEvent("keydown", { key: name, bubbles: true }));
};

/** Abas de teste montadas como as telas montam: botões com role=tab e aria-selected. */
function make(disabled: number[] = []) {
  const names = ["a", "b", "c", "d"];
  const clicked: string[] = [];
  const buttons = names.map((name, i) => {
    const button = el("button", "diag-tab", name.toUpperCase());
    button.type = "button";
    button.dataset.tab = name;
    button.setAttribute("role", "tab");
    button.disabled = disabled.includes(i);
    button.addEventListener("click", () => {
      clicked.push(name);
      for (const b of buttons) b.setAttribute("aria-selected", String(b === button));
      handle.sync();
    });
    return button;
  });
  buttons[0]?.setAttribute("aria-selected", "true");
  const list = el("div", "diag-tabs", ...buttons);
  document.body.append(list);
  const handle = setupTabs(list, "Áreas");
  return { list, buttons, clicked, handle };
}

describe("Abas com setas", () => {
  it("As quatro telas com abas usam o mesmo componente", () => {
    for (const file of ["../screens/diagnostics.ts", "../screens/access.ts", "./er-inspector.ts", "../screens/sql-editor.ts"]) {
      const source = readFileSync(join(__dirname, file), "utf8");
      expect(source, file).toContain("setupTabs(");
      expect(source, file).not.toContain('setAttribute("role", "tablist")');
    }
  });

  it("Só a aba escolhida entra no Tab; setas dão a volta, Home e End vão às pontas e a aba ativa ao mover", () => {
    const { list, buttons, clicked } = make();
    expect(list.getAttribute("role")).toBe("tablist");
    expect(buttons.map((b) => b.tabIndex)).toEqual([0, -1, -1, -1]);
    const [a, b, , d] = buttons as [HTMLButtonElement, HTMLButtonElement, HTMLButtonElement, HTMLButtonElement];
    a.focus();
    key(a, "ArrowRight");
    expect(document.activeElement).toBe(b);
    expect(clicked).toEqual(["b"]);
    expect(buttons.map((x) => x.tabIndex)).toEqual([-1, 0, -1, -1]);
    key(b, "End");
    expect(document.activeElement).toBe(d);
    key(d, "ArrowRight");
    expect(document.activeElement).toBe(a);
    key(a, "ArrowLeft");
    expect(document.activeElement).toBe(d);
    key(d, "Home");
    expect(document.activeElement).toBe(a);
    expect(clicked).toEqual(["b", "d", "a", "d", "a"]);
  });

  it("Aba desligada é pulada pelas setas", () => {
    const { buttons } = make([1]);
    const [a, , c] = buttons as [HTMLButtonElement, HTMLButtonElement, HTMLButtonElement];
    a.focus();
    key(a, "ArrowRight");
    expect(document.activeElement).toBe(c);
  });

  it("Cada painel é tabpanel com nome pela aba, e a lista tem nome", () => {
    const { list, buttons, handle } = make();
    const panel = el("div");
    handle.linkPanel(buttons[0] as HTMLElement, panel);
    expect(list.getAttribute("aria-label")).toBe("Áreas");
    expect(panel.getAttribute("role")).toBe("tabpanel");
    expect(panel.getAttribute("aria-labelledby")).toBe(buttons[0]?.id);
    expect(buttons[0]?.id).not.toBe("");
  });

  it("A escolhida é marcada por sublinhado e continua visível no alto contraste", () => {
    const css = readFileSync(join(__dirname, "../styles/diagnostics.css"), "utf8");
    expect(css).toMatch(/\.diag-tab\[aria-selected="true"\]\s*\{[^}]*border-bottom-color: var\(--accent\)/);
    const forced = css.slice(css.indexOf("@media (forced-colors: active)"));
    expect(forced).toContain("border-bottom-color: Canvas");
    expect(forced).toMatch(/\.er-insp-tab\[aria-selected="true"\]\s*\{\s*border-bottom-color: Highlight;/);
  });
});
