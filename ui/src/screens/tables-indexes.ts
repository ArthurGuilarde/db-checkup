import { CircleCheck, RefreshCw, Search } from "lucide";
import type { BridgeClient } from "../bridge/client";
import type {
  ConnectionRecord,
  Finding,
  IndexInfo,
  InterventionParams,
  Severity,
  TableInfo,
  UsageStatus,
  TablesIndexesResult,
} from "../bridge/commands";
import { createSqlBlock } from "../components/sql-block";
import { createDataGrid, type DataGrid, type GridColumn } from "../components/data-grid";
import { diagnosticsModule } from "../components/table-export";
import type { InspectionItem } from "../components/inspection";
import { el } from "../components/dom";
import { withProgress } from "../components/progress";
import { showToast } from "../components/toast";
import { severityBadge } from "../components/finding";
import { createFindingList } from "../components/finding-list";
import { runIntervention } from "../components/intervention";
import { icon } from "../components/icons";
import { techName } from "../components/tech";
import { bind, bindAttr, bindText, getLanguage, t, type MessageKey } from "../i18n";
import { renderError } from "./connections";
import { ruleErrorItem } from "./rule-errors";
import { gateIntervention } from "../components/privileges";

type Kind = "tables" | "indexes";
type TableFilter = "all" | "with_findings" | "no_primary_key" | "inactive";
type IndexFilter = "all" | "with_findings" | "unused" | "duplicate_or_redundant" | "inactive";

const SEVERITY_RANK: Record<Severity, number> = { critical: 0, warning: 1, info: 2 };
/** Selo de uso: todas, só ativas, não ativas (parada + inativa), parada, inativa. */
export type UsageFilter = "all" | "active" | "not_active" | "idle" | "inactive";
const USAGE_FILTERS: UsageFilter[] = ["all", "active", "not_active", "idle", "inactive"];
export function matchesUsage(filter: UsageFilter, status: UsageStatus): boolean {
  if (filter === "all") return true;
  if (filter === "not_active") return status === "idle" || status === "inactive";
  return status === filter;
}

const TABLE_FILTERS: TableFilter[] = ["all", "with_findings", "no_primary_key", "inactive"];
const INDEX_FILTERS: IndexFilter[] = ["all", "with_findings", "unused", "duplicate_or_redundant", "inactive"];

function locale(): string {
  return getLanguage() === "pt" ? "pt-BR" : "en-US";
}

export function formatNumber(value: number): string {
  return new Intl.NumberFormat(locale()).format(value);
}

/** Tamanho em B, kB, MB, GB ou TB (base 1024, como o banco mostra). */
export function formatBytes(value: number | null): string {
  if (value === null) return "—";
  const units = ["B", "kB", "MB", "GB", "TB"];
  let size = value;
  let unit = 0;
  while (size >= 1024 && unit < units.length - 1) {
    size /= 1024;
    unit++;
  }
  const digits = unit === 0 || size >= 100 ? 0 : 1;
  return `${new Intl.NumberFormat(locale(), { maximumFractionDigits: digits }).format(size)} ${units[unit]}`;
}

export function formatPercent(value: number): string {
  return `${new Intl.NumberFormat(locale(), { maximumFractionDigits: 1 }).format(value)}%`;
}

export function formatDateTime(iso: string): string {
  const date = new Date(iso);
  if (Number.isNaN(date.getTime())) return iso;
  return new Intl.DateTimeFormat(locale(), { dateStyle: "short", timeStyle: "medium" }).format(date);
}

export const tableKey = (schema: string, table: string): string => `${schema}\u0000${table}`;
export const indexKey = (schema: string, table: string, index: string): string => `${schema}\u0000${table}\u0000${index}`;

/** Liga cada achado à tabela ou ao índice pelas colunas da regra (index_* ou table_*). */
export function findingsByObject(findings: Finding[]): {
  tables: Map<string, Finding[]>;
  indexes: Map<string, Finding[]>;
} {
  const tables = new Map<string, Finding[]>();
  const indexes = new Map<string, Finding[]>();
  const add = (map: Map<string, Finding[]>, key: string, finding: Finding): void => {
    map.set(key, [...(map.get(key) ?? []), finding]);
  };
  for (const finding of findings) {
    const v = finding.values;
    if (v.index_name !== undefined && v.table_name !== undefined) {
      add(indexes, indexKey(v.index_schema ?? v.table_schema ?? "", v.table_name, v.index_name), finding);
    } else if (v.table_name !== undefined) {
      add(tables, tableKey(v.table_schema ?? "", v.table_name), finding);
    }
  }
  return { tables, indexes };
}

