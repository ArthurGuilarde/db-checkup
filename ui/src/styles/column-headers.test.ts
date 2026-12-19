import { readdirSync, readFileSync } from "node:fs";
import { join } from "node:path";
import { describe, expect, it } from "vitest";

// O jsdom não aplica CSS; a regra dos títulos de coluna é conferida no texto do CSS.
const css = readdirSync(__dirname)
  .filter((name) => name.endsWith(".css"))
  .map((name) => readFileSync(join(__dirname, name), "utf8"))
  .join("\n")
  .replace(/\/\*[\s\S]*?\*\//g, "");

function bodies(selector: string): string[] {
  const out: string[] = [];
  for (const match of css.matchAll(/([^{}]+)\{([^{}]*)\}/g)) {
    const selectors = (match[1] ?? "").split(",").map((s) => s.trim().replace(/\s+/g, " "));
    if (selectors.includes(selector)) out.push(match[2] ?? "");
  }
  return out;
}

describe("Títulos de coluna", () => {
  it("Todas as tabelas do app centralizam o título da coluna na horizontal e na vertical", () => {
    for (const selector of [
      ".ti-table thead th",
      ".ti-table thead th.num",
      ".data-grid .dg-table thead th",
      ".client-history-table thead th.num",
      ".am-table thead th",
      ".sql-grid thead th",
      ".audit-trail-diff thead th",
    ]) {
      const body = bodies(selector).join(";");
      expect(body, selector).toMatch(/text-align:\s*center/);
      expect(body, selector).toMatch(/vertical-align:\s*middle/);
    }
    expect(bodies(".ti-table thead .ti-sort").join(";")).toMatch(/justify-content:\s*center/);
  });

  it("Nenhuma regra de cabeçalho alinha o título por baixo ou por cima", () => {
    for (const match of css.matchAll(/([^{}]+)\{([^{}]*)\}/g)) {
      if (!/thead/.test(match[1] ?? "")) continue;
      expect(match[2] ?? "", match[1]).not.toMatch(/vertical-align:\s*(bottom|top)/);
    }
  });
});

describe("Selo junto de outro valor na célula", () => {
  it("Selo e valor ficam numa linha, centralizados na altura um do outro", () => {
    for (const selector of [".cell-badge", ".dg-table td > span:has(> .severity)"]) {
      const body = bodies(selector).join(";");
      expect(body, selector).toMatch(/display:\s*inline-flex/);
      expect(body, selector).toMatch(/align-items:\s*center/);
      expect(body, selector).toMatch(/white-space:\s*nowrap/);
    }
    expect(bodies(".dg-table td .severity").join(";")).toMatch(/vertical-align:\s*middle/);
  });
});
