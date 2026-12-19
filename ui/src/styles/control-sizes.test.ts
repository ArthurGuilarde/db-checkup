import { readdirSync, readFileSync } from "node:fs";
import { join } from "node:path";
import { describe, expect, it } from "vitest";

// Regras de acabamento que o jsdom não enxerga (ele não aplica CSS), conferidas no texto do CSS.
const dir = __dirname;
const css = readdirSync(dir)
  .filter((name) => name.endsWith(".css"))
  .map((name) => readFileSync(join(dir, name), "utf8"))
  .join("\n")
  .replace(/\/\*[\s\S]*?\*\//g, "");

/** Corpo de cada regra cujo seletor (uma das partes separadas por vírgula) é exatamente `selector`. */
function bodies(selector: string): string[] {
  const out: string[] = [];
  for (const match of css.matchAll(/([^{}]+)\{([^{}]*)\}/g)) {
    const selectors = ((match[1] ?? "").split(";").at(-1) ?? "").split(",").map((s) => s.trim());
    if (selectors.includes(selector)) out.push(match[2] ?? "");
  }
  return out;
}

const declares = (selector: string, pattern: RegExp): boolean => bodies(selector).some((body) => pattern.test(body));

describe("altura dos controles", () => {
  it("O tema define as alturas e os botões e campos usam essas alturas", () => {
    expect(declares(":root", /--control-h:\s*32px/)).toBe(true);
    expect(declares(":root", /--control-h-sm:\s*28px/)).toBe(true);
    expect(declares(":root", /--control-h-xs:\s*24px/)).toBe(true);
    expect(declares(".btn", /min-height:\s*var\(--control-h\)/)).toBe(true);
    expect(declares(".btn-small", /min-height:\s*var\(--control-h-sm\)/)).toBe(true);
    expect(declares(".field-input", /min-height:\s*var\(--control-h\)/)).toBe(true);
    expect(declares(".dg-table .btn-small", /min-height:\s*var\(--control-h-xs\)/)).toBe(true);
  });

  it("Na barra da grade, seletor de página e botões de página têm a altura do botão pequeno", () => {
    expect(declares(".dg-size", /height:\s*var\(--control-h-sm\)/)).toBe(true);
    expect(declares(".dg-prev", /height:\s*var\(--control-h-sm\)/)).toBe(true);
    expect(declares(".btn-quiet", /background:\s*transparent/)).toBe(true);
  });
});

describe("atributo hidden", () => {
  it.each([".btn[hidden]", ".am-filters[hidden]", ".am-actions[hidden]", ".am-export[hidden]"])(
    "%s some mesmo com display próprio",
    (selector) => {
      expect(declares(selector, /display:\s*none/)).toBe(true);
    },
  );
});

describe("caixa da grade", () => {
  it("O invólucro antigo não desenha uma segunda borda em volta da grade", () => {
    expect(declares(".ti-table-wrap:has(> .data-grid)", /border:\s*0/)).toBe(true);
    expect(declares(".data-grid[data-pages=\"one\"] .dg-prev", /display:\s*none/)).toBe(true);
  });
});
