import { readFileSync } from "node:fs";
import { join } from "node:path";
import { afterEach, describe, expect, it } from "vitest";
import { createBackgroundIndicator } from "./background-indicator";
import { createDataGrid } from "./data-grid";
import { createExportMenu } from "./table-export";

afterEach(() => document.body.replaceChildren());

const mouseClick = (node: HTMLElement): void => {
  node.dispatchEvent(new MouseEvent("click", { bubbles: true, detail: 1 }));
};
const keyboardClick = (node: HTMLElement): void => {
  node.dispatchEvent(new MouseEvent("click", { bubbles: true, detail: 0 }));
};
const key = (node: Element, name: string): void => {
  node.dispatchEvent(new KeyboardEvent("keydown", { key: name, bubbles: true }));
};
const isOpen = (node: HTMLElement | null | undefined): boolean => node?.dataset.popoverOpen === "true";

function exportMenu() {
  const box = createExportMenu(() => {});
  document.body.append(box);
  const button = box.querySelector<HTMLButtonElement>('[data-action="export-grid"]') as HTMLButtonElement;
  const menu = box.querySelector<HTMLElement>(".dg-export-menu") as HTMLElement;
  const items = [...menu.querySelectorAll<HTMLButtonElement>('[role="menuitem"]')];
  return { box, button, menu, items };
}

describe("Menus com popover e teclado", () => {
  it("Colunas, Exportar e o segundo plano são popover auto ligados ao botão", () => {
    const grid = createDataGrid({ id: "t", columns: [{ key: "a", label: "clients.col.pid", value: () => 1 }], rowKey: () => "1" });
    document.body.append(grid.root);
    const chooserButton = grid.root.querySelector<HTMLButtonElement>('[data-action="choose-columns"]') as HTMLButtonElement;
    const chooser = grid.root.querySelector<HTMLElement>(".dg-chooser:not(.dg-export-menu)");
    expect(chooser?.getAttribute("popover")).toBe("auto");
    expect(chooserButton.popoverTargetElement).toBe(chooser);
    expect(chooser?.hidden).toBe(false);

    const { button, menu } = exportMenu();
    expect(menu.getAttribute("popover")).toBe("auto");
    expect(button.popoverTargetElement).toBe(menu);

    const indicator = createBackgroundIndicator({ list: () => [], subscribe: () => {} } as never);
    const bgButton = indicator.root.querySelector<HTMLButtonElement>('[data-action="background-toggle"]') as HTMLButtonElement;
    expect(indicator.root.querySelector(".bg-popover")?.getAttribute("popover")).toBe("auto");
    expect(bgButton.popoverTargetElement).toBe(indicator.root.querySelector(".bg-popover"));
  });

  it("Clique fora e Esc fecham, o Esc devolve o foco ao botão e aria-expanded segue o toggle", () => {
    const { button, menu, items } = exportMenu();
    expect(button.getAttribute("aria-expanded")).toBe("false");
    mouseClick(button);
    expect(isOpen(menu)).toBe(true);
    expect(button.getAttribute("aria-expanded")).toBe("true");
    document.body.click();
    expect(isOpen(menu)).toBe(false);
    expect(button.getAttribute("aria-expanded")).toBe("false");
    keyboardClick(button);
    expect(document.activeElement).toBe(items[0]);
    key(items[0] as HTMLElement, "Escape");
    expect(isOpen(menu)).toBe(false);
    expect(document.activeElement).toBe(button);
  });

  it("A posição vem de anchor positioning com fallbacks para virar perto da borda", () => {
    const css = ["grid.css", "diagnostics.css", "background.css"].map((f) => readFileSync(join(__dirname, "../styles", f), "utf8")).join("\n");
    const anchored = /\.anchored\s*\{([^}]*)\}/.exec(css)?.[1] ?? "";
    expect(anchored).toContain("position-try-fallbacks: flip-block, flip-inline, flip-block flip-inline");
    expect(anchored).toContain("inset: auto");
    expect(css).toMatch(/\.anchored-start\s*\{\s*position-area: block-end span-inline-end;/);
    expect(css).toMatch(/\.anchored-end\s*\{\s*position-area: block-end span-inline-start;/);
    // fechado, o navegador esconde: o display só vale com :popover-open
    expect(css).toMatch(/\.dg-chooser:popover-open\s*\{\s*display: flex;/);
    expect(css).toMatch(/\.bg-popover:popover-open\s*\{\s*display: flex;/);
    expect(css).not.toMatch(/\.dg-chooser\s*\{[^}]*display: flex/);
    const { menu } = exportMenu();
    expect(menu.classList.contains("anchored")).toBe(true);
  });

  it("Exportar abre pelo teclado no primeiro item; setas, Home e End andam; Tab para fora fecha", () => {
    const { button, menu, items } = exportMenu();
    const [csv, xlsx] = items as [HTMLButtonElement, HTMLButtonElement];
    mouseClick(button);
    expect(document.activeElement).not.toBe(csv); // pelo mouse o foco fica no botão
    document.body.click();
    key(button, "ArrowDown");
    expect(isOpen(menu)).toBe(true);
    expect(document.activeElement).toBe(csv);
    key(csv, "ArrowDown");
    expect(document.activeElement).toBe(xlsx);
    key(xlsx, "ArrowDown");
    expect(document.activeElement).toBe(csv);
    key(csv, "ArrowUp");
    expect(document.activeElement).toBe(xlsx);
    key(xlsx, "Home");
    expect(document.activeElement).toBe(csv);
    key(csv, "End");
    expect(document.activeElement).toBe(xlsx);
    const outside = document.createElement("button");
    document.body.append(outside);
    xlsx.dispatchEvent(new FocusEvent("focusout", { bubbles: true, relatedTarget: outside }));
    expect(isOpen(menu)).toBe(false);
  });

  it("O seletor de Colunas mantém as caixas de marcar e o Restaurar alcançáveis por Tab", () => {
    const grid = createDataGrid({
      id: "t2",
      columns: [
        { key: "a", label: "clients.col.pid", value: () => 1 },
        { key: "b", label: "clients.col.user", value: () => 2 },
      ],
      rowKey: () => "1",
    });
    document.body.append(grid.root);
    const button = grid.root.querySelector<HTMLButtonElement>('[data-action="choose-columns"]') as HTMLButtonElement;
    keyboardClick(button);
    const chooser = grid.root.querySelector<HTMLElement>(".dg-chooser:not(.dg-export-menu)") as HTMLElement;
    expect(isOpen(chooser)).toBe(true);
    const boxes = [...chooser.querySelectorAll<HTMLInputElement>('input[type="checkbox"]')];
    expect(boxes).toHaveLength(2);
    expect(boxes.every((b) => b.tabIndex === 0)).toBe(true);
    expect(chooser.getAttribute("role")).toBeNull(); // grupo de caixas, não um menu
    expect(grid.root.querySelector<HTMLButtonElement>('[data-action="reset-grid"]')?.tabIndex).toBe(0);
  });
});
