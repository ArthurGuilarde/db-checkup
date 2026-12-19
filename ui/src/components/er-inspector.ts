import { Check, Copy, ExternalLink } from "lucide";
import type { Finding, IndexInfo, SchemaRelation, SchemaTable, TablesIndexesResult } from "../bridge/commands";
import { bind, bindAttr, bindText, t, type MessageKey } from "../i18n";
import { findingsByObject, formatBytes, formatNumber, indexKey, quality, tableKey } from "../screens/tables-indexes";
import { el } from "./dom";
import { setupTabs } from "./tabs";
import { createInlineLoading } from "./loading";
import { copyText } from "./finding";
import { icon } from "./icons";
import { showToast } from "./toast";
import { techName } from "./tech";

export type InspectorTab = "columns" | "relations" | "indexes" | "ddl";
export const INSPECTOR_TABS: InspectorTab[] = ["columns", "relations", "indexes", "ddl"];

const TAB_LABELS: Record<InspectorTab, MessageKey> = {
  columns: "erDiagram.inspector.tabs.columns",
  relations: "erDiagram.inspector.tabs.relations",
  indexes: "erDiagram.inspector.tabs.indexes",
  ddl: "erDiagram.inspector.tabs.ddl",
};

export interface ErInspectorOptions {
  copy?: (text: string) => Promise<boolean>;
  /** Clique numa tabela relacionada: o diagrama vai até ela. */
  onSelectTable?: (key: string) => void;
  /** Uso, peso e qualidade dos índices (inventário da); null se não deu para ler. */
  loadUsage?: () => Promise<TablesIndexesResult | null>;
  /** Abre a tela de índices filtrada nesta tabela. */
  openIndexes?: (schema: string, table: string) => void;
}

export interface ErInspector {
  root: HTMLElement;
  show(table: SchemaTable, relations: SchemaRelation[]): void;
  clear(): void;
  tab(): InspectorTab;
  selectTab(tab: InspectorTab): void;
  current(): SchemaTable | null;
}

const key = (schema: string, table: string): string => `${schema}.${table}`;

function flag(label: string, kind: string): HTMLElement {
  const node = el("span", "er-insp-flag", label);
  node.dataset.kind = kind;
  return node;
}

function cardinality(rel: SchemaRelation): MessageKey {
  if (rel.child_many) return rel.parent_optional ? "erDiagram.inspector.card.manyToOneOptional" : "erDiagram.inspector.card.manyToOne";
  return rel.parent_optional ? "erDiagram.inspector.card.oneToOneOptional" : "erDiagram.inspector.card.oneToOne";
}

