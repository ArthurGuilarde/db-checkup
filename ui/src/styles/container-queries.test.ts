import { readFileSync } from "node:fs";
import { join } from "node:path";
import { describe, expect, it } from "vitest";

// O jsdom não aplica CSS; as regras de container query são conferidas no texto do CSS.
const read = (name: string): string =>
  readFileSync(join(__dirname, name), "utf8").replace(/\/\*[\s\S]*?\*\//g, "");

/** Texto de dentro do bloco `@container <prelude> { ... }`, contando chaves. */
function containerBlock(css: string, prelude: RegExp): string | null {
  const match = new RegExp(`@container\\s+${prelude.source}\\s*\\{`).exec(css);
  if (!match) return null;
  let depth = 1;
  let i = match.index + match[0].length;
  const start = i;
  for (; i < css.length && depth > 0; i++) {
    if (css[i] === "{") depth++;
    else if (css[i] === "}") depth--;
  }
  return css.slice(start, i - 1);
}

describe("container queries", () => {
  it("A grade e a Inspeção são containers de largura e as regras delas usam @container", () => {
    const grid = read("grid.css");
    expect(grid).toMatch(/\.data-grid\s*\{\s*container:\s*grid\s*\/\s*inline-size;/);
    expect(containerBlock(grid, /grid \(max-width: \d+px\)/)).toMatch(/thead th\s*\{[^}]*white-space:\s*normal/);

    const inspection = read("inspection.css");
    expect(inspection).toMatch(/\.panel-body\s*\{\s*container:\s*inspection\s*\/\s*inline-size;/);
    const narrow = containerBlock(inspection, /inspection \(max-width: \d+px\)/) ?? "";
    expect(narrow).toMatch(/\.finding-summary\s*\{[^}]*grid-template-columns:\s*minmax\(0, 1fr\)/);
    expect(narrow).toMatch(/\.inspection-fields\s*\{[^}]*grid-template-columns:\s*minmax\(0, 1fr\)/);
  });

  it("Com pouco espaço, o texto de Problemas quebra em até duas linhas em vez de alargar a grade", () => {
    const block = containerBlock(read("grid.css"), /grid \(max-width: \d+px\)/) ?? "";
    expect(block).toMatch(/\.ti-quality-title\s*\{[^}]*white-space:\s*normal/);
    expect(block).toMatch(/\.ti-quality-title\s*\{[^}]*line-clamp:\s*2/);
    expect(block).toMatch(/\.ti-quality-title\s*\{[^}]*max-width:/);
  });

  it("A Comparativa usa @container no cartão em vez de @media pela janela", () => {
    const compare = read("compare.css");
    expect(compare).not.toMatch(/@media\s*\(max-width:\s*960px\)/);
    expect(containerBlock(compare, /\(max-width: \d+px\)/)).toMatch(/\.cmp-grid\s*\{[^}]*grid-template-columns:\s*minmax\(0, 1fr\)/);
  });
});

describe("Listas longas", () => {
  it("Os achados abaixo da dobra usam content-visibility: auto com tamanho reservado", () => {
    const css = read("diagnostics.css");
    expect(css).toMatch(/\.diag-findings > \.finding\s*\{[^}]*content-visibility:\s*auto;[^}]*contain-intrinsic-size:\s*auto \d+px/);
  });
});
