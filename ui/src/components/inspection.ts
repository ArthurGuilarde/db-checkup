/**
 * Inspeção de um item da grade: detalhes, consulta inteira formatada, só os achados
 * daquele item e as ações. Padrão mestre-detalhe: clicar numa linha preenche o
 * painel de inspeção do layout; Esc limpa.
 */
import type { Finding } from "../bridge/commands";
import { bind, t } from "../i18n";
import { el } from "./dom";
import { createFinding } from "./finding";
import type { Layout } from "./layout";
import { mayReveal } from "./reveal";
import { createSqlBlock } from "./sql-block";

export interface InspectionField {
  label: string;
  value: Node | string;
}

export interface InspectionItem {
  /** Tipo do item (session, table, index, log, holder…), só para marcar o painel. */
  kind: string;
  title: string;
  fields: InspectionField[];
  /** Consulta SQL do item com o rótulo que diz se está em execução ou já terminou. */
  query?: { label: string; sql: string; note?: Node | null };
  /** Só os achados deste item. */
  findings: Finding[];
  actions?: HTMLElement | null;
  /** Item que nunca tem achados (um usuário em Acessos): não mostra a seção "Achados (0)". */
  hideFindings?: boolean;
}

const BREAKS = /\s+(FROM|WHERE|GROUP BY|ORDER BY|HAVING|LIMIT|LEFT JOIN|RIGHT JOIN|INNER JOIN|JOIN|SET|VALUES|UNION)\b/gi;

/** Quebra uma consulta de uma linha só antes das cláusulas principais; a que já tem linhas fica como está. */
export function formatSql(sql: string): string {
  const text = sql.trim();
  if (text.includes("\n")) return text;
  return text.replace(BREAKS, (_, word: string) => `\n${word}`);
}

/** Monta o conteúdo do painel; refaz sozinho quando o idioma muda. */
export function renderInspection(build: () => InspectionItem): HTMLElement {
  const root = el("div", "inspection");
  bind(root, (node) => {
    const item = build();
    node.dataset.kind = item.kind;
    const parts: HTMLElement[] = [el("h3", "inspection-title", item.title)];
    if (item.fields.length) {
      const list = el("dl", "inspection-fields");
      for (const field of item.fields) list.append(el("dt", undefined, field.label), el("dd", undefined, field.value));
      parts.push(list);
    }
    if (item.query?.sql) {
      parts.push(el("h4", "inspection-heading", item.query.label), createSqlBlock({ sql: item.query.sql, display: formatSql, expanded: true }).root);
      // a consulta veio cortada; o aviso diz por que e como ver inteira
      if (item.query.note) parts.push(el("div", "inspection-query-note rules-warning", item.query.note));
    }
    if (item.actions) parts.push(el("div", "inspection-actions", item.actions));
    if (!item.hideFindings || item.findings.length) {
      parts.push(el("h4", "inspection-heading", t("inspection.findings", { count: String(item.findings.length) })));
      parts.push(
        item.findings.length
          ? el("div", "inspection-findings", ...item.findings.map((f) => createFinding(f, { expanded: true })))
          : el("p", "muted inspection-none", t("inspection.noFindings")),
      );
    }
    node.replaceChildren(...parts);
  });
  return root;
}

/**
 * Mostra (ou, com null, limpa) um item na Inspeção do layout e abre o painel. Numa atualização
 * automática (`withoutReveal`) só o conteúdo muda: o painel fechado continua fechado.
 * Devolve o conteúdo posto no painel (null quando limpou), para quem chama saber se ele ainda está lá.
 */
export function inspectInLayout(layout: Layout, build: (() => InspectionItem) | null): HTMLElement | null {
  if (!build) {
    layout.setPanelContent(null);
    return null;
  }
  const content = renderInspection(build);
  layout.setPanelContent(content);
  if (mayReveal()) layout.setPanelOpen(true);
  return content;
}

