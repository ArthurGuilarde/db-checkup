import { readFileSync } from "node:fs";
import { join } from "node:path";
import { describe, expect, it } from "vitest";

// O jsdom não aplica CSS; o ritmo de espaçamento é conferido no texto do CSS.
const css = readFileSync(join(__dirname, "rhythm.css"), "utf8").replace(/\/\*[\s\S]*?\*\//g, "");
const app = readFileSync(join(__dirname, "..", "app.ts"), "utf8");

function body(selectorStart: string): string {
  const at = css.indexOf(selectorStart);
  if (at < 0) return "";
  return css.slice(css.indexOf("{", at) + 1, css.indexOf("}", at));
}

describe("Ritmo de espaçamento", () => {
  it("O espaço entre blocos é um token que cresce com a largura da janela", () => {
    expect(app).toContain('import "./styles/rhythm.css"');
    expect(body(":root")).toMatch(/--space-block:\s*clamp\(\s*12px,[^)]*vw[^)]*,\s*22px\)/);
    expect(body(":root")).toMatch(/--space-tight:\s*clamp\(/);
  });

  it("As abas do Diagnóstico empilham os blocos com esse token e sem margens próprias", () => {
    const start = css.indexOf(".diag-panel,");
    const selectors = css.slice(start, css.indexOf("{", start));
    const stack = body(".diag-panel,");
    for (const container of ['.diag-panel > [class*="-view"]', ".diag-panel .ti-body", ".diag-panel .loading-content", ".diag-output"]) {
      expect(selectors).toContain(container);
    }
    expect(stack).toMatch(/flex-direction:\s*column/);
    expect(stack).toMatch(/gap:\s*var\(--space-block\)/);
    expect(css).toMatch(/\)\s*>\s*:is\(\*, p\)\s*\{\s*margin-block:\s*0;/);
    expect(body(".ti-notes,")).toMatch(/gap:\s*var\(--space-tight\)/);
    expect(body(".audit-cards {")).toMatch(/gap:\s*var\(--space-block\)/);
  });
});
