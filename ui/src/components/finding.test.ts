import { afterEach, describe, expect, it, vi } from "vitest";
import { setLanguage } from "../i18n";
import { expectOnlyLanguageTexts } from "../test/helpers";
import { finding } from "../test/fixtures";
import { createFinding } from "./finding";

afterEach(() => setLanguage("pt"));

describe("componente de achado", () => {
  it("mostra severidade, objeto, termo técnico em monoespaçada e explicação lado a lado", () => {
    setLanguage("pt");
    const node = createFinding(finding({ severity: "critical" }));
    expect(node.querySelector(".severity-critical")?.textContent).toBe("Crítico");
    const techs = [...node.querySelectorAll("code.tech")].map((e) => e.textContent);
    expect(techs).toContain("public.audit_log");
    expect(node.querySelector(".finding-term code.tech")?.textContent).toBe("PRIMARY KEY");
    const explanation = node.querySelector(".finding-explanation p");
    expect(explanation?.textContent).toBe("A tabela audit_log não tem chave primária.");
    expect(explanation?.querySelector("code.tech")?.textContent).toBe("audit_log");
  });

  it("sugestão, comando e documentação aparecem ao expandir", () => {
    const node = createFinding(finding());
    const details = node.querySelector<HTMLElement>(".finding-details");
    const toggle = node.querySelector<HTMLButtonElement>('[data-action="toggle-finding"]');
    expect(details?.hidden).toBe(true);
    expect(toggle?.getAttribute("aria-expanded")).toBe("false");
    toggle?.click();
    expect(details?.hidden).toBe(false);
    expect(toggle?.getAttribute("aria-expanded")).toBe("true");
    expect(node.querySelector(".finding-suggestion")?.textContent).toBe("Crie a chave primária.");
    const link = node.querySelector<HTMLAnchorElement>(".finding-docs a");
    expect(link?.href).toBe("https://www.postgresql.org/docs/17/ddl-constraints.html");
    expect(link?.target).toBe("_blank");
    expect(node.querySelector(".finding-kind-intervention")).not.toBeNull();
    toggle?.click();
    expect(details?.hidden).toBe(true);
  });

  it("copia o comando sugerido com um clique", async () => {
    const copy = vi.fn().mockResolvedValue(true);
    const node = createFinding(finding(), { expanded: true, copy });
    node.querySelector<HTMLButtonElement>('[data-action="copy-sql"]')?.click();
    await vi.waitFor(() => expect(copy).toHaveBeenCalledOnce());
    expect(copy).toHaveBeenCalledWith('ALTER TABLE "public"."audit_log" ADD PRIMARY KEY (<column>);');
    await vi.waitFor(() =>
      expect(node.querySelector('[data-action="copy-sql"]')?.textContent).toBe("Copiado"),
    );
  });

  it("sem comando sugerido não mostra o botão de copiar", () => {
    const node = createFinding(finding({ suggested_sql: null, suggested_sql_kind: null }), { expanded: true });
    expect(node.querySelector('[data-action="copy-sql"]')).toBeNull();
  });

  it("funciona em pt e en, trocando sem rodar de novo", () => {
    setLanguage("pt");
    const node = createFinding(finding(), { expanded: true });
    document.body.append(node);
    setLanguage("en");
    expect(node.querySelector(".finding-title")?.textContent).toBe("Table without a primary key");
    expect(node.querySelector(".finding-explanation p")?.textContent).toBe("Table audit_log has no primary key.");
    expect(node.querySelector(".severity")?.textContent).toBe("Warning");
    expect(node.querySelector(".finding-term code.tech")?.textContent).toBe("PRIMARY KEY");
    expectOnlyLanguageTexts(node);
    node.remove();
  });
});