export function worst(findings: Finding[]): number {
  return findings.reduce((min, f) => Math.min(min, SEVERITY_RANK[f.severity]), 9);
}

/** Qualidade: um selo por achado (severidade + título no idioma) ou "ok". */
export function quality(findings: Finding[]): HTMLElement {
  const cell = el("div", "ti-quality");
  if (!findings.length) {
    cell.append(el("span", "ti-ok", icon(CircleCheck), bindText(el("span"), "tablesIndexes.ok")));
    return cell;
  }
  const sorted = findings.toSorted((a, b) => SEVERITY_RANK[a.severity] - SEVERITY_RANK[b.severity]);
  // A contagem aparece primeiro, antes dos selos
  const count = el("span", "ti-quality-count", String(findings.length));
  count.title = String(findings.length);
  cell.append(count);
  for (const finding of sorted) {
    const title = bind(el("span", "ti-quality-title"), (node) => {
      node.textContent = finding.templates[getLanguage()].title;
    });
    const badge = el("span", "ti-quality-item", severityBadge(finding.severity), title);
    badge.dataset.rule = finding.rule_id;
    cell.append(badge);
  }
  return cell;
}

type Column<Row> = GridColumn<Row>;

export interface TablesIndexesView {
  root: HTMLElement;
  /** Lê de novo o inventário e os achados da conexão escolhida. */
  refresh(): Promise<TablesIndexesResult | null>;
  /** Troca de conexão: limpa o que foi lido da anterior. */
  reset(): void;
  result(): TablesIndexesResult | null;
  /** Mostra só os índices de uma tabela (vindo do diagrama ER); `null` tira o filtro. */
  focusTable(schema: string, table: string): void;
  clearFocus(): void;
}

export interface TablesIndexesDeps {
  connectionId: () => number;
  connection: (id: number) => ConnectionRecord | undefined;
  askPassword: (record: ConnectionRecord) => Promise<string | null>;
  /** Leva aos achados da tabela na Visão geral. */
  openFindings?: (schema: string, table: string) => void;
  /** Mostra o item selecionado na Inspeção; null limpa. */
  inspect?: (build: (() => InspectionItem) | null) => void;
}

