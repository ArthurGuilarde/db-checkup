import { afterEach, describe, expect, it, vi } from "vitest";
import type { RulesPackageInfo, RulesStatus } from "../bridge/commands";
import { setLanguage } from "../i18n";
import { expectOnlyLanguageTexts, fakeClient } from "../test/helpers";
import { createRulesPackagePanel, fileToBase64 } from "./rules-package";

afterEach(() => setLanguage("pt"));

const builtin: RulesPackageInfo = {
  version: "0.1.0",
  released_at: "2026-12-14",
  source: "builtin",
  sha256: null,
  rule_count: 2,
  targets: [{ engine: "postgresql", version: "17" }],
};
const imported: RulesPackageInfo = { ...builtin, version: "0.2.0", released_at: "2027-01-10", source: "imported", sha256: "ab".repeat(32) };

const status = (change: Partial<RulesStatus> = {}): RulesStatus => ({
  active: builtin,
  builtin,
  imported: null,
  errors: [],
  ...change,
});

describe("pacote de regras", () => {
  it("mostra a versão e a data do pacote em uso", async () => {
    setLanguage("pt");
    const { client } = fakeClient({ "rules.status": () => ({ ok: true, result: status() }) });
    const panel = createRulesPackagePanel(client);
    await panel.refresh();
    expect(panel.root.textContent).toContain("Em uso: versão 0.1.0 de 2026-12-14 (embutido no app, 2 regras)");
    document.body.append(panel.root);
    expectOnlyLanguageTexts(panel.root);
    panel.root.remove();
  });

  it("importa o arquivo em base64 e passa a mostrar o pacote novo com o SHA-256", async () => {
    setLanguage("pt");
    const { client, calls } = fakeClient({
      "rules.import": () => ({ ok: true, result: status({ active: imported, imported }) }),
    });
    const panel = createRulesPackagePanel(client);
    const ok = await panel.importFile(new Blob(['{"a": "ã"}']));
    expect(ok).toBe(true);
    const [command, params] = calls[0] ?? [];
    expect(command).toBe("rules.import");
    const decoded = new TextDecoder().decode(
      Uint8Array.from(atob((params as { content_base64: string }).content_base64), (c) => c.charCodeAt(0)),
    );
    expect(decoded).toBe('{"a": "ã"}');
    expect(panel.root.textContent).toContain("versão 0.2.0 de 2027-01-10 (importado");
    expect(panel.root.textContent).toContain("ab".repeat(32));
  });

  it("pacote mais antigo é recusado com explicação", async () => {
    setLanguage("pt");
    const { client } = fakeClient({
      "rules.import": () => ({
        ok: false,
        error: { code: "rules_package_not_newer", message: "x", details: { offered: "0.0.9", current: "0.1.0" } },
      }),
    });
    const panel = createRulesPackagePanel(client);
    expect(await panel.importFile(new Blob(["{}"]))).toBe(false);
    const error = panel.root.querySelector(".conn-status-error");
    expect(error?.textContent).toContain("O pacote 0.0.9 não é mais novo que o pacote em uso (0.1.0)");
    setLanguage("en");
    expect(error?.textContent).toContain("Package 0.0.9 is not newer than the package in use (0.1.0)");
  });

  it("pacote inválido mostra os problemas encontrados", async () => {
    setLanguage("pt");
    const { client } = fakeClient({
      "rules.import": () => ({
        ok: false,
        error: { code: "invalid_rules_package", message: "x", details: { errors: ["rules/0: 'docs' is a required property"] } },
      }),
    });
    const panel = createRulesPackagePanel(client);
    await panel.importFile(new Blob(["{}"]));
    expect(panel.root.textContent).toContain("não é um pacote de regras válido");
    expect(panel.root.querySelector(".rules-package-errors code.tech")?.textContent).toContain("'docs'");
  });

  it("avisa quando o pacote importado foi recusado ao abrir o app", async () => {
    setLanguage("pt");
    const { client } = fakeClient({
      "rules.status": () => ({ ok: true, result: status({ errors: [{ source: "imported", errors: ["JSON"] }] }) }),
    });
    const panel = createRulesPackagePanel(client);
    await panel.refresh();
    expect(panel.root.textContent).toContain("O pacote importado foi recusado");
  });

  it("botão abre a escolha de arquivo", () => {
    const { client } = fakeClient({});
    const panel = createRulesPackagePanel(client);
    const input = panel.root.querySelector<HTMLInputElement>('input[type="file"]');
    const click = vi.spyOn(input as HTMLInputElement, "click");
    panel.root.querySelector<HTMLButtonElement>('[data-action="import-rules"]')?.click();
    expect(click).toHaveBeenCalledOnce();
    expect(input?.accept).toContain(".json");
  });

  it("base64 preserva os bytes do arquivo", async () => {
    const bytes = new Uint8Array([0xef, 0xbb, 0xbf, 0x7b, 0x7d]);
    expect(await fileToBase64(new Blob([bytes]))).toBe("77u/e30=");
  });
});
