import { readdirSync, readFileSync } from "node:fs";
import { join } from "node:path";
import { describe, expect, it } from "vitest";

// Uma chave faltando num CSS faz o navegador aninhar todas as regras seguintes
// (inclusive de outros arquivos), e telas inteiras perdem o estilo sem nenhum erro.
const dir = __dirname;
const files = readdirSync(dir).filter((name) => name.endsWith(".css"));

function depthReport(css: string): { final: number; negativeAtLine: number | null } {
  const text = css.replace(/\/\*[\s\S]*?\*\//g, (m) => m.replace(/[^\n]/g, " "));
  let depth = 0;
  let line = 1;
  for (const ch of text) {
    if (ch === "\n") line += 1;
    if (ch === "{") depth += 1;
    if (ch === "}") {
      depth -= 1;
      if (depth < 0) return { final: depth, negativeAtLine: line };
    }
  }
  return { final: depth, negativeAtLine: null };
}

describe("Chaves balanceadas em todo CSS", () => {
  it("encontra os arquivos de estilo", () => {
    expect(files.length).toBeGreaterThan(5);
  });
  it.each(files)("%s fecha todas as chaves que abre", (name) => {
    const report = depthReport(readFileSync(join(dir, name), "utf8"));
    expect(report.negativeAtLine, `${name}: "}" sobrando perto da linha ${report.negativeAtLine}`).toBeNull();
    expect(report.final, `${name}: faltam ${report.final} "}"`).toBe(0);
  });
});