/** Tela de índices e tabelas: inventário ordenável, busca, filtros e achados. */
export function createTablesIndexesView(client: BridgeClient, deps: TablesIndexesDeps): TablesIndexesView {
  let current: TablesIndexesResult | null = null;
  let kind: Kind = "tables";
  let search = "";
  let focus: { schema: string; table: string } | null = null;
  let usageFilter: UsageFilter = "all";
  let schemaFilter = "";
  let tableFilter: TableFilter = "all";
  let indexFilter: IndexFilter = "all";
  let maps = findingsByObject([]);

  const refreshLabel = bindText(el("span"), "tablesIndexes.refresh");
  // Clicar numa linha abre os detalhes e os achados só daquele item na Inspeção
  const onSelectKey = (key: string | null): void => {
      const inventory = current?.inventory;
      if (key === null || !inventory) {
        deps.inspect?.(null);
        return;
      }
      const map = findingsByObject(current?.findings ?? []);
      const table = inventory.tables.find((r) => tableKey(r.schema, r.name) === key);
      if (table) {
        deps.inspect?.(() => ({
          kind: "table",
          title: `${table.schema}.${table.name}`,
          fields: [
            { label: t("tablesIndexes.col.rows"), value: formatNumber(table.estimated_rows) },
            { label: t("tablesIndexes.col.size"), value: formatBytes(table.total_bytes) },
            { label: t("tablesIndexes.col.indexes"), value: formatNumber(table.index_count) },
            { label: t("inspection.primaryKey"), value: table.has_primary_key ? "✓" : "✗" },
          ],
          findings: map.tables.get(key) ?? [],
        }));
        return;
      }
      const index = inventory.indexes.find((r) => indexKey(r.schema, r.table, r.name) === key);
      if (index) {
        deps.inspect?.(() => ({
          kind: "index",
          title: `${index.schema}.${index.table} · ${index.name}`,
          fields: [
            { label: t("tablesIndexes.col.columns"), value: index.columns },
            { label: t("tablesIndexes.col.size"), value: formatBytes(index.bytes) },
            { label: t("tablesIndexes.col.rowsRead"), value: formatNumber(index.rows_read) },
          ],
          query: index.definition ? { label: t("tablesIndexes.actions.recreate"), sql: index.definition } : undefined,
          findings: map.indexes.get(key) ?? [],
        }));
        return;
      }
      deps.inspect?.(null);
  };
  // uma grade por tipo; refeita só se o conjunto de colunas mudou (outro banco, uso disponível)
  const grids: Partial<Record<Kind, { signature: string; grid: DataGrid<never> }>> = {};
  function gridFor<Row>(which: Kind, columns: Column<Row>[], rowKey: (r: Row) => string, defaultSort: string, signatureOf: (r: Row) => string): DataGrid<Row> {
    const signature = columns.map((c) => c.key).join(",");
    const held = grids[which];
    if (held && held.signature === signature) return held.grid as unknown as DataGrid<Row>;
    const grid = createDataGrid<Row>({
      id: `inventory-${which}`,
      // Exportar fica na barra da grade (antes eram botões da tela), com a origem no arquivo
      exportOrigin: () => ({
        module: diagnosticsModule("tables-indexes"),
        table: t(which === "tables" ? "tableExport.tables.inventoryTables" : "tableExport.tables.inventoryIndexes"),
        connection: current?.connection.name ?? null,
        filters: exportFilters(),
      }),
      exportClient: client,
      columns,
      rowKey,
      defaultSort: { key: defaultSort, dir: "desc" },
      rowSignature: signatureOf,
      tableAttrs: { kind: which },
      onSelect: (_row, key) => onSelectKey(key),
    });
    grids[which] = { signature, grid: grid as unknown as DataGrid<never> };
    return grid;
  }
  const refreshButton = el("button", "btn btn-primary", icon(RefreshCw), refreshLabel);
  refreshButton.type = "button";
  refreshButton.dataset.action = "refresh-inventory";
  refreshButton.addEventListener("click", () => void view.refresh());
  const readAt = el("span", "ti-read-at muted");
  const status = el("div", "conn-status");
  status.hidden = true;

  const kindButtons = (["tables", "indexes"] as Kind[]).map((value) => {
    const button = el("button", "ti-kind");
    button.type = "button";
    button.dataset.kind = value;
    button.addEventListener("click", () => {
      kind = value;
      render();
    });
    return button;
  });
  const searchInput = el("input", "field-input ti-search");
  searchInput.type = "search";
  searchInput.name = "search";
  bindAttr(searchInput, "placeholder", "tablesIndexes.search");
  bindAttr(searchInput, "aria-label", "tablesIndexes.search");
  searchInput.addEventListener("input", () => {
    search = searchInput.value.trim().toLowerCase();
    render();
  });
  const filterSelect = el("select", "field-input ti-filter");
  filterSelect.name = "filter";
  bindAttr(filterSelect, "aria-label", "tablesIndexes.filter");
  filterSelect.addEventListener("change", () => {
    if (kind === "tables") tableFilter = filterSelect.value as TableFilter;
    else indexFilter = filterSelect.value as IndexFilter;
    render();
  });

  const usageSelect = el("select", "field-input ti-filter");
  usageSelect.name = "usage-filter";
  bindAttr(usageSelect, "aria-label", "tablesIndexes.usageFilter");
  usageSelect.addEventListener("change", () => {
    usageFilter = usageSelect.value as UsageFilter;
    render();
  });
  const schemaSelect = el("select", "field-input ti-filter");
  schemaSelect.name = "schema-filter";
  bindAttr(schemaSelect, "aria-label", "tablesIndexes.schemaFilter");
  schemaSelect.addEventListener("change", () => {
    schemaFilter = schemaSelect.value;
    render();
  });
  /** Filtros em uso, para a origem e o nome do arquivo exportado. */
  function exportFilters(): { label: string; slug: string }[] {
    const list: { label: string; slug: string }[] = [];
    if (usageFilter !== "all") list.push({ label: `${t("tablesIndexes.usageFilter")}: ${t(`tablesIndexes.usageFilters.${usageFilter}`)}`, slug: usageFilter });
    if (schemaFilter) list.push({ label: `${t("tablesIndexes.schemaFilter")}: ${schemaFilter}`, slug: schemaFilter });
    if (search) list.push({ label: `${t("tableExport.origin.search")}: ${search}`, slug: "busca" });
    return list.length ? list : [{ label: "", slug: "todas" }];
  }

  const notes = el("div", "ti-notes");
  const focusLabel = el("span", "ti-focus-label");
  const focusClear = bindText(el("button", "btn btn-small"), "tablesIndexes.focusClear");
  focusClear.type = "button";
  focusClear.dataset.action = "clear-focus";
  focusClear.addEventListener("click", () => view.clearFocus());
  const focusFindings = bindText(el("button", "btn btn-small"), "tablesIndexes.focusFindings");
  focusFindings.type = "button";
  focusFindings.dataset.action = "focus-findings";
  focusFindings.hidden = deps.openFindings === undefined;
  focusFindings.addEventListener("click", () => {
    if (focus) deps.openFindings?.(focus.schema, focus.table);
  });
  const focusChip = el("div", "ti-focus", focusLabel, focusFindings, focusClear);
  focusChip.hidden = true;
  const tableHost = el("div", "ti-table-wrap");
  const findingsHost = el("div", "ti-findings");
  const body = el(
    "div",
    "ti-body",
    el(
      "div",
      "ti-toolbar",
      el("div", "ti-kinds", ...kindButtons),
      el("label", "ti-search-wrap", icon(Search), searchInput),
      filterSelect,
      usageSelect,
      schemaSelect,
    ),
    focusChip,
    notes,
    tableHost,
    findingsHost,
  );
  body.hidden = true;
  const root = el(
    "div",
    "ti-view",
    el("div", "ti-header", refreshButton, readAt, el("span", "spacer")),
    status,
    body,
  );
  // números, datas e rótulos mudam com o idioma
  bind(root, () => {
    if (current) render();
  });

  function matchesSearch(...texts: string[]): boolean {
    return !search || texts.some((text) => text.toLowerCase().includes(search));
  }

  function tableColumns(): Column<TableInfo>[] {
    const findings = (row: TableInfo): Finding[] => maps.tables.get(tableKey(row.schema, row.name)) ?? [];
    return [
      { key: "name", label: "tablesIndexes.col.table", value: (r) => `${r.schema}.${r.name}`, render: (r) => techName(`${r.schema}.${r.name}`) },
      { key: "estimated_rows", label: "tablesIndexes.col.rows", numeric: true, value: (r) => r.estimated_rows, render: (r) => formatNumber(r.estimated_rows) },
      { key: "data_bytes", label: "tablesIndexes.col.data", numeric: true, value: (r) => r.data_bytes, render: (r) => formatBytes(r.data_bytes) },
      { key: "index_bytes", label: "tablesIndexes.col.indexes", numeric: true, value: (r) => r.index_bytes, render: (r) => formatBytes(r.index_bytes) },
      { key: "total_bytes", label: "tablesIndexes.col.total", numeric: true, value: (r) => r.total_bytes, render: (r) => formatBytes(r.total_bytes) },
      { key: "full_scan_rows", label: "tablesIndexes.col.fullScanRows", numeric: true, value: (r) => r.full_scan_rows, render: (r) => formatNumber(r.full_scan_rows) },
      { key: "index_rows", label: "tablesIndexes.col.indexRows", numeric: true, value: (r) => r.index_rows, render: (r) => formatNumber(r.index_rows) },
      ...(current?.inventory.engine === "mysql" ? maintenanceColumns() : []),
      ...usageColumns<TableInfo>(),
      { key: "quality", label: "tablesIndexes.col.quality", value: (r) => worst(findings(r)), exportValue: (r) => findings(r).map((f) => f.templates[getLanguage()].title).join("; ") || t("tablesIndexes.ok"), render: (r) => quality(findings(r)) },
      // PostgreSQL: ANALYZE e VACUUM; MySQL: ANALYZE TABLE e OPTIMIZE TABLE
      { key: "actions", label: "tablesIndexes.col.actions" as MessageKey, noExport: true, value: () => 0, render: tableActions },
    ];
  }

  /** Coluna "Último uso" com o selo ativa, parada ou inativa; só onde o servidor informa o uso. */
  function usageColumns<Row extends { last_used_at: string | null; last_used_days: number | null; usage_status: UsageStatus; usage_window_days: number | null }>(): Column<Row>[] {
    if (!current?.inventory.usage_supported) return [];
    const since = current.inventory.stats_since;
    return [
      {
        key: "last_used_days",
        label: "tablesIndexes.col.lastUse",
        // ordena do mais recente para o mais antigo; quem nunca foi usado fica por último
        value: (r) => r.last_used_days ?? Number.MAX_SAFE_INTEGER,
        exportValue: (r) => `${r.last_used_at ? r.last_used_at.slice(0, 10) : t("tablesIndexes.usage.never")} · ${t(`tablesIndexes.usage.${r.usage_status}` as MessageKey)}`,
        render: (r) => {
          const text =
            r.last_used_at !== null && r.last_used_days !== null
              ? `${r.last_used_at.slice(0, 10)} · ${t("tablesIndexes.statsDays", { days: formatNumber(r.last_used_days) })}`
              : r.usage_status === "insufficient"
                ? t("tablesIndexes.usage.noData")
                : r.usage_window_days !== null
                  ? t("tablesIndexes.usage.neverDays", { days: formatNumber(r.usage_window_days) })
                  : since
                  ? t("tablesIndexes.usage.neverSince", { date: since })
                  : t("tablesIndexes.usage.never");
          const badge = el("span", "ti-flag ti-usage", t(`tablesIndexes.usage.${r.usage_status}` as MessageKey));
          badge.dataset.usage = r.usage_status;
          return el("span", "ti-flag-cell", el("span", undefined, text), badge);
        },
      },
    ];
  }

  /** Fragmentação e idade das estatísticas, só no MySQL. Os selos usam os limites de Configurações. */
  function maintenanceColumns(): Column<TableInfo>[] {
    const limit = (id: string, fallback: number): number => current?.limits?.[id] ?? fallback;
    const fragmented = (r: TableInfo): boolean =>
      r.free_bytes !== null &&
      r.free_pct !== null &&
      r.free_bytes >= limit("fragmentation_min_mb", 100) * 1_048_576 &&
      r.free_pct >= limit("fragmentation_min_pct", 20);
    const stale = (r: TableInfo): boolean =>
      r.stats_age_days !== null && r.stats_age_days >= limit("stale_stats_days", 30);
    const badge = (key: MessageKey): HTMLElement => {
      const node = el("span", "ti-flag", t(key));
      node.dataset.flag = key;
      return node;
    };
    return [
      {
        key: "free_bytes",
        label: "tablesIndexes.col.freeSpace",
        numeric: true,
        value: (r) => r.free_bytes ?? -1,
        render: (r) => {
          if (r.free_bytes === null || r.free_pct === null) return "—";
          const cell = el("span", undefined, `${formatBytes(r.free_bytes)} (${formatPercent(r.free_pct)})`);
          return fragmented(r) ? el("span", "ti-flag-cell", cell, badge("tablesIndexes.flag.fragmented")) : cell;
        },
      },
      {
        key: "stats_age_days",
        label: "tablesIndexes.col.statsAge",
        numeric: true,
        value: (r) => r.stats_age_days ?? -1,
        render: (r) => {
          if (r.stats_updated_at === null || r.stats_age_days === null) {
            return current?.inventory.table_stats_available === false ? "—" : t("tablesIndexes.statsNone");
          }
          const cell = el("span", undefined, t("tablesIndexes.statsDays", { days: formatNumber(r.stats_age_days) }));
          cell.title = formatDateTime(r.stats_updated_at);
          return stale(r) ? el("span", "ti-flag-cell", cell, badge("tablesIndexes.flag.staleStats")) : cell;
        },
      },
    ];
  }

  function actionButton(label: MessageKey, hint: MessageKey, action: string, run: () => Promise<unknown>): HTMLButtonElement {
    const button = el("button", "btn btn-small btn-danger-ghost", bindText(el("span"), label));
    button.type = "button";
    button.dataset.action = action;
    bindAttr(button, "title", hint);
    button.addEventListener("click", () => {
      button.disabled = true;
      void run().finally(() => {
        button.disabled = false;
      });
    });
    return button;
  }

  async function intervene(intervention: string, params: InterventionParams, extra?: () => HTMLElement): Promise<void> {
    const outcome = await runIntervention(client, deps.connectionId(), intervention, params, {
      askPassword: deps.askPassword,
      ...(extra ? { extra } : {}),
    });
    // depois de executar, relê o inventário e os achados
    if (outcome === "done") await view.refresh();
  }

  /** Aviso de custo do OPTIMIZE (MySQL): tamanho da tabela e, acima do limite de tabela grande, destaque. */
  function optimizeCost(row: TableInfo): HTMLElement {
    const largeBytes = (current?.limits?.large_table_mb ?? 100) * 1_048_576;
    const big = row.total_bytes >= largeBytes;
    const block = el(
      "div",
      big ? "intervention-warning intervention-warning-big" : "intervention-warning",
      el("p", undefined, t("tablesIndexes.actions.optimizeSize", { size: formatBytes(row.total_bytes) })),
      el("p", undefined, t(big ? "tablesIndexes.actions.optimizeBig" : "tablesIndexes.actions.optimizeCost")),
    );
    block.dataset.cost = big ? "big" : "normal";
    return block;
  }

  function tableActions(row: TableInfo): HTMLElement {
    const params = { schema: row.schema, table: row.name };
    if (current?.inventory.engine === "mysql") {
      const analyze = actionButton("tablesIndexes.actions.analyzeMysql", "tablesIndexes.actions.analyzeMysqlHint", "analyze-table", () =>
        intervene("mysql.tables.analyze", params),
      );
      const optimize = actionButton("tablesIndexes.actions.optimize", "tablesIndexes.actions.optimizeHint", "optimize-table", () =>
        intervene("mysql.tables.optimize", params, () => optimizeCost(row)),
      );
      analyze.dataset.table = `${row.schema}.${row.name}`;
      optimize.dataset.table = `${row.schema}.${row.name}`;
      gateIntervention(analyze, deps.connectionId, "mysql.tables.analyze");
      gateIntervention(optimize, deps.connectionId, "mysql.tables.optimize");
      return el("span", "session-actions", analyze, optimize);
    }
    const analyze = actionButton("tablesIndexes.actions.analyze", "tablesIndexes.actions.analyzeHint", "analyze-table", () =>
      intervene("postgresql.tables.analyze", params),
    );
    const vacuum = actionButton("tablesIndexes.actions.vacuum", "tablesIndexes.actions.vacuumHint", "vacuum-table", () =>
      intervene("postgresql.tables.vacuum", params),
    );
    analyze.dataset.table = `${row.schema}.${row.name}`;
    vacuum.dataset.table = `${row.schema}.${row.name}`;
    gateIntervention(analyze, deps.connectionId, "postgresql.tables.analyze");
    gateIntervention(vacuum, deps.connectionId, "postgresql.tables.vacuum");
    return el("span", "session-actions", analyze, vacuum);
  }

  /** Apagar índice só nos que as regras julgam duplicados ou redundantes, e nunca nos de constraint. */
  function canDrop(row: IndexInfo, own: Finding[]): boolean {
    if (row.is_primary || row.is_unique || row.backs_constraint) return false;
    return own.some((f) => f.rule_id.endsWith(".indexes.duplicate") || f.rule_id.endsWith(".indexes.redundant"));
  }

  /** O que o diálogo mostra a mais antes de apagar: o comando para recriar e o aviso. */
  function recreateBlock(row: IndexInfo): HTMLElement {
    return el(
      "div",
      "intervention-extra",
      bindText(el("p", "field-label"), "tablesIndexes.actions.recreate"),
      createSqlBlock({ sql: row.definition || "—", expanded: true, className: "intervention-sql intervention-recreate", copyAction: "copy-recreate" }).root,
      bindText(el("p", "rules-warning"), "tablesIndexes.actions.noUndo"),
    );
  }

  function indexActions(row: IndexInfo, own: Finding[]): Node | string {
    if (!canDrop(row, own)) return "—";
    const params: InterventionParams =
      current?.inventory.engine === "mysql"
        ? { schema: row.schema, table: row.table, index: row.name }
        : { schema: row.schema, index: row.name };
    const engine = current?.inventory.engine ?? "postgresql";
    const button = actionButton("tablesIndexes.actions.drop", "tablesIndexes.actions.dropHint", "drop-index", () =>
      intervene(`${engine}.indexes.drop`, params, () => recreateBlock(row)),
    );
    button.dataset.index = row.name;
    gateIntervention(button, deps.connectionId, `${engine}.indexes.drop`);
    return button;
  }

  function indexColumns(): Column<IndexInfo>[] {
    const findings = (row: IndexInfo): Finding[] => maps.indexes.get(indexKey(row.schema, row.table, row.name)) ?? [];
    const type = (row: IndexInfo): string => (row.is_primary ? "PRIMARY KEY" : row.is_unique ? "UNIQUE" : "");
    return [
      { key: "name", label: "tablesIndexes.col.index", value: (r) => r.name, render: (r) => techName(r.name) },
      { key: "table", label: "tablesIndexes.col.table", value: (r) => `${r.schema}.${r.table}`, render: (r) => techName(`${r.schema}.${r.table}`) },
      { key: "columns", label: "tablesIndexes.col.columns", value: (r) => r.columns, render: (r) => techName(r.columns) },
      { key: "type", label: "tablesIndexes.col.type", value: type, render: (r) => (type(r) ? techName(type(r)) : "—") },
      { key: "bytes", label: "tablesIndexes.col.size", numeric: true, value: (r) => r.bytes ?? -1, render: (r) => formatBytes(r.bytes) },
      { key: "rows_read", label: "tablesIndexes.col.rowsRead", numeric: true, value: (r) => r.rows_read, render: (r) => formatNumber(r.rows_read) },
      ...usageColumns<IndexInfo>(),
      { key: "quality", label: "tablesIndexes.col.quality", value: (r) => worst(findings(r)), exportValue: (r) => findings(r).map((f) => f.templates[getLanguage()].title).join("; ") || t("tablesIndexes.ok"), render: (r) => quality(findings(r)) },
      { key: "actions", label: "tablesIndexes.col.actions", noExport: true, value: (r) => (canDrop(r, findings(r)) ? 0 : 1), render: (r) => indexActions(r, findings(r)) },
    ];
  }

  function renderFilters(): void {
    const usage = Boolean(current?.inventory.usage_supported);
    const values: string[] = (kind === "tables" ? TABLE_FILTERS : INDEX_FILTERS).filter((v) => usage || v !== "inactive");
    const selected = kind === "tables" ? tableFilter : indexFilter;
    filterSelect.replaceChildren(
      ...values.map((value) => {
        const option = el("option", undefined, t(`tablesIndexes.filters.${kind}.${value}` as MessageKey));
        option.value = value;
        return option;
      }),
    );
    filterSelect.value = selected;
    usageSelect.hidden = !usage;
    if (!usage) usageFilter = "all";
    usageSelect.replaceChildren(
      ...USAGE_FILTERS.map((value) => {
        const option = el("option", undefined, t(`tablesIndexes.usageFilters.${value}` as MessageKey));
        option.value = value;
        return option;
      }),
    );
    usageSelect.value = usageFilter;
    const schemas = [...new Set([...(current?.inventory.tables ?? []), ...(current?.inventory.indexes ?? [])].map((r) => r.schema))].sort();
    if (schemaFilter && !schemas.includes(schemaFilter)) schemaFilter = "";
    schemaSelect.hidden = schemas.length < 2;
    schemaSelect.replaceChildren(
      ...["", ...schemas].map((value) => {
        const option = el("option", undefined, value || t("tablesIndexes.allSchemas"));
        option.value = value;
        return option;
      }),
    );
    schemaSelect.value = schemaFilter;
  }

  function renderFocus(): void {
    focusChip.hidden = focus === null;
    bind(focusLabel, (node) => {
      node.replaceChildren(...(focus ? [t("tablesIndexes.focus"), " ", techName(`${focus.schema}.${focus.table}`)] : []));
    });
  }

  function render(): void {
    renderFocus();
    if (!current) return;
    const { inventory, findings, errors } = current;
    const map = findingsByObject(findings);
    maps = map;
    for (const button of kindButtons) {
      const which = button.dataset.kind as Kind;
      const count = which === "tables" ? inventory.tables.length : inventory.indexes.length;
      button.textContent = t(`tablesIndexes.kind.${which}`, { count: formatNumber(count) });
      button.setAttribute("aria-pressed", String(which === kind));
    }
    renderFilters();

    const noteItems: HTMLElement[] = [];
    if (inventory.stats_since) {
      noteItems.push(el("p", "muted", t("tablesIndexes.statsSince", { date: inventory.stats_since })));
    }
    if (inventory.usage_note) {
      const note = el("p", inventory.usage_note === "unavailable" ? "rules-warning" : "muted");
      note.dataset.note = `usage-${inventory.usage_note}`;
      note.textContent = t(inventory.usage_note === "unavailable" ? "tablesIndexes.usage.noteUnavailable" : "tablesIndexes.usage.noteBuilding", {
        days: formatNumber(inventory.usage_history_days ?? 0),
        limit: formatNumber(current?.limits?.inactivity_days ?? 60),
      });
      noteItems.push(note);
    }
    if (!inventory.table_stats_available) {
      const note = el("p", "rules-warning");
      note.dataset.note = "table-stats";
      note.append(t("tablesIndexes.tableStatsUnavailable"), " ", techName("mysql.innodb_table_stats"));
      noteItems.push(note);
    }
    if (!inventory.index_sizes_available) {
      const note = el("p", "rules-warning");
      note.dataset.note = "sizes";
      note.append(t("tablesIndexes.sizesUnavailable"), " ", techName("mysql.innodb_index_stats"));
      noteItems.push(note);
    }
    if (inventory.truncated) {
      const note = el("p", "rules-warning", t("tablesIndexes.truncated"));
      note.dataset.note = "truncated";
      noteItems.push(note);
    }
    notes.replaceChildren(...noteItems);

    const hasFindings = (list: Finding[] | undefined): boolean => Boolean(list?.length);
    const ruleIn = (list: Finding[] | undefined, ...suffixes: string[]): boolean =>
      Boolean(list?.some((f) => suffixes.some((s) => f.rule_id.endsWith(s))));
    // a seleção é de uma grade só: trocar de tipo limpa a outra e a Inspeção
    const other = grids[kind === "tables" ? "indexes" : "tables"];
    if (other?.grid.selectedKey() != null) other.grid.select(null);
    let table: HTMLElement;
    let shown: number;
    if (kind === "tables") {
      const rows = inventory.tables.filter((row) => {
        const own = map.tables.get(tableKey(row.schema, row.name));
        if (tableFilter === "with_findings" && !hasFindings(own)) return false;
        if (tableFilter === "no_primary_key" && row.has_primary_key) return false;
        if (tableFilter === "inactive" && row.usage_status !== "inactive") return false;
        if (focus && (row.schema !== focus.schema || row.name !== focus.table)) return false;
        if (!matchesUsage(usageFilter, row.usage_status) || (schemaFilter && row.schema !== schemaFilter)) return false;
        return matchesSearch(row.schema, row.name);
      });
      shown = rows.length;
      const grid = gridFor<TableInfo>("tables", tableColumns(), (r) => tableKey(r.schema, r.name), "total_bytes", (r) => JSON.stringify([r, map.tables.get(tableKey(r.schema, r.name)) ?? []]));
      grid.setRows(rows);
      table = grid.root;
    } else {
      const rows = inventory.indexes.filter((row) => {
        const own = map.indexes.get(indexKey(row.schema, row.table, row.name));
        if (indexFilter === "with_findings" && !hasFindings(own)) return false;
        if (indexFilter === "unused" && !ruleIn(own, ".indexes.unused")) return false;
        if (indexFilter === "inactive" && row.usage_status !== "inactive") return false;
        if (indexFilter === "duplicate_or_redundant" && !ruleIn(own, ".indexes.duplicate", ".indexes.redundant")) {
          return false;
        }
        if (focus && (row.schema !== focus.schema || row.table !== focus.table)) return false;
        if (!matchesUsage(usageFilter, row.usage_status) || (schemaFilter && row.schema !== schemaFilter)) return false;
        return matchesSearch(row.schema, row.table, row.name, row.columns);
      });
      shown = rows.length;
      const grid = gridFor<IndexInfo>("indexes", indexColumns(), (r) => indexKey(r.schema, r.table, r.name), "bytes", (r) => JSON.stringify([r, map.indexes.get(indexKey(r.schema, r.table, r.name)) ?? []]));
      grid.setRows(rows);
      table = grid.root;
    }
    tableHost.replaceChildren(
      shown ? table : el("p", "diag-empty ti-empty", t("tablesIndexes.noMatch")),
    );

    const visibleFindings = findings.filter((f) =>
      (focus === null || f.values.table_name === focus.table) &&
      matchesSearch(f.object, f.templates[getLanguage()].title, ...Object.values(f.values)),
    );
    const findingNodes: HTMLElement[] = [el("h3", "ti-findings-title", t("tablesIndexes.findingsTitle", { count: formatNumber(visibleFindings.length) }))];
    if (errors.length) {
      findingNodes.push(
        el(
          "section",
          "diag-errors",
          el("h3", undefined, t("diagnostics.errorsTitle")),
          el("ul", undefined, ...errors.map(ruleErrorItem)),
        ),
      );
    }
    if (visibleFindings.length) {
      findingNodes.push(createFindingList(visibleFindings));
    } else {
      findingNodes.push(el("p", "diag-empty", t(current.rules_run ? "tablesIndexes.noFindings" : "diagnostics.noRules")));
    }
    // a lista completa fica recolhida sob a grade (o item selecionado mostra os dele na
    // Inspeção); os erros de regra continuam à vista
    const [findingsTitle, ...findingsRest] = findingNodes;
    const isError = (n: HTMLElement): boolean => n.classList.contains("diag-errors");
    findingsHost.replaceChildren(
      ...findingsRest.filter(isError),
      el(
        "details",
        "ti-findings-details",
        el("summary", undefined, findingsTitle as HTMLElement),
        ...findingsRest.filter((n) => !isError(n)),
      ),
    );
    readAt.textContent = t("tablesIndexes.readAt", { time: formatDateTime(current.read_at) });
    body.hidden = false;
  }

  async function load(): Promise<TablesIndexesResult | null> {
    const id = deps.connectionId();
    const call = (params: { password?: string }): ReturnType<typeof client.call<"inventory.tables_indexes">> =>
      withProgress(client, status, (run_id) => client.call("inventory.tables_indexes", { id, run_id, ...params }));
    let res = await call({});
    if (!res.ok && res.error.code === "password_required") {
      const record = deps.connection(id);
      const password = record ? await deps.askPassword(record) : null;
      if (password === null) return null;
      res = await call({ password });
    }
    if (res.ok && res.result.cancelled) showToast(t("progress.cancelledNote"), { kind: "warning" });
    if (!res.ok) {
      renderError(status, res.error);
      return null;
    }
    return res.result;
  }

  const view: TablesIndexesView = {
    root,
    result: () => current,
    focusTable(schema, table) {
      focus = { schema, table };
      kind = "indexes";
      render();
    },
    clearFocus() {
      focus = null;
      render();
    },
    reset() {
      current = null;
      body.hidden = true;
      status.hidden = true;
      readAt.textContent = "";
    },
    async refresh() {
      refreshButton.disabled = true;
      status.hidden = true;
      const result = await load();
      refreshButton.disabled = false;
      if (result) {
        current = result;
        render();
      }
      return result;
    },
  };
  return view;
}
