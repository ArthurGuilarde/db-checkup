/**
 * Exportar tabela em CSV ou xlsx com a origem escrita no arquivo. Toda grade do app oferece
 * Exportar; o arquivo começa com linhas "rótulo, valor" que dizem de onde a tabela saiu (módulo,
 * tabela, conexão, filtros, data) e o nome do arquivo leva o mesmo: conexão_módulo_tabela_filtro_data.
 * Antes disso só o Inventário e os Acessos exportavam, cada um à sua maneira.
 */
import { FileDown } from "lucide";
import { bridge, type BridgeClient } from "../bridge/client";
import { bind, getLanguage, t } from "../i18n";
import { el } from "./dom";
import { attachPopover } from "./popover";
import { icon } from "./icons";
import { showToast } from "./toast";

export type ExportFormat = "csv" | "xlsx";
export type ExportCell = string | number | boolean | null;

/** De onde a tabela saiu, já no idioma da tela. */
export interface ExportOrigin {
  /** Módulo do app, ex.: "Diagnóstico › Clientes". */
  module: string;
  /** Qual tabela daquele módulo, ex.: "Sessões conectadas". */
  table: string;
  /** Nome da conexão; sem isto vale a conexão ativa (quando houver). */
  connection?: string | null;
  /** Filtros aplicados: `label` vai no arquivo, `slug` (opcional) no nome do arquivo. */
  filters?: { label: string; slug?: string }[];
  /** Linhas a mais no topo do arquivo (ex.: o SQL que gerou o resultado). */
  details?: { label: string; value: string }[];
}

interface Deps {
  client: BridgeClient;
  /** Nome da conexão ativa, para quem não informa a sua. */
  activeConnection(): string | null;
}

let deps: Deps = { client: bridge, activeConnection: () => null };

/** O app liga a exportação ao cliente da ponte e à conexão ativa (app.ts). */
export function configureTableExport(next: Partial<Deps>): void {
  deps = { ...deps, ...next };
}

export function slug(text: string): string {
  return text
    .normalize("NFD")
    .replace(/[\u0300-\u036f]/g, "")
    .replace(/[^A-Za-z0-9]+/g, "-")
    .replace(/^-|-$/g, "")
    .toLowerCase();
}

function connectionOf(origin: ExportOrigin): string | null {
  return origin.connection === undefined ? deps.activeConnection() : origin.connection;
}

/** Nome do arquivo (sem extensão): conexão, módulo, tabela, filtros e data. */
export function exportFilename(origin: ExportOrigin, now: Date = new Date()): string {
  const connection = connectionOf(origin);
  const filters = (origin.filters ?? []).map((f) => slug(f.slug ?? f.label)).filter(Boolean);
  return [connection ? slug(connection) : "", slug(origin.module), slug(origin.table), ...filters, now.toISOString().slice(0, 10)]
    .filter(Boolean)
    .join("_");
}

/** Linhas de origem gravadas no topo do arquivo. */
export function originLines(origin: ExportOrigin, rowCount: number, now: Date = new Date()): string[][] {
  const connection = connectionOf(origin);
  const when = now.toLocaleString(getLanguage() === "pt" ? "pt-BR" : "en-US", { dateStyle: "short", timeStyle: "short" });
  const lines: string[][] = [
    [t("tableExport.origin.app"), t("appName")],
    [t("tableExport.origin.module"), origin.module],
    [t("tableExport.origin.table"), origin.table],
  ];
  if (connection) lines.push([t("tableExport.origin.connection"), connection]);
  const filters = (origin.filters ?? []).map((f) => f.label).filter(Boolean);
  if (filters.length) lines.push([t("tableExport.origin.filters"), filters.join("; ")]);
  for (const d of origin.details ?? []) lines.push([d.label, d.value]);
  lines.push([t("tableExport.origin.exportedAt"), when]);
  lines.push([t("tableExport.origin.rows"), String(rowCount)]);
  return lines;
}

/** Grava a tabela no caminho que a pessoa escolher e avisa onde ficou. */
export async function saveTable(
  format: ExportFormat,
  origin: ExportOrigin,
  headers: string[],
  rows: ExportCell[][],
  client: BridgeClient = deps.client,
): Promise<string | null> {
  const now = new Date();
  const res = await client.call("report.save_table", {
    filename: exportFilename(origin, now),
    format,
    headers,
    rows,
    origin: originLines(origin, rows.length, now),
    sheet: origin.table,
  });
  if (!res.ok) {
    showToast(t("report.failed", { message: res.error.message }), { kind: "error", durationMs: 8000 });
    return null;
  }
  if (res.result.path) showToast(t("tableExport.saved", { path: res.result.path }), { kind: "success", durationMs: 8000 });
  return res.result.path;
}

type DiagnosticsTab = "tables-indexes" | "locks" | "clients" | "access-log" | "server" | "users" | "access" | "queries" | "audit" | "listen" | "tracking" | "overview";

/** Nome do módulo de uma aba do Diagnóstico: "Diagnóstico › Clientes". */
export function diagnosticsModule(tab: DiagnosticsTab): string {
  return `${t("diagnostics.title")} › ${t(`diagnostics.tabs.${tab}`)}`;
}

/**
 * Botão Exportar com o menu CSV / Excel, igual em toda grade. `data-action` export-grid,
 * export-csv e export-xlsx. O menu é um popover nativo com teclado de menu: Esc ou clique
 * fora fecham, setas e Home/End andam entre as opções.
 */
export function createExportMenu(onExport: (format: ExportFormat) => void): HTMLElement {
  const label = el("span");
  const button = el("button", "btn btn-small btn-quiet dg-export-btn", icon(FileDown), label);
  button.type = "button";
  button.dataset.action = "export-grid";
  button.setAttribute("aria-haspopup", "menu");
  const item = (format: ExportFormat): HTMLButtonElement => {
    const node = el("button", "dg-export-item");
    node.type = "button";
    node.dataset.action = `export-${format}`;
    node.setAttribute("role", "menuitem");
    node.addEventListener("click", () => {
      close();
      onExport(format);
    });
    return node;
  };
  const csv = item("csv");
  const xlsx = item("xlsx");
  const menu = el("div", "dg-chooser dg-export-menu", csv, xlsx);
  menu.setAttribute("role", "menu");
  const box = el("div", "dg-export", button, menu);
  const popover = attachPopover(button, menu, { menuItems: () => [csv, xlsx] });
  function close(): void {
    popover.close();
    button.focus();
  }
  return bind(box, () => {
    label.textContent = t("grid.export");
    button.title = t("grid.exportHint");
    csv.textContent = t("grid.exportCsv");
    xlsx.textContent = t("grid.exportXlsx");
  });
}

/** Cabeçalho e linhas de uma tabela montada à mão, pelo texto das células. */
export function domTableData(table: HTMLTableElement): { headers: string[]; rows: ExportCell[][] } {
  const text = (cell: Element): string => (cell.textContent ?? "").replace(/\s+/g, " ").trim();
  const headers = [...table.querySelectorAll("thead th")].map(text);
  const rows = [...table.querySelectorAll("tbody tr")].map((tr) => [...tr.querySelectorAll("td, th")].map((cell) => text(cell) || null));
  return { headers, rows };
}

/** Exportar para uma tabela montada à mão: o menu exporta o que a tabela mostra. */
export function createDomTableExport(table: HTMLTableElement, origin: () => ExportOrigin, client?: BridgeClient): HTMLElement {
  return createExportMenu((format) => {
    const { headers, rows } = domTableData(table);
    void saveTable(format, origin(), headers, rows, client);
  });
}
