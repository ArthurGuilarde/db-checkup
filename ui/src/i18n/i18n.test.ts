import { afterEach, describe, expect, it } from "vitest";
import { createLayout } from "../components/layout";
import { bindText, catalogsForTests, setLanguage, systemLanguage, t } from ".";
import { expectOnlyLanguageTexts, leaves } from "../test/helpers";
import { en } from "./en";
import { pt } from "./pt";

afterEach(() => setLanguage("pt"));


const placeholders = (text: string) => [...text.matchAll(/\{(\w+)\}/g)].map((m) => m[1]).sort();

describe("arquivos de tradução", () => {
  it("pt e en têm as mesmas chaves", () => {
    expect(leaves(en).map(([k]) => k)).toEqual(leaves(pt).map(([k]) => k));
  });

  it("os marcadores {nome} são os mesmos nos dois idiomas", () => {
    const enMap = new Map(leaves(en));
    for (const [key, text] of leaves(pt)) {
      expect(placeholders(enMap.get(key) ?? ""), key).toEqual(placeholders(text));
    }
  });

  it("nenhum texto fica vazio", () => {
    for (const catalog of Object.values(catalogsForTests)) {
      for (const [key, text] of leaves(catalog)) expect(text.trim(), key).not.toBe("");
    }
  });
});

describe("t()", () => {
  it("traduz pela chave e troca marcadores", () => {
    expect(t("nav.connections")).toBe("Conexões");
    expect(t("language.saveFailed", { message: "x" })).toBe("Não foi possível salvar o idioma: x");
    setLanguage("en");
    expect(t("nav.connections")).toBe("Connections");
  });

  it("mantém marcador sem valor", () => {
    expect(t("welcome.body")).toContain("{example}");
  });
});

describe("troca de idioma", () => {
  it("atualiza elementos ligados sem recriar", () => {
    const span = bindText(document.createElement("span"), "panel.title");
    expect(span.textContent).toBe("Inspeção");
    setLanguage("en");
    expect(span.textContent).toBe("Inspector");
  });

  it("a interface não tem texto fixo: em cada idioma só aparecem textos dele", () => {
    const layout = createLayout();
    expectOnlyLanguageTexts(layout.root);
  });

  it("nomes técnicos não são traduzidos", () => {
    const layout = createLayout();
    for (const language of ["pt", "en"] as const) {
      setLanguage(language);
      expect(layout.main.querySelector("code.tech")?.textContent).toBe("pg_stat_activity");
    }
  });
});

describe("systemLanguage", () => {
  it("pt-* vira pt, o resto en", () => {
    expect(systemLanguage({ language: "pt-BR" })).toBe("pt");
    expect(systemLanguage({ language: "en-US" })).toBe("en");
    expect(systemLanguage({ language: "es-ES" })).toBe("en");
  });
});
