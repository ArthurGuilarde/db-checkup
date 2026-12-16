import { describe, expect, it } from "vitest";
import { autoLayout, cardHeight, CARD_WIDTH, MAX_CARD_COLUMNS, ROW_HEIGHT } from "./er-layout";

const node = (key: string, columns = 3) => ({ key, columns });

describe("autoLayout", () => {
  it("coloca o pai à esquerda do filho", () => {
    const pos = autoLayout([node("a"), node("b"), node("c")], [["b", "a"], ["c", "b"]]);
    expect(pos.a?.[0]).toBe(0);
    expect(pos.b?.[0]).toBeGreaterThan(pos.a?.[0] ?? 0);
    expect(pos.c?.[0]).toBeGreaterThan(pos.b?.[0] ?? 0);
  });

  it("não deixa dois cartões da mesma coluna se sobreporem", () => {
    const pos = autoLayout([node("p", 2), node("x", 5), node("y", 5)], [["x", "p"], ["y", "p"]]);
    const [x, y] = [pos.x, pos.y];
    expect(x?.[0]).toBe(y?.[0]);
    const [top, bottom] = [x, y].sort((a, b) => (a?.[1] ?? 0) - (b?.[1] ?? 0));
    expect((top?.[1] ?? 0) + cardHeight(5)).toBeLessThanOrEqual(bottom?.[1] ?? 0);
  });

  it("sobrevive a ciclos e auto-relações", () => {
    const pos = autoLayout([node("a"), node("b")], [["a", "b"], ["b", "a"], ["a", "a"]]);
    expect(Object.keys(pos).sort()).toEqual(["a", "b"]);
  });

  it("põe as tabelas sem relação numa grade abaixo das ligadas", () => {
    const nodes = [node("a"), node("b"), ...["l1", "l2", "l3", "l4"].map((k) => node(k))];
    const pos = autoLayout(nodes, [["b", "a"]]);
    const linkedBottom = Math.max(pos.a?.[1] ?? 0, pos.b?.[1] ?? 0) + cardHeight(3);
    for (const key of ["l1", "l2", "l3", "l4"]) expect(pos[key]?.[1]).toBeGreaterThan(linkedBottom);
    // várias por linha
    expect(pos.l1?.[1]).toBe(pos.l2?.[1]);
    expect(pos.l2?.[0]).toBe(CARD_WIDTH + 40);
  });

  it("ignora relações com tabelas que não existem", () => {
    const pos = autoLayout([node("a")], [["a", "fantasma"]]);
    expect(pos.a).toEqual([0, 0]);
  });

  it("devolve vazio sem tabelas", () => {
    expect(autoLayout([], [])).toEqual({});
  });
});

describe("cardHeight", () => {
  it("cresce por coluna e para no limite, com uma linha de aviso", () => {
    expect(cardHeight(4) - cardHeight(3)).toBe(ROW_HEIGHT);
    expect(cardHeight(MAX_CARD_COLUMNS + 20)).toBe(cardHeight(MAX_CARD_COLUMNS + 1));
    expect(cardHeight(MAX_CARD_COLUMNS + 1) - cardHeight(MAX_CARD_COLUMNS)).toBe(ROW_HEIGHT);
  });
});
