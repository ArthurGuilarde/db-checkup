import { describe, expect, it, vi } from "vitest";
import { attachSideResizer, clampSideWidth, SIDE_MIN_PX } from "./side-resizer";

describe("largura da coluna lateral do ER", () => {
  it("clampSideWidth respeita o mínimo e deixa o diagrama à vista", () => {
    expect(clampSideWidth(50, 1400)).toBe(SIDE_MIN_PX);
    expect(clampSideWidth(500, 1400)).toBe(500);
    expect(clampSideWidth(5000, 1400)).toBe(1240);
  });

  it("arrastar a borda alarga, fica lembrada e o duplo clique volta ao padrão", () => {
    vi.stubGlobal("innerWidth", 1400);
    const column = document.createElement("div");
    const bar = attachSideResizer(column, "teste-side");
    bar.dispatchEvent(new MouseEvent("mousedown", { clientX: 260, bubbles: true }));
    document.dispatchEvent(new MouseEvent("mousemove", { clientX: 460 }));
    document.dispatchEvent(new MouseEvent("mouseup"));
    expect(column.style.getPropertyValue("--side-width")).toBe("460px");
    const again = document.createElement("div");
    attachSideResizer(again, "teste-side");
    expect(again.style.getPropertyValue("--side-width")).toBe("460px");
    bar.dispatchEvent(new MouseEvent("dblclick"));
    expect(column.style.getPropertyValue("--side-width")).toBe("");
  });
});
