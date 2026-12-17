import type { MaintenanceReport } from "../bridge/commands";
import { bind, getLanguage, t } from "../i18n";
import type { MessageKey } from "../i18n/types";
import { el } from "./dom";

type Change = MaintenanceReport["changes"][number];

const DATE_FIELDS = new Set(["last_analyze", "last_autoanalyze", "last_vacuum", "last_autovacuum", "stats_last_update"]);
const SIZE_FIELDS = new Set(["size_bytes", "data_free"]);

function formatBytes(bytes: number): string {
  const units = ["B", "KB", "MB", "GB", "TB"];
  let value = bytes;
  let unit = 0;
  while (value >= 1024 && unit < units.length - 1) {
    value /= 1024;
    unit += 1;
  }
  return `${unit === 0 ? value : value.toFixed(1)} ${units[unit]}`;
}

/** Valor de um campo em texto simples (datas no idioma, tamanhos em MB, números com separador). */
export function formatField(field: string, value: string | number | null): string {
  if (value === null || value === undefined) return t("interventions.maintenance.never");
  if (DATE_FIELDS.has(field)) {
    const date = new Date(String(value));
    return Number.isNaN(date.getTime()) ? String(value) : date.toLocaleString(getLanguage() === "pt" ? "pt-BR" : "en-US");
  }
  if (typeof value === "number") return SIZE_FIELDS.has(field) ? formatBytes(value) : value.toLocaleString(getLanguage() === "pt" ? "pt-BR" : "en-US");
  return value;
}

function label(field: string): string {
  return t(`interventions.maintenance.fields.${field}` as MessageKey);
}

/** Frase que diz, em linguagem simples, o que o comando faz. */
export function whatItDoes(report: MaintenanceReport): string {
  const key = report.engine === "postgresql" && report.kind === "analyze" ? "pgAnalyze" : report.kind;
  return t(`interventions.maintenance.does.${key}` as MessageKey);
}

/** Explica por que nada mudou de forma visível, conforme o tipo da manutenção. */
export function nothingChangedWhy(report: MaintenanceReport): string {
  return t(`interventions.maintenance.same.${report.kind}` as MessageKey);
}

function row(change: Change): HTMLElement {
  const tr = el("tr", change.changed ? "maintenance-changed" : undefined);
  tr.dataset.field = change.field;
  tr.dataset.changed = String(change.changed);
  tr.append(
    el("td", undefined, label(change.field)),
    el("td", "maintenance-before", formatField(change.field, change.before)),
    el("td", "maintenance-after", formatField(change.field, change.after)),
    el("td", "maintenance-flag", change.changed ? t("interventions.maintenance.changed") : t("interventions.maintenance.unchanged")),
  );
  return tr;
}

function build(report: MaintenanceReport): HTMLElement[] {
  const name = `${report.schema}.${report.table}`;
  const parts: HTMLElement[] = [
    el("p", "maintenance-does", whatItDoes(report)),
    el("p", "field-label", t("interventions.maintenance.title", { table: name })),
  ];
  if (!report.available) {
    parts.push(el("p", "maintenance-note", t("interventions.maintenance.unavailable")));
    return parts;
  }
  parts.push(
    el("p", "maintenance-summary", report.changed
      ? t("interventions.maintenance.summary", { count: String(report.changed) })
      : `${t("interventions.maintenance.nothing")} ${nothingChangedWhy(report)}`),
    el(
      "table",
      "ti-table maintenance-table",
      el(
        "thead",
        undefined,
        el("tr", undefined, el("th", undefined, t("interventions.maintenance.item")), el("th", undefined, t("interventions.maintenance.before")), el("th", undefined, t("interventions.maintenance.after")), el("th")),
      ),
      el("tbody", undefined, ...report.changes.map(row)),
    ),
  );
  if (report.engine === "mysql") parts.push(el("p", "muted maintenance-note", t("interventions.maintenance.mysqlEstimate")));
  return parts;
}

/** O que a manutenção mudou na tabela: a frase do comando e o antes e o depois lado a lado. */
export function maintenanceReport(report: MaintenanceReport): HTMLElement {
  const box = el("div", "maintenance-report");
  box.dataset.kind = report.kind;
  return bind(box, (node) => node.replaceChildren(...build(report)));
}
