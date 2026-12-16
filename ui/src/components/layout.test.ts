import { describe, expect, it } from "vitest";
import { createLayout } from "./layout";

function click(root: HTMLElement, selector: string): void {
  const target = root.querySelector<HTMLElement>(selector);
  if (!target) throw new Error(`não achei ${selector}`);
  target.click();
}

describe("createLayout", () => {
  it("começa com o painel aberto e recolhe pelo botão da barra superior", () => {
    const layout = createLayout();
    expect(layout.isPanelOpen()).toBe(true);
    click(layout.root, '[data-action="toggle-panel"]');
    expect(layout.isPanelOpen()).toBe(false);
    expect(layout.panel.hidden).toBe(true);
    click(layout.root, '[data-action="toggle-panel"]');
    expect(layout.isPanelOpen()).toBe(true);
  });

  it("fecha o painel pelo botão do próprio painel", () => {
    const layout = createLayout();
    click(layout.root, '[data-action="close-panel"]');
    expect(layout.isPanelOpen()).toBe(false);
    const toggle = layout.root.querySelector('[data-action="toggle-panel"]');
    expect(toggle?.getAttribute("aria-pressed")).toBe("false");
  });

  it("marca o item de navegação ativo", () => {
    const layout = createLayout();
    click(layout.root, '[data-nav="diagnostics"]');
    const current = layout.root.querySelectorAll('[aria-current="page"]');
    expect(current).toHaveLength(1);
    expect((current[0] as HTMLElement).dataset.nav).toBe("diagnostics");
  });

  it("mostra nome técnico em fonte monoespaçada", () => {
    const layout = createLayout();
    const tech = layout.main.querySelector("code.tech");
    expect(tech?.textContent).toBe("pg_stat_activity");
  });

  it("o painel mostra o conteúdo de uma tela e volta ao padrão ao trocar de item da navegação", () => {
    const layout = createLayout();
    const content = document.createElement("div");
    content.textContent = "detalhes da tabela";
    layout.setPanelContent(content);
    expect(layout.panel.textContent).toContain("detalhes da tabela");
    expect(layout.panel.textContent).not.toContain("Selecione um item");
    (layout.sidebar.querySelector('[data-nav="diagnostics"]') as HTMLElement).click();
    expect(layout.panel.textContent).toContain("Selecione um item");
    layout.setPanelContent(content);
    layout.setPanelContent(null);
    expect(layout.panel.textContent).toContain("Selecione um item");
  });
});