/** Painel de inspeção de uma tabela do diagrama: Colunas, Relações, Índices e DDL. */
export function createErInspector(options: ErInspectorOptions = {}): ErInspector {
  const copy = options.copy ?? copyText;
  let table: SchemaTable | null = null;
  let relations: SchemaRelation[] = [];
  let tab: InspectorTab = "columns";
  // evita que uma leitura lenta de uso, de uma tabela já deixada para trás, pinte por cima
  let version = 0;

  const title = el("h3", "er-insp-title");
  const tabButtons = INSPECTOR_TABS.map((value) => {
    const button = bindText(el("button", "er-insp-tab"), TAB_LABELS[value]);
    button.type = "button";
    button.setAttribute("role", "tab");
    button.dataset.tab = value;
    button.addEventListener("click", () => selectTab(value));
    return button;
  });
  const tabs = el("div", "er-insp-tabs", ...tabButtons);
  bindAttr(tabs, "aria-label", "erDiagram.inspector.tabsLabel");
  const tabsKeys = setupTabs(tabs);
  const body = el("div", "er-insp-body");
  body.setAttribute("role", "tabpanel");
  const root = el("div", "er-inspector", title, tabs, body);
  root.hidden = true;

  function columnsTab(current: SchemaTable): HTMLElement {
    const rows = current.columns.map((column) => {
      const flags = el("span", "er-insp-flags");
      if (column.is_primary) flags.append(flag("PK", "pk"));
      if (column.is_foreign) flags.append(flag("FK", "fk"));
      const row = el(
        "li",
        "er-insp-col",
        el("span", "er-insp-col-main", techName(column.name), flags),
        el("span", "er-insp-col-type", column.type),
      );
      const extra = el("span", "er-insp-col-extra");
      bind(extra, (node) => {
        const parts = [t(column.nullable ? "erDiagram.inspector.nullable" : "erDiagram.inspector.required")];
        if (column.default !== null) parts.push(t("erDiagram.inspector.default", { value: column.default }));
        node.textContent = parts.join(" · ");
      });
      row.append(extra);
      return row;
    });
    return el("ul", "er-insp-list", ...rows);
  }

  function relationItem(rel: SchemaRelation, outgoing: boolean): HTMLElement {
    const other = outgoing ? key(rel.parent_schema, rel.parent_table) : key(rel.child_schema, rel.child_table);
    const link = el("button", "er-insp-link", techName(other));
    link.type = "button";
    link.dataset.key = other;
    link.addEventListener("click", () => options.onSelectTable?.(other));
    const columns = outgoing
      ? `${rel.child_columns.join(", ")} → ${rel.parent_columns.join(", ")}`
      : `${rel.parent_columns.join(", ")} ← ${rel.child_columns.join(", ")}`;
    const detail = bind(el("span", "er-insp-rel-detail"), (node) => {
      node.textContent = `${t(cardinality(rel))} · ON DELETE ${rel.on_delete}`;
    });
    return el("li", "er-insp-rel", link, el("code", "er-insp-rel-cols", columns), detail, el("span", "muted er-insp-rel-name", rel.name));
  }

  function relationsTab(current: SchemaTable): HTMLElement {
    const here = key(current.schema, current.name);
    const outgoing = relations.filter((r) => key(r.child_schema, r.child_table) === here);
    const incoming = relations.filter((r) => key(r.parent_schema, r.parent_table) === here);
    const section = (label: MessageKey, items: HTMLElement[], empty: MessageKey): HTMLElement =>
      el(
        "section",
        "er-insp-section",
        bindText(el("h4"), label),
        items.length ? el("ul", "er-insp-list", ...items) : bindText(el("p", "muted"), empty),
      );
    return el(
      "div",
      undefined,
      section("erDiagram.inspector.pointsTo", outgoing.map((r) => relationItem(r, true)), "erDiagram.inspector.noPointsTo"),
      section("erDiagram.inspector.pointedBy", incoming.map((r) => relationItem(r, false)), "erDiagram.inspector.noPointedBy"),
    );
  }

  function indexRow(index: IndexInfo | null, fallback: SchemaTable["indexes"][number] | null, findings: Finding[]): HTMLElement {
    const name = index?.name ?? fallback?.name ?? "";
    const columns = index?.columns ?? fallback?.columns ?? "";
    const flags = el("span", "er-insp-flags");
    if (index?.is_primary ?? fallback?.is_primary) flags.append(flag("PK", "pk"));
    else if (index?.is_unique ?? fallback?.is_unique) flags.append(flag("UNIQUE", "unique"));
    const row = el("li", "er-insp-index", el("span", "er-insp-col-main", techName(name), flags), el("code", "er-insp-rel-cols", columns));
    if (index) {
      row.append(
        bind(el("span", "er-insp-index-usage"), (node) => {
          node.textContent = `${t("erDiagram.inspector.weight")}: ${formatBytes(index.bytes)} · ${t("erDiagram.inspector.usage", { count: formatNumber(index.rows_read) })}`;
        }),
        quality(findings),
      );
    }
    return row;
  }

  function indexesTab(current: SchemaTable, usage: TablesIndexesResult | null | "loading"): HTMLElement {
    const host = el("div");
    const open = bindText(el("button", "btn btn-small er-insp-open"), "erDiagram.inspector.openIndexes");
    open.type = "button";
    open.dataset.action = "open-indexes";
    open.prepend(icon(ExternalLink));
    open.addEventListener("click", () => options.openIndexes?.(current.schema, current.name));
    const note = (text: MessageKey, warning = false): HTMLElement => bindText(el("p", warning ? "rules-warning" : "muted"), text);
    if (usage === "loading") {
      host.append(createInlineLoading("erDiagram.inspector.loadingUsage"));
    } else if (usage === null) {
      host.append(note("erDiagram.inspector.usageFailed", true));
    }
    const result = usage === "loading" ? null : usage;
    const own = result ? result.inventory.indexes.filter((i) => i.schema === current.schema && i.table === current.name) : [];
    const map = result ? findingsByObject(result.findings) : null;
    let rows: HTMLElement[];
    if (result) {
      rows = own.map((index) => indexRow(index, null, map?.indexes.get(indexKey(index.schema, index.table, index.name)) ?? []));
      const tableFindings = map?.tables.get(tableKey(current.schema, current.name)) ?? [];
      if (tableFindings.length) {
        host.append(el("section", "er-insp-section", bindText(el("h4"), "erDiagram.inspector.tableQuality"), quality(tableFindings)));
      }
      if (result.inventory.stats_since) {
        host.append(bind(el("p", "muted"), (node) => (node.textContent = t("tablesIndexes.statsSince", { date: result.inventory.stats_since ?? "" }))));
      }
    } else {
      rows = current.indexes.map((index) => indexRow(null, index, []));
    }
    host.append(rows.length ? el("ul", "er-insp-list", ...rows) : note("erDiagram.inspector.noIndexes"), open);
    return host;
  }

  function ddlTab(current: SchemaTable): HTMLElement {
    const button = el("button", "btn btn-small er-insp-copy", icon(Copy), bindText(el("span"), "erDiagram.inspector.copyDdl"));
    button.type = "button";
    button.dataset.action = "copy-ddl";
    button.addEventListener("click", () => {
      void copy(current.ddl).then((ok) => {
        if (ok) {
          showToast(t("erDiagram.inspector.copied"), { kind: "success" });
          button.replaceChildren(icon(Check), bindText(el("span"), "erDiagram.inspector.copiedShort"));
          setTimeout(() => button.replaceChildren(icon(Copy), bindText(el("span"), "erDiagram.inspector.copyDdl")), 1500);
        } else {
          showToast(t("erDiagram.inspector.copyFailed"), { kind: "error" });
        }
      });
    });
    return el("div", undefined, button, el("pre", "er-insp-ddl", current.ddl));
  }

  function render(): void {
    const current = table;
    root.hidden = current === null;
    if (!current) return;
    title.replaceChildren(techName(key(current.schema, current.name)));
    for (const button of tabButtons) button.setAttribute("aria-selected", String(button.dataset.tab === tab));
    tabsKeys.sync();
    const selectedTab = tabButtons.find((b) => b.dataset.tab === tab);
    if (selectedTab) tabsKeys.linkPanel(selectedTab, body);
    body.dataset.tab = tab;
    if (tab === "columns") body.replaceChildren(columnsTab(current));
    else if (tab === "relations") body.replaceChildren(relationsTab(current));
    else if (tab === "ddl") body.replaceChildren(ddlTab(current));
    else {
      body.replaceChildren(indexesTab(current, options.loadUsage ? "loading" : null));
      if (!options.loadUsage) return;
      const mine = ++version;
      void options.loadUsage().then((usage) => {
        if (mine !== version || table !== current || tab !== "indexes") return;
        body.replaceChildren(indexesTab(current, usage));
      });
    }
  }

  function selectTab(next: InspectorTab): void {
    tab = next;
    version++;
    render();
  }

  return {
    root,
    show(next, nextRelations) {
      table = next;
      relations = nextRelations;
      version++;
      render();
    },
    clear() {
      table = null;
      version++;
      render();
    },
    tab: () => tab,
    selectTab,
    current: () => table,
  };
}
