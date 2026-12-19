import { afterEach, describe, expect, it, vi } from "vitest";
import { generatePassword, createSecretField, GENERATED_LENGTH } from "./secret-field";

afterEach(() => {
  document.body.replaceChildren();
  vi.restoreAllMocks();
});

const click = (root: HTMLElement, action: string) =>
  root.querySelector<HTMLButtonElement>(`[data-action="${action}"]`)?.click();

describe("generatePassword", () => {
  it("Gera 20 caracteres aleatórios com todas as classes", () => {
    const seen = new Set<string>();
    for (let i = 0; i < 50; i++) {
      const pw = generatePassword();
      expect(pw).toHaveLength(GENERATED_LENGTH);
      expect(pw).toMatch(/[A-Z]/);
      expect(pw).toMatch(/[a-z]/);
      expect(pw).toMatch(/[0-9]/);
      expect(pw).toMatch(/[^A-Za-z0-9]/);
      seen.add(pw);
    }
    expect(seen.size).toBe(50);
  });
});

describe("createSecretField", () => {
  it("Começa oculto e mostrar/ocultar alterna", () => {
    const field = createSecretField();
    document.body.append(field.root);
    const input = field.root.querySelector("input") as HTMLInputElement;
    input.value = "abc";
    expect(input.type).toBe("password");
    click(field.root, "secret-toggle");
    expect(input.type).toBe("text");
    click(field.root, "secret-toggle");
    expect(input.type).toBe("password");
    expect(field.value()).toBe("abc");
  });

  it("Gerar senha mostra uma única vez e permite copiar", async () => {
    const writeText = vi.fn().mockResolvedValue(undefined);
    Object.defineProperty(navigator, "clipboard", { value: { writeText }, configurable: true });
    const field = createSecretField();
    document.body.append(field.root);
    const input = field.root.querySelector("input") as HTMLInputElement;
    click(field.root, "secret-generate");
    expect(input.type).toBe("text");
    expect(field.value()).toHaveLength(GENERATED_LENGTH);
    click(field.root, "secret-copy");
    await Promise.resolve();
    expect(writeText).toHaveBeenCalledWith(field.value());
    // ocultou: não volta a mostrar
    click(field.root, "secret-toggle");
    expect(input.type).toBe("password");
    const toggle = field.root.querySelector<HTMLButtonElement>('[data-action="secret-toggle"]');
    expect(toggle?.disabled).toBe(true);
    expect(field.root.querySelector<HTMLButtonElement>('[data-action="secret-copy"]')?.hidden).toBe(true);
  });

  it("Clear apaga o valor da memória da tela", () => {
    const field = createSecretField();
    document.body.append(field.root);
    click(field.root, "secret-generate");
    field.clear();
    expect(field.value()).toBe("");
    expect((field.root.querySelector("input") as HTMLInputElement).value).toBe("");
  });
});
