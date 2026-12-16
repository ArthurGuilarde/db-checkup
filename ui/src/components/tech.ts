/** Nome técnico (variável, parâmetro, objeto do banco): monoespaçado e nunca traduzido. */
export function techName(name: string): HTMLElement {
  const el = document.createElement("code");
  el.className = "tech";
  el.textContent = name;
  return el;
}

/** Monta um texto trocando {chave} por elementos (ex.: nomes técnicos). */
export function fillTemplate(template: string, parts: Record<string, Node>): DocumentFragment {
  const fragment = document.createDocumentFragment();
  for (const piece of template.split(/(\{\w+\})/)) {
    const key = /^\{(\w+)\}$/.exec(piece)?.[1];
    const node = key === undefined ? undefined : parts[key];
    fragment.append(node ?? piece);
  }
  return fragment;
}
