/**
 * Bloco de SQL padrão: mostra o SQL resumido ou inteiro, com o texto
 * selecionável, e o botão Copiar sempre copia o SQL completo, nunca o resumo. As telas não montam
 * prévias de SQL à mão: usam este componente.
 */
import { Check, Copy } from "lucide";
import { bind, t } from "../i18n";
import { el } from "./dom";
import { copyText } from "./finding";
import { icon } from "./icons";
import { showToast } from "./toast";
import { techName } from "./tech";

/** Linhas e caracteres mostrados enquanto o bloco está resumido. */
export const SQL_PREVIEW_LINES = 6;
export const SQL_PREVIEW_CHARS = 600;
/** Tempo em que o botão fica marcado como copiado, em ms. */
export const COPIED_MS = 1500;

export interface SqlBlockOptions {
  sql: string;
  /** Começa resumido (padrão) ou inteiro. */
  expanded?: boolean;
  /** Troca o texto mostrado (ex.: quebrar em linhas); o que se copia é o SQL original. */
  display?: (sql: string) => string;
  /** Troca a função de copiar (testes). */
  copy?: (text: string) => Promise<boolean>;
  /** Valor de `data-action` do botão Copiar (padrão `copy-sql`). */
  copyAction?: string;
  /** Classe extra no texto do SQL (a tela estiliza ou localiza). */
  className?: string;
  /** Texto à esquerda do cabeçalho do bloco (ex.: o tipo do comando). */
  label?: Node;
  /** Botões extras no cabeçalho, antes de Copiar (ex.: Executar). */
  actions?: Node[];
}

export interface SqlBlock {
  root: HTMLElement;
  /** Troca o SQL (a tela refaz a leitura e o bloco se atualiza, mantendo resumido ou inteiro). */
  setSql(sql: string): void;
  /** O SQL completo, o mesmo que o botão Copiar copia. */
  getSql(): string;
}

/** Resume o texto: primeiras linhas e no máximo `chars` caracteres, com reticências. Null se já cabe. */
export function previewSql(text: string, lines = SQL_PREVIEW_LINES, chars = SQL_PREVIEW_CHARS): string | null {
  const all = text.split("\n");
  let cut = all.length > lines ? all.slice(0, lines).join("\n") : text;
  const tooLong = cut.length > chars;
  if (tooLong) cut = cut.slice(0, chars);
  return all.length > lines || tooLong ? `${cut.trimEnd()}…` : null;
}

export function createSqlBlock(options: SqlBlockOptions): SqlBlock {
  let sql = options.sql;
  let expanded = options.expanded ?? false;
  let copied = false;
  let timer: ReturnType<typeof setTimeout> | undefined;
  const copy = options.copy ?? copyText;
  const show = options.display ?? ((text: string) => text);

  const pre = el("pre", ["sql-block-text", options.className].filter(Boolean).join(" "));
  pre.tabIndex = 0;
  const toggle = el("button", "btn btn-small sql-block-toggle");
  toggle.type = "button";
  toggle.dataset.action = "toggle-sql";
  const copyButton = el("button", "btn btn-small sql-block-copy");
  copyButton.type = "button";
  copyButton.dataset.action = options.copyAction ?? "copy-sql";
  const header = el("div", "sql-block-actions", ...(options.label ? [options.label] : []), el("span", "spacer"), ...(options.actions ?? []), toggle, copyButton);
  const root = el("div", "sql-block", header, pre);

  function paint(): void {
    const text = show(sql);
    const short = previewSql(text);
    pre.replaceChildren(techName(!expanded && short !== null ? short : text));
    pre.dataset.truncated = String(!expanded && short !== null);
    pre.dataset.sql = sql;
    toggle.hidden = short === null;
    toggle.textContent = t(expanded ? "sqlBlock.showLess" : "sqlBlock.showAll");
    copyButton.replaceChildren(icon(copied ? Check : Copy), el("span", undefined, t(copied ? "sqlBlock.copied" : "sqlBlock.copy")));
    copyButton.dataset.copied = String(copied);
  }

  toggle.addEventListener("click", () => {
    expanded = !expanded;
    paint();
  });
  copyButton.addEventListener("click", () => {
    void copy(sql).then((ok) => {
      if (!ok) {
        showToast(t("sqlBlock.copyFailed"), { kind: "error" });
        return;
      }
      copied = true;
      paint();
      clearTimeout(timer);
      timer = setTimeout(() => {
        copied = false;
        paint();
      }, COPIED_MS);
    });
  });
  bind(root, paint);
  return {
    root,
    setSql(next) {
      sql = next;
      paint();
    },
    getSql: () => sql,
  };
}

/**
 * Botão pequeno Copiar para o SQL que aparece resumido numa célula de grade: copia o SQL completo,
 * Nunca o resumo da célula.
 */
/**
 * Botão pequeno de copiar. `cutNotice`: o SQL está cortado; depois de copiar, um aviso
 * diz isso, para ninguém colar meia consulta achando que é a inteira.
 */
export function createCopySqlButton(
  sql: string,
  copy: (text: string) => Promise<boolean> = copyText,
  cutNotice?: () => string,
): HTMLButtonElement {
  const button = el("button", "btn btn-small sql-copy-mini", icon(Copy));
  button.type = "button";
  button.dataset.action = "copy-sql";
  bind(button, (node) => {
    node.title = t("sqlBlock.copy");
    node.setAttribute("aria-label", t("sqlBlock.copy"));
  });
  button.addEventListener("click", (event) => {
    event.stopPropagation();
    void copy(sql).then((ok) => {
      if (!ok) {
        showToast(t("sqlBlock.copyFailed"), { kind: "error" });
        return;
      }
      button.replaceChildren(icon(Check));
      setTimeout(() => button.replaceChildren(icon(Copy)), COPIED_MS);
      if (cutNotice) showToast(cutNotice(), { kind: "warning" });
    });
  });
  return button;
}
