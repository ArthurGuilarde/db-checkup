import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { createDataGrid } from "./data-grid";
import { el } from "./dom";
import { createHint, markUnavailable } from "./hint";
import { setupTabs } from "./tabs";

beforeEach(() => vi.useFakeTimers());
afterEach(() => {
  vi.useRealTimers();
  document.body.replaceChildren();
});

const open = (): HTMLElement | null => document.querySelector<HTMLElement>('.hint[data-popover-open="true"]');

describe("Dicas que o teclado alcança", () => {
  it("Item indisponível continua no Tab, não age no clique e mostra o motivo no foco", () => {
    const button = el("button", "nav-item", "Diagnóstico");
    const clicked = vi.fn();
    markUnavailable(button, "Escolha uma conexão");
    button.addEventListener("click", clicked);
    document.body.append(button);
    expect(button.disabled).toBe(false);
    expect(button.tabIndex).toBe(0);
    expect(button.getAttribute("aria-disabled")).toBe("true");
    button.click();
    expect(clicked).not.toHaveBeenCalled();
    button.dispatchEvent(new FocusEvent("focus"));
    expect(open()?.textContent).toBe("Escolha uma conexão");
    expect(button.getAttribute("aria-describedby")).toBe(open()?.id);
    button.dispatchEvent(new FocusEvent("blur"));
    expect(open()).toBeNull();
    expect(button.hasAttribute("aria-describedby")).toBe(false);
    markUnavailable(button, null);
    button.click();
    expect(clicked).toHaveBeenCalledTimes(1);
    button.dispatchEvent(new FocusEvent("focus"));
    expect(open()).toBeNull();
  });

  it("Consulta cortada abre no mouse com respiro, fica aberta com o mouse por cima e fecha com Esc", () => {
    type Row = { id: number; sql: string };
    const grid = createDataGrid<Row>({
      id: "h",
      columns: [{ key: "sql", label: "clients.col.query", value: (r) => r.sql.slice(0, 5), hint: (r) => r.sql }],
      rowKey: (r) => String(r.id),
    });
    document.body.append(grid.root);
    grid.setRows([{ id: 1, sql: "SELECT * FROM orders WHERE id = 1" }]);
    const td = grid.root.querySelector<HTMLElement>("td[data-hint]") as HTMLElement;
    expect(td.title).toBe("");
    td.dispatchEvent(new MouseEvent("mouseenter"));
    expect(open()).toBeNull();
    vi.advanceTimersByTime(400);
    expect(open()?.textContent).toBe("SELECT * FROM orders WHERE id = 1");
    expect(open()?.getAttribute("role")).toBe("tooltip");
    expect(open()?.getAttribute("popover")).toBe("hint");
    // sair da célula para cima da dica não a fecha
    td.dispatchEvent(new MouseEvent("mouseleave"));
    open()?.dispatchEvent(new MouseEvent("mouseenter"));
    vi.advanceTimersByTime(400);
    expect(open()).not.toBeNull();
    document.dispatchEvent(new KeyboardEvent("keydown", { key: "Escape" }));
    expect(open()).toBeNull();
  });

  it("Pelo teclado, a linha escolhida com as setas mostra a consulta inteira", () => {
    type Row = { id: number; sql: string };
    const grid = createDataGrid<Row>({
      id: "h2",
      columns: [{ key: "sql", label: "clients.col.query", value: (r) => r.sql.slice(0, 5), hint: (r) => r.sql }],
      rowKey: (r) => String(r.id),
    });
    document.body.append(grid.root);
    grid.setRows([
      { id: 1, sql: "SELECT 1 FROM a" },
      { id: 2, sql: "SELECT 2 FROM b" },
    ]);
    const table = grid.root.querySelector("table") as HTMLTableElement;
    table.dispatchEvent(new KeyboardEvent("keydown", { key: "ArrowDown", bubbles: true }));
    expect(open()?.textContent).toBe("SELECT 1 FROM a");
    table.dispatchEvent(new KeyboardEvent("keydown", { key: "ArrowDown", bubbles: true }));
    expect(open()?.textContent).toBe("SELECT 2 FROM b");
    table.dispatchEvent(new FocusEvent("focusout", { relatedTarget: document.body }));
    expect(open()).toBeNull();
  });

  it("A dica não vira nome (aria-describedby) e não apaga uma descrição do próprio controle", () => {
    const hint = createHint();
    const button = el("button", undefined, "Copiar");
    button.setAttribute("aria-describedby", "outra");
    document.body.append(button);
    hint.showFor(button, "texto");
    expect(button.getAttribute("aria-describedby")).toBe("outra");
    expect(button.hasAttribute("aria-labelledby")).toBe(false);
    hint.hide();
    expect(button.getAttribute("aria-describedby")).toBe("outra");
  });

  it("Aba indisponível é pulada pelas setas", () => {
    const tabs = ["a", "b", "c"].map((n) => {
      const b = el("button", undefined, n);
      b.setAttribute("role", "tab");
      return b;
    });
    tabs[0]?.setAttribute("aria-selected", "true");
    markUnavailable(tabs[1] as HTMLElement, "sem privilégio");
    const list = el("div", undefined, ...tabs);
    document.body.append(list);
    setupTabs(list);
    tabs[0]?.focus();
    tabs[0]?.dispatchEvent(new KeyboardEvent("keydown", { key: "ArrowRight", bubbles: true }));
    expect(document.activeElement).toBe(tabs[2]);
  });
});
