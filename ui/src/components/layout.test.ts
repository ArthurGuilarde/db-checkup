import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { inspectInLayout } from "./inspection";
import { withoutReveal } from "./reveal";
import { clampPanelWidth, createLayout, GRID_MIN_PX, PANEL_MIN_PX } from "./layout";

function click(root: HTMLElement, selector: string): void {
  const target = root.querySelector<HTMLElement>(selector);
  if (!target) throw new Error(`não achei ${selector}`);
  target.click();
}

beforeEach(() => {
  stubNarrow(false); // o jsdom tem 1024 px de largura: sem isto o layout nasceria estreito
});

afterEach(() => {
  vi.unstubAllGlobals();
  window.localStorage.clear();
});

function stubNarrow(narrow: boolean): { fire(narrow: boolean): void } {
  const listeners: ((event: { matches: boolean }) => void)[] = [];
  vi.stubGlobal(
    "matchMedia",
    vi.fn(() => ({
      matches: narrow,
      addEventListener: (_: string, listener: (event: { matches: boolean }) => void) => listeners.push(listener),
    })),
  );
  return { fire: (matches) => listeners.forEach((listener) => listener({ matches })) };
}

describe("createLayout", () => {
  it("Começa com o painel fechado e abre e fecha pelo botão da barra superior", () => {
    const layout = createLayout();
    expect(layout.isPanelOpen()).toBe(false);
    expect(layout.panel.hidden).toBe(true);
    click(layout.root, '[data-action="toggle-panel"]');
    expect(layout.isPanelOpen()).toBe(true);
    click(layout.root, '[data-action="toggle-panel"]');
    expect(layout.isPanelOpen()).toBe(false);
  });

  it("Abre sozinho quando um item é selecionado", () => {
    const layout = createLayout();
    expect(layout.isPanelOpen()).toBe(false);
    inspectInLayout(layout, () => ({ kind: "table", title: "orders", fields: [], findings: [] }));
    expect(layout.isPanelOpen()).toBe(true);
    expect(layout.panel.textContent).toContain("orders");
  });

  it("numa leitura nova (withoutReveal) troca o conteúdo sem abrir o painel", () => {
    const layout = createLayout();
    withoutReveal(() => inspectInLayout(layout, () => ({ kind: "table", title: "orders", fields: [], findings: [] })));
    expect(layout.isPanelOpen()).toBe(false);
    expect(layout.panel.textContent).toContain("orders");
    inspectInLayout(layout, () => ({ kind: "table", title: "items", fields: [], findings: [] }));
    expect(layout.isPanelOpen()).toBe(true);
  });

  it("fecha o painel pelo botão do próprio painel", () => {
    const layout = createLayout();
    layout.setPanelOpen(true);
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

  it("recolhe o menu lateral para ícones, com dica no nome, e expande de volta", () => {
    window.localStorage.clear();
    const layout = createLayout();
    expect(layout.isSidebarCollapsed()).toBe(false);
    click(layout.root, '[data-action="toggle-sidebar"]');
    expect(layout.isSidebarCollapsed()).toBe(true);
    expect(layout.sidebar.classList.contains("sidebar-collapsed")).toBe(true);
    const items = layout.sidebar.querySelectorAll<HTMLElement>(".nav-item");
    expect(items.length).toBeGreaterThanOrEqual(6);
    for (const item of items) {
      expect(item.title).not.toBe("");
      expect(item.getAttribute("aria-label")).toBe(item.title);
      expect(item.querySelector("svg")).not.toBeNull();
    }
    expect(layout.root.querySelector('[data-action="toggle-sidebar"]')?.getAttribute("aria-expanded")).toBe("false");
    click(layout.root, '[data-action="toggle-sidebar"]');
    expect(layout.isSidebarCollapsed()).toBe(false);
  });

  it("lembra o menu recolhido entre execuções", () => {
    window.localStorage.clear();
    click(createLayout().root, '[data-action="toggle-sidebar"]');
    expect(createLayout().isSidebarCollapsed()).toBe(true);
    window.localStorage.clear();
    expect(createLayout().isSidebarCollapsed()).toBe(false);
  });

  it("alterna entre tela cheia e janela e lembra a escolha", () => {
    const layout = createLayout();
    expect(layout.isFullWidth()).toBe(true);
    expect(layout.root.dataset.width).toBe("full");
    click(layout.root, '[data-action="toggle-width"]');
    expect(layout.isFullWidth()).toBe(false);
    expect(layout.root.dataset.width).toBe("window");
    expect(createLayout().root.dataset.width).toBe("window");
    click(layout.root, '[data-action="toggle-width"]');
    expect(createLayout().root.dataset.width).toBe("full");
  });

  it("abaixo de 1100 px o menu vira ícones e a Inspeção abre fechada, como sobreposição", () => {
    const media = stubNarrow(true);
    const layout = createLayout();
    expect(layout.root.classList.contains("layout-narrow")).toBe(true);
    expect(layout.isSidebarCollapsed()).toBe(true);
    expect(layout.isPanelOpen()).toBe(false);
    click(layout.root, '[data-action="toggle-panel"]');
    expect(layout.isPanelOpen()).toBe(true);
    media.fire(false);
    expect(layout.root.classList.contains("layout-narrow")).toBe(false);
    expect(layout.isSidebarCollapsed()).toBe(false);
    expect(layout.isPanelOpen()).toBe(true);
    media.fire(true);
    expect(layout.isPanelOpen()).toBe(false);
  });

  it("em largura estreita o recolhimento automático não vira preferência salva", () => {
    stubNarrow(true);
    createLayout();
    expect(window.localStorage.getItem("dbcheckup.ui.sidebar")).toBeNull();
  });

  it("mostra sempre no topo a conexão ativa, com aviso de modo seguro desligado", () => {
    const layout = createLayout();
    const chip = (): HTMLElement => layout.root.querySelector(".active-chip") as HTMLElement;
    expect(chip().textContent).toContain("Nenhuma conexão ativa");
    layout.active.describe([
      { id: 1, name: "Loja", engine: "postgresql", server_version: "17.2", safe_mode: true } as never,
      { id: 2, name: "Blog", engine: "mysql", server_version: "8.4.1", safe_mode: false } as never,
    ]);
    layout.active.set(1);
    expect(chip().textContent).toContain("Loja");
    expect(chip().textContent).toContain("17.2");
    expect(chip().dataset.safe).toBe("true");
    layout.active.set(2);
    expect(chip().textContent).toContain("Blog");
    expect(chip().textContent).toContain("modo seguro desligado");
    expect(chip().dataset.safe).toBe("false");
  });

  it("clicar no destaque do topo leva à tela de Conexões", () => {
    const layout = createLayout();
    layout.setActiveNav("diagnostics");
    let clicked = false;
    layout.sidebar.addEventListener("open-connections", () => (clicked = true));
    click(layout.root, '[data-action="open-connections"]');
    expect(clicked).toBe(true);
    expect(layout.getActiveNav()).toBe("connections");
  });
});

describe("Largura da Inspeção", () => {
  const drag = (layout: ReturnType<typeof createLayout>, dx: number): void => {
    const bar = layout.root.querySelector<HTMLElement>('[data-action="resize-panel"]');
    if (!bar) throw new Error("sem alça");
    bar.dispatchEvent(new MouseEvent("mousedown", { clientX: 500, bubbles: true }));
    document.dispatchEvent(new MouseEvent("mousemove", { clientX: 500 + dx }));
    document.dispatchEvent(new MouseEvent("mouseup"));
  };

  it("clampPanelWidth respeita mínimo e a grade, e deixa alargar até quase a tela", () => {
    expect(clampPanelWidth(100, 1600)).toBe(PANEL_MIN_PX);
    expect(clampPanelWidth(5000, 1600)).toBe(1600 - GRID_MIN_PX); // quase a tela toda
    expect(clampPanelWidth(1200, 1600)).toBe(1200);
    expect(clampPanelWidth(700, 900)).toBe(700);
    expect(clampPanelWidth(5000, 900)).toBe(900 - GRID_MIN_PX);
    expect(clampPanelWidth(10, 100)).toBe(PANEL_MIN_PX);
  });

  it("arrastar a borda muda a largura e ela fica lembrada", () => {
    vi.stubGlobal("innerWidth", 1600);
    const layout = createLayout();
    document.body.append(layout.root);
    drag(layout, -100); // para a esquerda alarga
    const width = layout.panel.style.getPropertyValue("--panel-width");
    expect(width).toBe("484px"); // jsdom mede 0: parte do padrão de 384 px
    expect(window.localStorage.getItem("dbcheckup.ui.panel-width")).toBe("484");
    const again = createLayout();
    expect(again.panel.style.getPropertyValue("--panel-width")).toBe("484px");
    layout.root.remove();
  });

  it("duplo clique na borda volta ao padrão", () => {
    vi.stubGlobal("innerWidth", 1600);
    const layout = createLayout();
    drag(layout, -50);
    layout.root.querySelector<HTMLElement>('[data-action="resize-panel"]')?.dispatchEvent(new MouseEvent("dblclick", { bubbles: true }));
    expect(layout.panel.style.getPropertyValue("--panel-width")).toBe("");
    expect(createLayout().panel.style.getPropertyValue("--panel-width")).toBe("");
  });
});
