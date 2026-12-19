import { afterEach, describe, expect, it, vi } from "vitest";
import type { InterventionPreview } from "../bridge/commands";
import { interventionDetails } from "./intervention";
import { createCopySqlButton } from "./sql-block";

afterEach(() => document.body.replaceChildren());

const LONG = Array.from({ length: 12 }, (_, i) => `SELECT ${i}`).join("\n");

describe("Copiar em toda prévia de SQL", () => {
  it("O botão pequeno das células copia o SQL completo, não o resumo da célula", async () => {
    const copy = vi.fn(async () => true);
    const button = createCopySqlButton(LONG, copy);
    document.body.append(button);
    button.click();
    await vi.waitFor(() => expect(copy).toHaveBeenCalledWith(LONG));
  });

  it("A confirmação de uma intervenção mostra o comando inteiro, com Copiar", async () => {
    const writeText = vi.fn<(text: string) => Promise<void>>(async () => undefined);
    Object.defineProperty(navigator, "clipboard", { value: { writeText }, configurable: true });
    const preview = {
      sql: LONG,
      intervention: {
        id: "x",
        description: { pt: "d", en: "d" },
        effect: { pt: "e", en: "e" },
        applies: null,
      },
    } as unknown as InterventionPreview;
    const node = interventionDetails(preview);
    document.body.append(node);
    expect(node.querySelector(".intervention-sql")?.getAttribute("data-sql")).toBe(LONG);
    expect(node.querySelector(".intervention-sql")?.getAttribute("data-truncated")).toBe("false");
    node.querySelector<HTMLButtonElement>('[data-action="copy-sql"]')?.click();
    await vi.waitFor(() => expect(writeText).toHaveBeenCalledWith(LONG));
  });
});
