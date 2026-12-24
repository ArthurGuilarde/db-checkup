/** Utilitários dos testes da interface (não entram no build). */
import { expect } from "vitest";
import type { BridgeClient } from "../bridge/client";
import type { CommandName } from "../bridge/commands";
import { setLanguage, t } from "../i18n";
import { en } from "../i18n/en";
import { pt } from "../i18n/pt";

export function leaves(obj: object, prefix = ""): [string, string][] {
  return Object.entries(obj).flatMap(([k, v]) =>
    typeof v === "string" ? [[prefix + k, v] as [string, string]] : leaves(v as object, `${prefix}${k}.`),
  );
}

/**
 * Textos das folhas da árvore (cada elemento com texto próprio), para comparar palavra a palavra.
 * Nomes técnicos (`.tech`) ficam de fora: vêm do banco e nunca são traduzidos (ex.: estado `idle`).
 */
function ownTexts(root: Element): string[] {
  const texts: string[] = [];
  const walker = document.createTreeWalker(root, NodeFilter.SHOW_TEXT);
  for (let node = walker.nextNode(); node; node = walker.nextNode()) {
    if (node.parentElement?.closest(".tech")) continue;
    const text = node.textContent?.trim();
    if (text) texts.push(text);
  }
  return texts;
}

const escapeRegExp = (text: string) => text.replace(/[.*+?^${}()|[\]\\]/g, "\\$&");

/** Em cada idioma, nenhum texto do outro idioma aparece (como palavra inteira) dentro de `root`. */
export function expectOnlyLanguageTexts(root: Element): void {
  for (const [language, other] of [["pt", en], ["en", pt]] as const) {
    setLanguage(language);
    const texts = ownTexts(root);
    for (const [key, value] of leaves(other)) {
      if (key === "appName" || value === t(key as never)) continue;
      // a expressão regular é cara: só para quem contém o texto em algum lugar
      const suspects = texts.filter((text) => text.includes(value));
      if (suspects.length === 0) continue;
      const pattern = new RegExp(`(^|[^\\p{L}])${escapeRegExp(value)}($|[^\\p{L}])`, "u");
      for (const text of suspects) expect(text, `${language}: ${key}`).not.toMatch(pattern);
    }
  }
}


export type Handler = (params: unknown) => unknown;

/** Cliente falso da ponte: cada comando devolve o envelope do handler; o resto, erro. */
export function fakeClient(handlers: Partial<Record<CommandName, Handler>>) {
  const calls: [string, unknown][] = [];
  const client: BridgeClient = {
    call: ((command: CommandName, params?: unknown) => {
      const handler = handlers[command];
      // o andamento do diagnóstico é à parte: não entra na lista de chamadas dos testes
      // das telas, e o `run_id` aleatório sai dos parâmetros para comparar o resto
      if (!command.startsWith("progress.") || handler) {
        const rest = { ...((params ?? {}) as Record<string, unknown>) };
        if (!command.startsWith("progress.")) delete rest.run_id;
        calls.push([command, params === undefined ? params : rest]);
      }
      if (!handler && command === "progress.get") return Promise.resolve({ ok: true, result: null });
      return Promise.resolve(
        handler ? handler(params) : { ok: false, error: { code: "unknown_command", message: command } },
      );
    }) as BridgeClient["call"],
  };
  return { client, calls };
}
