import { describe, expect, it } from "vitest";
import { endKinds, endShape, route } from "./er-edges";
import { CARD_WIDTH } from "./er-layout";

const box = (x: number, y = 0, rowY = 30) => ({ x, y, rowY });

describe("route", () => {
  it("sai pela direita do filho e entra pela esquerda do pai quando o pai está à frente", () => {
    const r = route(box(0), box(CARD_WIDTH + 200, 100), false);
    expect(r.start).toEqual({ x: CARD_WIDTH, y: 30, out: 1 });
    expect(r.end).toEqual({ x: CARD_WIDTH + 200, y: 130, out: -1 });
    expect(r.d.startsWith(`M ${CARD_WIDTH} 30 C`)).toBe(true);
  });

  it("inverte os lados quando o pai está atrás", () => {
    const r = route(box(CARD_WIDTH + 200), box(0), false);
    expect(r.start.out).toBe(-1);
    expect(r.start.x).toBe(CARD_WIDTH + 200);
    expect(r.end).toMatchObject({ x: CARD_WIDTH, out: 1 });
  });

  it("cartões um sobre o outro saem pela esquerda dos dois", () => {
    const r = route(box(0), box(50, 400), false);
    expect([r.start.out, r.end.out]).toEqual([-1, -1]);
  });

  it("auto-relação faz uma volta pela direita do próprio cartão", () => {
    const r = route(box(10, 0, 60), box(10, 0, 30), true);
    expect(r.start).toEqual({ x: 10 + CARD_WIDTH, y: 60, out: 1 });
    expect(r.end).toEqual({ x: 10 + CARD_WIDTH, y: 30, out: 1 });
  });
});

describe("endShape", () => {
  const anchor = { x: 100, y: 50, out: 1 as const };

  it("um e só um: duas barras", () => {
    const shape = endShape(anchor, "one");
    expect(shape.d).toBe("M 108 44 L 108 56 M 114 44 L 114 56");
    expect(shape.circle).toBeNull();
  });

  it("zero ou um: uma barra e um círculo mais afastado", () => {
    const shape = endShape(anchor, "zero-one");
    expect(shape.d).toBe("M 108 44 L 108 56");
    expect(shape.circle).toEqual({ cx: 117, cy: 50, r: 4.5 });
  });

  it("zero ou muitos: pé de galinha com a ponta no cartão e círculo", () => {
    const shape = endShape(anchor, "zero-many");
    // três dentes saindo do vértice, a 12 do cartão, até o cartão
    expect(shape.d).toBe("M 112 50 L 100 44 M 112 50 L 100 50 M 112 50 L 100 56");
    expect(shape.circle?.cx).toBe(120);
  });

  it("espelha para o lado esquerdo", () => {
    const shape = endShape({ x: 100, y: 50, out: -1 }, "one");
    expect(shape.d).toBe("M 92 44 L 92 56 M 86 44 L 86 56");
  });
});

describe("endKinds", () => {
  it("o pai é um (obrigatório ou opcional) e o filho é muitos, ou um se a chave for única", () => {
    expect(endKinds({ child_many: true, parent_optional: false })).toEqual({ child: "zero-many", parent: "one" });
    expect(endKinds({ child_many: true, parent_optional: true })).toEqual({ child: "zero-many", parent: "zero-one" });
    expect(endKinds({ child_many: false, parent_optional: false })).toEqual({ child: "zero-one", parent: "one" });
  });
});
