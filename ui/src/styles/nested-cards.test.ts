import { readFileSync } from "node:fs";
import { join } from "node:path";
import { describe, expect, it } from "vitest";

// O cartão de tela (.card) tem largura máxima e margem para centralizar;
// dentro de um cartão de Diagnóstico isso fazia os cartões da Auditoria e da Escuta ficarem
// com larguras e posições diferentes. A regra dos aninhados precisa continuar existindo.
const css = readFileSync(join(__dirname, "diagnostics.css"), "utf8");

describe("Cartões aninhados em telas de Diagnóstico", () => {
  it("usam a largura toda e sem a margem de centralizar", () => {
    const rule = /\.diag-card \.card[^{]*\{([^}]*)\}/.exec(css);
    expect(rule).not.toBeNull();
    expect(rule?.[1]).toContain("max-width: none");
    expect(rule?.[1]).toMatch(/margin:\s*0 0 /);
  });

  it("a barra da aba Usuários e Acessos quebra linha e a hora da leitura não é espremida", () => {
    expect(css).toMatch(/\.users-view \.ti-header\s*\{[^}]*flex-wrap: wrap/);
    expect(css).toMatch(/\.users-view \.ti-read-at\s*\{[^}]*white-space: nowrap/);
  });
});
