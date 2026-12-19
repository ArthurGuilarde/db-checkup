import { bind, t } from "../i18n";
import { el } from "./dom";

/**
 * Anuncia ao leitor de tela a linha escolhida numa grade. `aria-selected` num `<tr>` de
 * `<table>` comum não é lido (só vale em role=grid), então uma região `role="status"` escondida
 * da vista diz "Linha 3 de 120: 4512" ao escolher com seta ou clique. Não anuncia as releituras
 * automáticas: só quem chama `announce` (as ações do usuário).
 */
export interface RowAnnouncer {
  root: HTMLElement;
  /** `rows`: as linhas de dados da tabela (sem isto, as do mesmo tbody com data-key). */
  announce(row: HTMLTableRowElement | null, rows?: HTMLTableRowElement[]): void;
}

/** Texto que identifica a linha: o da primeira célula com texto (pula a caixa de marcar). */
function rowValue(row: HTMLTableRowElement): string {
  for (const cell of row.cells) {
    const text = (cell.textContent ?? "").replace(/\s+/g, " ").trim();
    if (text) return text.length > 80 ? `${text.slice(0, 79)}…` : text;
  }
  return "";
}

export function createRowAnnouncer(): RowAnnouncer {
  let last: { n: string; total: string; value: string } | null = null;
  // a troca de idioma refaz o texto (sem anunciar de novo uma linha diferente)
  const root = bind(el("div", "sr-only"), (node) => {
    node.textContent = !last ? "" : last.value ? t("grid.rowAnnounce", last) : t("grid.rowAnnounceBare", last);
  });
  root.setAttribute("role", "status");
  return {
    root,
    announce(row, list) {
      if (!row) {
        last = null;
        root.textContent = "";
        return;
      }
      const body = row.parentElement;
      const rows = list ?? (body ? [...body.children].filter((r) => (r as HTMLElement).dataset.key !== undefined) : [row]);
      const n = String(rows.indexOf(row) + 1);
      const total = String(rows.length);
      const value = rowValue(row);
      last = { n, total, value };
      root.textContent = value ? t("grid.rowAnnounce", last) : t("grid.rowAnnounceBare", last);
    },
  };
}
