import { describe, expect, it } from "vitest";
import { isBlankValue, joinTechNames } from "./tech";

const text = (parts: (Node | string)[]) => parts.map((p) => (typeof p === "string" ? p : p.textContent)).join("");

describe("Partes vazias de um valor composto", () => {
  it("Vazio, só espaço, nulo e '—' contam como vazios", () => {
    expect([undefined, null, "", "  ", "—", " — "].every((v) => isBlankValue(v))).toBe(true);
    expect(isBlankValue("0")).toBe(false);
    expect(isBlankValue("psql")).toBe(false);
  });

  it("Junta só as partes preenchidas, e usa '—' quando nenhuma está", () => {
    expect(text(joinTechNames(["10.0.0.5", "", "shop"]))).toBe("10.0.0.5 · shop");
    expect(text(joinTechNames(["—", "shop"]))).toBe("shop");
    expect(text(joinTechNames(["", null, undefined]))).toBe("—");
  });
});
