import { describe, expect, it } from "vitest";
import { diffTexts, sameText } from "./tracking-diff";

function must<T>(value: T | null | undefined): T {
  if (value === null || value === undefined) throw new Error("valor ausente");
  return value;
}

describe("o que mudou entre as versões", () => {
  it("Marca só o que é novo na atual e o que saiu da anterior", () => {
    const out = diffTexts("SELECT a FROM t WHERE x = ?", "SELECT a FROM t FORCE INDEX (ix) WHERE x = ?");
    expect(out.after.filter((p) => p.changed).map((p) => p.text.trim())).toEqual(["FORCE INDEX (ix)"]);
    expect(out.before.some((p) => p.changed)).toBe(false);
    expect(out.after.map((p) => p.text).join("")).toBe("SELECT a FROM t FORCE INDEX (ix) WHERE x = ?");
    const removed = diffTexts("SELECT * FROM t", "SELECT a FROM t");
    expect(removed.before.filter((p) => p.changed).map((p) => p.text)).toEqual(["*"]);
  });

  it("Textos iguais, só com espaços diferentes, são o mesmo", () => {
    expect(sameText("SELECT  1\nFROM t", "SELECT 1 FROM t")).toBe(true);
    expect(sameText("SELECT 1", "SELECT 2")).toBe(false);
  });

  it("Texto enorme não trava: aparece inteiro como mudado", () => {
    const big = Array.from({ length: 2000 }, (_, i) => `c${i}`).join(" ");
    const out = diffTexts(big, `${big} x`);
    expect(out.after).toHaveLength(1);
    expect(must(out.after[0]).changed).toBe(true);
  });
});
