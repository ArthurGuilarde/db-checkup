/** Divisão do texto do editor SQL em comandos, sem rodar nada. */

export interface Statement {
  /** Posição do primeiro caractere do comando (sem espaços nem comentários antes). */
  from: number;
  /** Posição logo depois do último caractere (antes do `;`). */
  to: number;
  text: string;
}

export type Dialect = "postgresql" | "mysql";

/** Fim de um trecho que não pode ser cortado: texto entre aspas, comentário, $tag$…$tag$. */
function skipQuoted(text: string, i: number, dialect: Dialect): number {
  const ch = text[i];
  const next = text[i + 1];
  if (ch === "-" && next === "-") {
    const end = text.indexOf("\n", i);
    return end === -1 ? text.length : end;
  }
  if (ch === "#" && dialect === "mysql") {
    const end = text.indexOf("\n", i);
    return end === -1 ? text.length : end;
  }
  if (ch === "/" && next === "*") {
    const end = text.indexOf("*/", i + 2);
    return end === -1 ? text.length : end + 2;
  }
  if (ch === "'" || ch === '"' || (ch === "`" && dialect === "mysql")) {
    let j = i + 1;
    while (j < text.length) {
      if (dialect === "mysql" && text[j] === "\\" && ch !== "`") {
        j += 2;
        continue;
      }
      if (text[j] === ch) {
        // aspas dobradas continuam o texto: 'it''s'
        if (text[j + 1] === ch) {
          j += 2;
          continue;
        }
        return j + 1;
      }
      j++;
    }
    return text.length;
  }
  if (ch === "$" && dialect === "postgresql") {
    const tag = /^\$([A-Za-z_][A-Za-z0-9_]*)?\$/.exec(text.slice(i));
    if (tag) {
      const end = text.indexOf(tag[0], i + tag[0].length);
      return end === -1 ? text.length : end + tag[0].length;
    }
  }
  return i;
}

/** Comentários e espaços no começo de um trecho não contam como parte do comando. */
function trimStart(text: string, from: number, to: number, dialect: Dialect): number {
  let i = from;
  while (i < to) {
    if (/\s/.test(text[i] ?? "")) {
      i++;
      continue;
    }
    const ch = text[i];
    const isComment =
      (ch === "-" && text[i + 1] === "-") || (ch === "/" && text[i + 1] === "*") || (ch === "#" && dialect === "mysql");
    if (!isComment) break;
    i = skipQuoted(text, i, dialect);
  }
  return i;
}

function trimEnd(text: string, from: number, to: number): number {
  let j = to;
  while (j > from && /\s/.test(text[j - 1] ?? "")) j--;
  return j;
}

/** Comandos do texto, separados por `;` fora de aspas e comentários. Comandos vazios ficam fora. */
export function splitStatements(text: string, dialect: Dialect = "postgresql"): Statement[] {
  const result: Statement[] = [];
  let start = 0;
  const push = (end: number): void => {
    const from = trimStart(text, start, end, dialect);
    const to = trimEnd(text, from, end);
    if (to > from) result.push({ from, to, text: text.slice(from, to) });
  };
  let i = 0;
  while (i < text.length) {
    const skipped = skipQuoted(text, i, dialect);
    if (skipped !== i) {
      i = skipped;
      continue;
    }
    if (text[i] === ";") {
      push(i);
      start = i + 1;
    }
    i++;
  }
  push(text.length);
  return result;
}

/**
 * O comando sob o cursor: o que contém a posição; entre dois comandos (no `;` ou depois dele,
 * na mesma linha), o anterior; numa linha em branco depois do último, o último.
 */
export function statementAt(text: string, pos: number, dialect: Dialect = "postgresql"): Statement | null {
  const statements = splitStatements(text, dialect);
  if (!statements.length) return null;
  const inside = statements.find((s) => pos >= s.from && pos <= s.to);
  if (inside) return inside;
  let before: Statement | null = null;
  for (const s of statements) {
    if (s.to <= pos) before = s;
  }
  if (before) {
    const between = text.slice(before.to, pos);
    const next = statements.find((s) => s.from >= pos);
    // ainda na linha do comando anterior (ex.: logo depois do ";"), ou não há próximo
    if (!between.includes("\n") || !next) return before;
    return next;
  }
  return statements[0] ?? null;
}
