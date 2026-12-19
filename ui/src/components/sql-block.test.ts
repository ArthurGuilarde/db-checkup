import { afterEach, describe, expect, it, vi } from "vitest";
import { setLanguage } from "../i18n";
import { expectOnlyLanguageTexts } from "../test/helpers";
import { COPIED_MS, createSqlBlock, previewSql } from "./sql-block";

afterEach(() => {
  vi.useRealTimers();
  setLanguage("pt");
  document.body.replaceChildren();
});

const LONG = Array.from({ length: 12 }, (_, i) => `SELECT ${i}`).join("\n");

describe("PreviewSql", () => {
  it("devolve null quando o SQL já cabe", () => {
    expect(previewSql("SELECT 1")).toBeNull();
  });
  it("corta por linhas e por caracteres com reticências", () => {
    expect(previewSql(LONG)?.split("\n")).toHaveLength(6);
    expect(previewSql(LONG)?.endsWith("…")).toBe(true);
    expect(previewSql("x".repeat(2000))?.length).toBe(601);
  });
});

describe("CreateSqlBlock", () => {
  it("mostra resumido e o botão Copiar copia o SQL completo, não o resumo", async () => {
    const copy = vi.fn(async () => true);
    const block = createSqlBlock({ sql: LONG, copy });
    document.body.append(block.root);
    const pre = block.root.querySelector("pre") as HTMLElement;
    expect(pre.dataset.truncated).toBe("true");
    expect(pre.textContent).not.toContain("SELECT 11");
    block.root.querySelector<HTMLButtonElement>('[data-action="copy-sql"]')?.click();
    await Promise.resolve();
    expect(copy).toHaveBeenCalledWith(LONG);
  });

  it("Mostrar tudo exibe o texto inteiro, selecionável, e Mostrar menos volta", () => {
    const block = createSqlBlock({ sql: LONG, copy: async () => true });
    document.body.append(block.root);
    const toggle = block.root.querySelector<HTMLButtonElement>('[data-action="toggle-sql"]');
    expect(toggle?.hidden).toBe(false);
    toggle?.click();
    expect(block.root.querySelector("pre")?.textContent).toBe(LONG);
    expect(block.root.querySelector("pre")?.dataset.truncated).toBe("false");
    toggle?.click();
    expect(block.root.querySelector("pre")?.dataset.truncated).toBe("true");
  });

  it("SQL curto não mostra o botão de expandir", () => {
    const block = createSqlBlock({ sql: "SELECT 1", copy: async () => true });
    expect(block.root.querySelector<HTMLElement>('[data-action="toggle-sql"]')?.hidden).toBe(true);
  });

  it("confirma Copiado por um instante e depois volta", async () => {
    vi.useFakeTimers();
    const block = createSqlBlock({ sql: "SELECT 1", copy: async () => true });
    const button = block.root.querySelector<HTMLButtonElement>('[data-action="copy-sql"]');
    button?.click();
    await vi.advanceTimersByTimeAsync(0);
    expect(button?.dataset.copied).toBe("true");
    expect(button?.textContent).toContain("Copiado");
    await vi.advanceTimersByTimeAsync(COPIED_MS);
    expect(button?.dataset.copied).toBe("false");
    expect(button?.textContent).toContain("Copiar");
  });

  it("falha ao copiar avisa em vez de marcar como copiado", async () => {
    const block = createSqlBlock({ sql: "SELECT 1", copy: async () => false });
    document.body.append(block.root);
    const button = block.root.querySelector<HTMLButtonElement>('[data-action="copy-sql"]');
    button?.click();
    await new Promise((r) => setTimeout(r, 0));
    expect(button?.dataset.copied).toBe("false");
    expect(document.body.textContent).toContain("Não deu para copiar o SQL.");
  });

  it("display muda só o que aparece; setSql troca o SQL copiado", async () => {
    const copy = vi.fn(async () => true);
    const block = createSqlBlock({ sql: "select a from b", display: (s) => s.toUpperCase(), copy });
    expect(block.root.querySelector("pre")?.textContent).toBe("SELECT A FROM B");
    block.setSql("select 2");
    block.root.querySelector<HTMLButtonElement>('[data-action="copy-sql"]')?.click();
    await Promise.resolve();
    expect(copy).toHaveBeenCalledWith("select 2");
    expect(block.getSql()).toBe("select 2");
  });

  it("acompanha a troca de idioma", () => {
    const block = createSqlBlock({ sql: LONG, copy: async () => true });
    document.body.append(block.root);
    setLanguage("en");
    expect(block.root.textContent).toContain("Copy");
    expect(block.root.textContent).toContain("Show all");
    expectOnlyLanguageTexts(block.root);
  });
});
