import { en } from "./en";
import { pt } from "./pt";
import { LANGUAGES, type Language, type MessageKey, type Messages } from "./types";

export { LANGUAGE_NAMES, LANGUAGES, type Language, type MessageKey } from "./types";

const catalogs: Record<Language, Messages> = { pt, en };
export const DEFAULT_LANGUAGE: Language = "pt";

let current: Language = DEFAULT_LANGUAGE;
type Binding = { ref: WeakRef<Node>; render: (node: Node) => void };
const bindings = new Set<Binding>();
const listeners = new Set<(language: Language) => void>();

export function isLanguage(value: unknown): value is Language {
  return typeof value === "string" && (LANGUAGES as readonly string[]).includes(value);
}

export function getLanguage(): Language {
  return current;
}

function lookup(messages: Messages, key: MessageKey): string {
  let node: unknown = messages;
  for (const part of key.split(".")) {
    node = (node as Record<string, unknown>)[part];
  }
  return typeof node === "string" ? node : key;
}

/** Texto da chave no idioma atual; {nome} é trocado por params.nome. */
export function t(key: MessageKey, params: Record<string, string> = {}): string {
  return lookup(catalogs[current], key).replace(/\{(\w+)\}/g, (match, name: string) =>
    name in params ? (params[name] ?? match) : match,
  );
}

/**
 * Liga um nó ao idioma: `render` roda agora e de novo a cada troca de idioma,
 * enquanto o nó existir. Assim a interface muda de idioma sem reiniciar.
 */
export function bind<N extends Node>(node: N, render: (node: N) => void): N {
  render(node);
  bindings.add({ ref: new WeakRef(node), render: render as (node: Node) => void });
  return node;
}

/** Atalho: liga o textContent de um elemento a uma chave. */
export function bindText<E extends HTMLElement>(el: E, key: MessageKey): E {
  return bind(el, (node) => {
    node.textContent = t(key);
  });
}

/** Atalho: liga um atributo (title, aria-label…) a uma chave. */
export function bindAttr<E extends Element>(el: E, attr: string, key: MessageKey): E {
  return bind(el, (node) => node.setAttribute(attr, t(key)));
}

export function onLanguageChange(listener: (language: Language) => void): () => void {
  listeners.add(listener);
  return () => listeners.delete(listener);
}

export function setLanguage(language: Language): void {
  current = language;
  document.documentElement.lang = language === "pt" ? "pt-BR" : "en";
  for (const binding of bindings) {
    const node = binding.ref.deref();
    if (node) binding.render(node);
    else bindings.delete(binding);
  }
  for (const listener of listeners) listener(language);
}

/** Idioma sugerido pelo sistema (usado só para pré-selecionar a escolha no primeiro uso). */
export function systemLanguage(nav: Pick<Navigator, "language"> = navigator): Language {
  return nav.language.toLowerCase().startsWith("pt") ? "pt" : "en";
}

export const catalogsForTests = catalogs;
