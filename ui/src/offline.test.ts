import { readdirSync, readFileSync, statSync } from "node:fs";
import { join } from "node:path";
import { describe, expect, it } from "vitest";

// A interface precisa funcionar sem internet (ADR-005; ADR-011): nada de CDN nos fontes.
function files(dir: string): string[] {
  return readdirSync(dir).flatMap((name) => {
    const path = join(dir, name);
    return statSync(path).isDirectory() ? files(path) : [path];
  });
}

describe("sem recursos externos", () => {
  it("index.html, CSS e TS não carregam nada por http(s)", () => {
    const sources = [
      "index.html",
      // src/test/ só tem utilitários e dados dos testes (não entram no build)
      ...files("src").filter((f) => /\.(ts|css)$/.test(f) && !f.endsWith(".test.ts") && !/[\\/]test[\\/]/.test(f)),
    ];
    for (const file of sources) {
      expect(readFileSync(file, "utf8"), file).not.toMatch(/https?:\/\//);
    }
  });
});
