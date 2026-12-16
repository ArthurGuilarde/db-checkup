import { afterEach, describe, expect, it, vi } from "vitest";
import { schemaResult } from "../test/fixtures";
import { setLanguage } from "../i18n";
import { createErCanvas, MAX_ZOOM, MIN_ZOOM } from "./er-canvas";

function must<T>(value: T | undefined | null): T {
  if (value === undefined || value === null) throw new Error("valor esperado não encontrado");
  return value;
}

afterEach(() => {
  setLanguage("pt");
  document.body.replaceChildren();
});

const schema = schemaResult().schema;

function setup(options = {}) {
  const canvas = createErCanvas(options);
  document.body.append(canvas.root);
  canvas.setSchema(schema.tables, schema.relations);
  return canvas;
}

function pointer(target: Element, type: string, x: number, y: number, button = 0): void {
  target.dispatchEvent(new MouseEvent(type, { bubbles: true, clientX: x, clientY: y, button }));
}

const card = (canvas: ReturnType<typeof setup>, name: string) =>
  canvas.root.querySelector<HTMLElement>(`.er-card[data-key="public.${name}"]`) as HTMLElement;

describe("canvas do diagrama ER", () => {
  it("mostra um cartão por tabela, com colunas e marcas de chave", () => {
    const canvas = setup();
    expect(canvas.root.querySelectorAll(".er-card")).toHaveLength(4);
    const orders = card(canvas, "orders");
    expect(orders.querySelector(".er-card-name")?.textContent).toBe("orders");
    const cols = [...orders.querySelectorAll(".er-col")].map((c) => [
      c.querySelector(".er-col-badge")?.textContent,
      c.querySelector(".er-col-name")?.textContent,
      c.querySelector(".er-col-type")?.textContent,
    ]);
    expect(cols).toEqual([
      ["PK", "id", "bigint"],
      ["FK", "customer_id", "bigint"],
      ["", "status", "text"],
    ]);
  });

  it("corta tabelas com muitas colunas e avisa quantas faltam, nos dois idiomas", () => {
    const wide = { ...must(schema.tables[0]), name: "wide", columns: Array.from({ length: 20 }, (_, i) => ({ ...must(must(schema.tables[0]).columns[0]), name: `c${i}` })) };
    const canvas = createErCanvas();
    document.body.append(canvas.root);
    canvas.setSchema([wide], []);
    expect(canvas.root.querySelectorAll(".er-col")).toHaveLength(15);
    expect(canvas.root.querySelector(".er-col-more")?.textContent).toBe("+6 colunas");
    setLanguage("en");
    expect(canvas.root.querySelector(".er-col-more")?.textContent).toBe("+6 columns");
  });

  it("dá um layout automático: pai à esquerda do filho, sem relação abaixo", () => {
    const canvas = setup();
    const p = canvas.positions();
    expect(must(p["public.customers"])[0]).toBeLessThan(must(p["public.orders"])[0]);
    expect(must(p["public.orders"])[0]).toBeLessThan(must(p["public.order_items"])[0]);
    expect(must(p["public.audit_log"])[1]).toBeGreaterThan(must(p["public.customers"])[1]);
  });

  it("usa as posições salvas e deixa o layout automático só para o que falta", () => {
    const canvas = createErCanvas();
    canvas.setSchema(schema.tables, schema.relations, { "public.orders": [500, 600], "public.sumida": [1, 1] });
    expect(canvas.positions()["public.orders"]).toEqual([500, 600]);
    expect(Object.keys(canvas.positions())).not.toContain("public.sumida");
    expect(canvas.positions()["public.customers"]).toEqual([0, 0]);
  });

  it("arrastar um cartão move só ele, no ritmo do zoom, e avisa para salvar", () => {
    const onMove = vi.fn();
    const canvas = setup({ onMove });
    canvas.setView({ x: 0, y: 0, k: 0.5 });
    const before = must(canvas.positions()["public.orders"]);
    const header = card(canvas, "orders").querySelector(".er-card-header") as HTMLElement;
    pointer(header, "pointerdown", 100, 100);
    pointer(header, "pointermove", 140, 120);
    pointer(header, "pointerup", 140, 120);
    expect(canvas.positions()["public.orders"]).toEqual([before[0] + 80, before[1] + 40]);
    expect(canvas.positions()["public.customers"]).toEqual([0, 0]);
    expect(onMove).toHaveBeenCalledTimes(1);
    expect(must(onMove.mock.calls[0])[0]["public.orders"]).toEqual([before[0] + 80, before[1] + 40]);
    expect(card(canvas, "orders").style.transform).toContain(`${before[0] + 80}px`);
  });

  it("arrastar o fundo move a área; clicar nele limpa a seleção", () => {
    const onSelect = vi.fn();
    const canvas = setup({ onSelect });
    canvas.setView({ x: 10, y: 10, k: 1 });
    const viewport = canvas.root.querySelector(".er-viewport") as HTMLElement;
    pointer(viewport, "pointerdown", 0, 0);
    pointer(viewport, "pointermove", 30, 50);
    pointer(viewport, "pointerup", 30, 50);
    expect(canvas.view()).toEqual({ x: 40, y: 60, k: 1 });
    expect(onSelect).not.toHaveBeenCalled();
    pointer(card(canvas, "orders"), "pointerdown", 5, 5);
    pointer(card(canvas, "orders"), "pointerup", 5, 5);
    expect(onSelect).toHaveBeenLastCalledWith("public.orders");
    expect(canvas.selected()).toBe("public.orders");
    expect(card(canvas, "orders").classList.contains("selected")).toBe(true);
    pointer(viewport, "pointerdown", 900, 900);
    pointer(viewport, "pointerup", 900, 900);
    expect(onSelect).toHaveBeenLastCalledWith(null);
    expect(canvas.selected()).toBeNull();
  });

  it("clicar num cartão sem mexer não conta como mover", () => {
    const onMove = vi.fn();
    const canvas = setup({ onMove });
    pointer(card(canvas, "orders"), "pointerdown", 5, 5);
    pointer(card(canvas, "orders"), "pointermove", 6, 5);
    pointer(card(canvas, "orders"), "pointerup", 6, 5);
    expect(onMove).not.toHaveBeenCalled();
  });

  it("rolar dá zoom ao redor do cursor e respeita os limites", () => {
    const canvas = setup();
    const viewport = canvas.root.querySelector(".er-viewport") as HTMLElement;
    canvas.setView({ x: 0, y: 0, k: 1 });
    viewport.dispatchEvent(new WheelEvent("wheel", { deltaY: -200, clientX: 100, clientY: 100, bubbles: true, cancelable: true }));
    const view = canvas.view();
    expect(view.k).toBeGreaterThan(1);
    // o ponto do mundo sob o cursor continua sob o cursor
    expect((100 - view.x) / view.k).toBeCloseTo(100, 5);
    for (let i = 0; i < 50; i++) canvas.zoomBy(2);
    expect(canvas.view().k).toBe(MAX_ZOOM);
    for (let i = 0; i < 50; i++) canvas.zoomBy(0.5);
    expect(canvas.view().k).toBe(MIN_ZOOM);
  });

  it("ajustar à tela mostra todas as tabelas dentro da área", () => {
    const canvas = setup();
    canvas.setView({ x: 5000, y: 5000, k: 2 });
    (canvas.root.querySelector('[data-action="er-fit"]') as HTMLElement).click();
    const { x, y, k } = canvas.view();
    expect(k).toBeLessThanOrEqual(1);
    for (const [px, py] of Object.values(canvas.positions())) {
      expect(px * k + x).toBeGreaterThanOrEqual(0);
      expect(py * k + y).toBeGreaterThanOrEqual(0);
      expect(px * k + x + 260 * k).toBeLessThanOrEqual(1000);
      expect(py * k + y).toBeLessThanOrEqual(700);
    }
  });

  it("os botões de zoom aproximam e afastam", () => {
    const canvas = setup();
    canvas.setView({ x: 0, y: 0, k: 1 });
    (canvas.root.querySelector('[data-action="er-zoom-in"]') as HTMLElement).click();
    expect(canvas.view().k).toBeCloseTo(1.25);
    (canvas.root.querySelector('[data-action="er-zoom-out"]') as HTMLElement).click();
    expect(canvas.view().k).toBeCloseTo(1);
  });

  it("o minimapa desenha as tabelas e a janela, e clicar nele leva a janela até lá", () => {
    const canvas = setup();
    const mini = canvas.root.querySelector(".er-minimap") as unknown as SVGElement;
    expect(mini.querySelectorAll(".er-mini-card")).toHaveLength(4);
    expect(mini.querySelectorAll(".er-mini-view")).toHaveLength(1);
    canvas.setView({ x: 0, y: 0, k: 1 });
    const before = canvas.view();
    pointer(mini as unknown as Element, "pointerdown", 10, 10);
    pointer(mini as unknown as Element, "pointerup", 10, 10);
    expect(canvas.view().x).not.toBe(before.x);
    canvas.select("public.orders");
    expect(mini.querySelectorAll(".er-mini-card.selected")).toHaveLength(1);
  });

  it("focus centraliza a tabela e reorganizar volta ao layout automático", () => {
    const canvas = setup();
    canvas.focus("public.orders");
    const [x, y] = must(canvas.positions()["public.orders"]);
    const view = canvas.view();
    expect(x * view.k + view.x + (260 * view.k) / 2).toBeCloseTo(500, 0);
    expect(y * view.k + view.y).toBeGreaterThan(0);
    canvas.setSchema(schema.tables, schema.relations, { "public.orders": [9000, 9000] });
    expect(canvas.positions()["public.orders"]).toEqual([9000, 9000]);
    const reset = canvas.resetLayout();
    expect(reset["public.orders"]).not.toEqual([9000, 9000]);
  });

  it("trocar o esquema limpa o que havia", () => {
    const canvas = setup();
    canvas.setSchema([], []);
    expect(canvas.root.querySelectorAll(".er-card")).toHaveLength(0);
    expect(canvas.root.querySelectorAll(".er-mini-card")).toHaveLength(0);
  });

  it("os botões têm nome acessível nos dois idiomas", () => {
    const canvas = setup();
    const fit = canvas.root.querySelector('[data-action="er-fit"]') as HTMLElement;
    expect(fit.getAttribute("aria-label")).toBe("Ajustar à tela");
    setLanguage("en");
    expect(fit.getAttribute("aria-label")).toBe("Fit to screen");
  });

  describe("relações em pé de galinha", () => {
    const rel = (canvas: ReturnType<typeof setup>, name: string) =>
      canvas.root.querySelector<SVGElement>(`.er-rel[data-relation="${name}"]`) as SVGElement;

    it("desenha uma linha por chave estrangeira, ligando as duas tabelas", () => {
      const canvas = setup();
      expect(canvas.root.querySelectorAll(".er-rel")).toHaveLength(2);
      const line = must(rel(canvas, "orders_customer_fkey").querySelector(".er-edge")).getAttribute("d");
      const p = canvas.positions();
      const orders = must(p["public.orders"]);
      const customers = must(p["public.customers"]);
      // filho (orders) à direita do pai: sai pela esquerda do filho e entra pela direita do pai
      expect(line).toContain(`M ${orders[0]} ${orders[1] + 38 + 22 + 11}`);
      expect(line).toContain(`${customers[0] + 260} ${customers[1] + 38 + 11}`);
    });

    it("traz a cardinalidade nas pontas: pai obrigatório, filho zero ou muitos", () => {
      const canvas = setup();
      const ends = rel(canvas, "orders_customer_fkey").querySelectorAll(".er-end");
      const [child, parent] = [must(ends[0]).getAttribute("d"), must(ends[1]).getAttribute("d")];
      expect(child?.match(/M/g)).toHaveLength(3); // pé de galinha: três dentes
      expect(parent?.match(/M/g)).toHaveLength(2); // duas barras: um e só um
      const circles = rel(canvas, "orders_customer_fkey").querySelectorAll(".er-end-circle:not([display])");
      expect(circles).toHaveLength(1); // círculo só no lado filho
    });

    it("pai opcional ou filho único mudam as pontas", () => {
      const relations = schema.relations.map((r, i) => ({ ...r, parent_optional: i === 0, child_many: i !== 1 }));
      const canvas = createErCanvas();
      document.body.append(canvas.root);
      canvas.setSchema(schema.tables, relations);
      const first = rel(canvas, "orders_customer_fkey");
      expect(first.querySelectorAll(".er-end-circle:not([display])")).toHaveLength(2);
      const second = rel(canvas, "items_order_fkey");
      // filho único: zero ou um (uma barra e círculo), pai obrigatório (duas barras)
      expect(second.querySelectorAll(".er-end-circle:not([display])")).toHaveLength(1);
      expect(must(second.querySelectorAll(".er-end")[0]).getAttribute("d")?.match(/M/g)).toHaveLength(1);
    });

    it("as linhas acompanham o cartão arrastado", () => {
      const canvas = setup();
      const before = must(rel(canvas, "orders_customer_fkey").querySelector(".er-edge")).getAttribute("d");
      const header = card(canvas, "orders").querySelector(".er-card-header") as HTMLElement;
      pointer(header, "pointerdown", 0, 0);
      pointer(header, "pointermove", 0, 90);
      pointer(header, "pointerup", 0, 90);
      const after = must(rel(canvas, "orders_customer_fkey").querySelector(".er-edge")).getAttribute("d");
      expect(after).not.toBe(before);
      // a outra relação, que não toca em orders como filho, também é refeita (orders é pai dela)
      expect(must(rel(canvas, "items_order_fkey").querySelector(".er-edge")).getAttribute("d")).toContain("C");
    });

    it("passar o mouse destaca a relação, os cartões e as colunas envolvidas", () => {
      const canvas = setup();
      const group = rel(canvas, "orders_customer_fkey");
      group.dispatchEvent(new MouseEvent("mouseenter"));
      expect(group.classList.contains("hover")).toBe(true);
      expect(card(canvas, "orders").classList.contains("related")).toBe(true);
      expect(card(canvas, "customers").classList.contains("related")).toBe(true);
      expect(card(canvas, "order_items").classList.contains("related")).toBe(false);
      const marked = [...canvas.root.querySelectorAll(".er-col-hl")].map((n) => (n as HTMLElement).dataset.column);
      expect(marked.sort()).toEqual(["customer_id", "id"]);
      group.dispatchEvent(new MouseEvent("mouseleave"));
      expect(canvas.root.querySelectorAll(".er-col-hl")).toHaveLength(0);
      expect(canvas.root.querySelectorAll(".related")).toHaveLength(0);
    });

    it("ignora relação com tabela que não está no diagrama", () => {
      const canvas = createErCanvas();
      canvas.setSchema(schema.tables.slice(0, 1), schema.relations);
      expect(canvas.root.querySelectorAll(".er-rel")).toHaveLength(0);
    });

    it("auto-relação não quebra", () => {
      const canvas = createErCanvas();
      const table = must(schema.tables[0]);
      canvas.setSchema([table], [
        { ...must(schema.relations[0]), child_table: "customers", child_columns: ["name"], parent_table: "customers", parent_columns: ["id"] },
      ]);
      expect(canvas.root.querySelectorAll(".er-rel")).toHaveLength(1);
    });

    it("a legenda explica a notação nos dois idiomas", () => {
      const canvas = setup();
      const items = [...canvas.root.querySelectorAll(".er-legend-item")].map((n) => n.textContent);
      expect(items).toEqual(["Um e só um (obrigatório)", "Zero ou um (opcional)", "Zero ou muitos"]);
      setLanguage("en");
      expect([...canvas.root.querySelectorAll(".er-legend-item")].map((n) => n.textContent)).toEqual([
        "One and only one (required)",
        "Zero or one (optional)",
        "Zero or many",
      ]);
      expect(canvas.root.querySelector(".er-legend summary")?.textContent).toBe("Legend");
    });
  });

  describe("destaque da busca", () => {
    it("esmaece o que não casou, realça o que casou e as colunas", () => {
      const canvas = setup();
      canvas.setMatches(new Map([["public.orders", ["customer_id"]]]));
      expect(card(canvas, "orders").classList.contains("search-hit")).toBe(true);
      expect(card(canvas, "orders").classList.contains("dimmed")).toBe(false);
      expect(card(canvas, "customers").classList.contains("dimmed")).toBe(true);
      const matched = [...card(canvas, "orders").querySelectorAll(".col-match")].map((n) => (n as HTMLElement).dataset.column);
      expect(matched).toEqual(["customer_id"]);
      // relação com uma ponta esmaecida também esmaece
      expect(canvas.root.querySelector('.er-rel[data-relation="orders_customer_fkey"]')?.classList.contains("dimmed")).toBe(true);
      canvas.setMatches(null);
      expect(canvas.root.querySelectorAll(".dimmed, .search-hit, .col-match")).toHaveLength(0);
    });

    it("mantém as duas pontas visíveis quando as duas tabelas casaram", () => {
      const canvas = setup();
      canvas.setMatches(new Map([["public.orders", []], ["public.customers", []]]));
      expect(canvas.root.querySelector('.er-rel[data-relation="orders_customer_fkey"]')?.classList.contains("dimmed")).toBe(false);
      expect(canvas.root.querySelector('.er-rel[data-relation="items_order_fkey"]')?.classList.contains("dimmed")).toBe(true);
    });
  });
});
