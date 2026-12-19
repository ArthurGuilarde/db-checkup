/** A partir deste tamanho o termo ganha a dica com o texto inteiro. */
export const LONG_TERM = 40;

/** Nome técnico (variável, parâmetro, objeto do banco): monoespaçado e nunca traduzido. */
export function techName(name: string): HTMLElement {
  const el = document.createElement("code");
  el.className = "tech";
  el.textContent = name;
  // termo longo quebra a linha e leva o texto inteiro na dica
  if (name.length > LONG_TERM) el.title = name;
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

/** Resumo da consulta para grades e cartões: a primeira linha, cortada; a completa vai para a Inspeção. */
export function querySummary(query: string, max = 90): string {
  const first = (query.split("\n").find((line) => line.trim()) ?? "").trim().replace(/\s+/g, " ");
  return first.length > max ? `${first.slice(0, max - 1)}…` : first;
}

/** Valores que são consultas SQL (query, holder_query, blocking_query…): o cartão mostra só o resumo. */
export function isQueryKey(key: string): boolean {
  return key === "query" || key.endsWith("_query");
}

/** Valor que não diz nada: vazio, só espaços ou o "—" de "sem valor". */
export function isBlankValue(value: string | null | undefined): boolean {
  const text = (value ?? "").trim();
  return text === "" || text === "—";
}

/**
 * Junta nomes técnicos com " · " pulando os vazios: "psql · shop" em vez de "— · shop" ou
 * "psql · —". Sem nenhum valor, devolve só `empty` (o "—" uma vez, por padrão).
 */
export function joinTechNames(values: (string | null | undefined)[], empty: Node | string = "—"): (Node | string)[] {
  const filled = values.filter((value): value is string => !isBlankValue(value));
  if (!filled.length) return [empty];
  return filled.flatMap((value, index) => (index === 0 ? [techName(value)] : [" · ", techName(value)]));
}
