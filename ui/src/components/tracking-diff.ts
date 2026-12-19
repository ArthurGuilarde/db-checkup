
function must<T>(value: T | null | undefined): T {
  if (value === null || value === undefined) throw new Error("valor ausente");
  return value;
}
/** O que mudou entre dois textos de consulta: diferença por palavras, só no navegador. */

export interface DiffPart {
  text: string;
  /** Só neste texto (novo na versão atual, ou removido da anterior). */
  changed: boolean;
}

/** Acima disto a diferença fina custa caro: o texto inteiro aparece como mudado. */
const MAX_TOKENS = 1500;

const tokens = (text: string): string[] => text.match(/\s+|[^\s(),]+|[(),]/g) ?? [];

/** Partes de `before` e de `after`, com o que só existe em cada lado marcado como mudado. */
export function diffTexts(before: string, after: string): { before: DiffPart[]; after: DiffPart[] } {
  const a = tokens(before.trim());
  const b = tokens(after.trim());
  if (a.length > MAX_TOKENS || b.length > MAX_TOKENS) {
    return { before: [{ text: before, changed: true }], after: [{ text: after, changed: true }] };
  }
  // maior subsequência comum por programação dinâmica
  const rows = a.length + 1;
  const cols = b.length + 1;
  const table = new Uint16Array(rows * cols);
  for (let i = a.length - 1; i >= 0; i--) {
    for (let j = b.length - 1; j >= 0; j--) {
      table[i * cols + j] = a[i] === b[j] ? must(table[(i + 1) * cols + j + 1]) + 1 : Math.max(must(table[(i + 1) * cols + j]), must(table[i * cols + j + 1]));
    }
  }
  const left: DiffPart[] = [];
  const right: DiffPart[] = [];
  const push = (list: DiffPart[], text: string, changed: boolean): void => {
    const last = list[list.length - 1];
    if (last && last.changed === changed) last.text += text;
    else list.push({ text, changed });
  };
  let i = 0;
  let j = 0;
  while (i < a.length && j < b.length) {
    if (a[i] === b[j]) {
      push(left, must(a[i]), false);
      push(right, must(b[j]), false);
      i++;
      j++;
    } else if (must(table[(i + 1) * cols + j]) >= must(table[i * cols + j + 1])) push(left, must(a[i++]), true);
    else push(right, must(b[j++]), true);
  }
  while (i < a.length) push(left, must(a[i++]), true);
  while (j < b.length) push(right, must(b[j++]), true);
  // espaço solto entre duas mudanças não conta como mudança
  const settle = (list: DiffPart[]): DiffPart[] =>
    list.map((part, index) => {
      const prev = list[index - 1];
      const next = list[index + 1];
      return part.changed && /^\s+$/.test(part.text) && prev && next && !prev.changed && !next.changed ? { ...part, changed: false } : part;
    });
  return { before: settle(left), after: settle(right) };
}

/** True quando os dois textos só diferem em espaços. */
export const sameText = (before: string, after: string): boolean => before.replace(/\s+/g, " ").trim() === after.replace(/\s+/g, " ").trim();
