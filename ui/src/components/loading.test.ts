import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { setLanguage } from "../i18n";
import { expectOnlyLanguageTexts } from "../test/helpers";
import {
  createInlineLoading,
  createLoadingArea,
  ELAPSED_SHOW_MS,
  runLoading,
  withLoadingArea,
} from "./loading";

beforeEach(() => {
  vi.useFakeTimers();
});
afterEach(() => {
  vi.useRealTimers();
  setLanguage("pt");
  document.body.replaceChildren();
});

const cover = (a: { root: HTMLElement }): HTMLElement =>
  a.root.querySelector(".loading-cover") as HTMLElement;

describe("Indicador de carregamento", () => {
  it("começa parado e sem cobertor", () => {
    const area = createLoadingArea();
    expect(area.state()).toBe("idle");
    expect(cover(area).hidden).toBe(true);
  });

  it("carregando: gira, mostra a etapa e só mostra o tempo a partir de 2 s", () => {
    const area = createLoadingArea();
    area.start("Lendo as tabelas");
    expect(area.state()).toBe("loading");
    expect(cover(area).hidden).toBe(false);
    expect(area.root.getAttribute("aria-busy")).toBe("true");
    expect(area.root.querySelector(".loading-step")?.textContent).toBe(
      "Lendo as tabelas",
    );
    expect(
      (area.root.querySelector(".loading-elapsed") as HTMLElement).hidden,
    ).toBe(true);
    vi.advanceTimersByTime(ELAPSED_SHOW_MS + 1000);
    const elapsed = area.root.querySelector(".loading-elapsed") as HTMLElement;
    expect(elapsed.hidden).toBe(false);
    expect(elapsed.textContent).toBe("3 s");
    area.setStep("Lendo os índices");
    expect(area.root.querySelector(".loading-step")?.textContent).toBe(
      "Lendo os índices",
    );
  });

  it("o conteúdo da área fica no lugar e o resto da tela não é coberto", () => {
    const area = createLoadingArea();
    area.content.append(document.createTextNode("dados"));
    area.start();
    expect(area.root.querySelector(".loading-content")?.textContent).toBe(
      "dados",
    );
    expect(area.root.contains(cover(area))).toBe(true);
  });

  it("concluído tira o cobertor", () => {
    const area = createLoadingArea();
    area.start();
    area.done();
    expect(area.state()).toBe("idle");
    expect(cover(area).hidden).toBe(true);
    expect(area.root.getAttribute("aria-busy")).toBe("false");
  });

  it("erro mostra a mensagem em linguagem simples e Tentar de novo chama onRetry", () => {
    const onRetry = vi.fn();
    const area = createLoadingArea({ onRetry });
    area.start();
    area.fail("a conexão caiu");
    expect(area.state()).toBe("error");
    expect(cover(area).textContent).toContain(
      "Não deu para carregar: a conexão caiu",
    );
    expect(
      (area.root.querySelector(".loading-spinner") as HTMLElement).hidden,
    ).toBe(true);
    area.root
      .querySelector<HTMLButtonElement>('[data-action="retry-loading"]')
      ?.click();
    expect(onRetry).toHaveBeenCalledOnce();
  });

  it("tempo limite estoura sozinho e diz qual limite está em uso", () => {
    const area = createLoadingArea({ timeoutMs: 30_000 });
    area.start();
    vi.advanceTimersByTime(29_999);
    expect(area.state()).toBe("loading");
    vi.advanceTimersByTime(1);
    expect(area.state()).toBe("timeout");
    expect(cover(area).textContent).toContain("limite de 30 s");
    expect(
      (area.root.querySelector(".loading-retry") as HTMLElement).hidden,
    ).toBe(false);
  });

  it("runLoading: sucesso devolve o valor e conclui", async () => {
    const area = createLoadingArea();
    const result = await runLoading(area, async () => 42);
    expect(result).toBe(42);
    expect(area.state()).toBe("idle");
  });

  it("runLoading: erro vira estado de erro", async () => {
    const area = createLoadingArea();
    const result = await runLoading(area, async () => {
      throw new Error("sem acesso");
    });
    expect(result).toBeUndefined();
    expect(area.state()).toBe("error");
    expect(cover(area).textContent).toContain("sem acesso");
  });

  it("runLoading: resultado que chega depois do tempo limite é descartado", async () => {
    const area = createLoadingArea({ timeoutMs: 1000 });
    const slow = runLoading(
      area,
      () =>
        new Promise<string>((resolve) =>
          setTimeout(() => resolve("tarde"), 5000),
        ),
    );
    await vi.advanceTimersByTimeAsync(6000);
    expect(await slow).toBeUndefined();
    expect(area.state()).toBe("timeout");
  });

  it("acompanha a troca de idioma", () => {
    const area = createLoadingArea();
    document.body.append(area.root);
    area.start("x");
    area.fail("boom");
    setLanguage("en");
    expect(cover(area).textContent).toContain("Could not load: boom");
    expect(cover(area).textContent).toContain("Try again");
    expectOnlyLanguageTexts(area.root);
  });
});

describe("Indicador em todas as telas", () => {
  it("WithLoadingArea cobre a leitura, descarta o resultado atrasado e deixa passar a automática", async () => {
    const area = createLoadingArea({ timeoutMs: 1000 });
    let resolveRead!: (value: string) => void;
    const slow = new Promise<string>((resolve) => {
      resolveRead = resolve;
    });
    const read = withLoadingArea(
      area,
      (auto: boolean) => slow.then((v) => (auto ? null : (v as string | null))),
      () => "Lendo",
      (auto) => auto,
    );
    const manual = read(false);
    expect(area.state()).toBe("loading");
    vi.advanceTimersByTime(1000);
    expect(area.state()).toBe("timeout");
    resolveRead("tarde");
    expect(await manual).toBeNull(); // chegou depois do tempo limite
    expect(area.state()).toBe("timeout");
    const seen: string[] = [];
    const quiet = withLoadingArea(
      area,
      async (auto: boolean) => {
        if (auto) seen.push(area.state());
        return "ok" as string | null;
      },
      () => "Lendo",
      (auto) => auto,
    );
    area.done();
    expect(await quiet(true)).toBe("ok");
    expect(seen).toEqual(["idle"]); // a automática não acende o indicador
  });

  it("O aviso em linha gira, mostra o texto e o tempo, e troca de idioma", () => {
    const node = createInlineLoading("tableTree.loading");
    document.body.append(node);
    expect(node.querySelector(".progress-spinner")).not.toBeNull();
    expect(node.textContent).toContain("Lendo os nomes das tabelas");
    vi.advanceTimersByTime(ELAPSED_SHOW_MS + 600);
    expect(node.querySelector<HTMLElement>(".loading-elapsed")?.hidden).toBe(
      false,
    );
    setLanguage("en");
    expect(node.textContent).toContain("Reading table names");
    expectOnlyLanguageTexts(node);
  });
});
