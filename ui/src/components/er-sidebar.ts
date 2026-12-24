import { Search } from "lucide";
import type { SchemaRelation, SchemaTable } from "../bridge/commands";
import { bind, bindAttr, bindText, t, type MessageKey } from "../i18n";
import { el } from "./dom";
import { highlightParts, matchTables, TABLE_FILTERS, tableKeyOf, type TableFilter } from "./er-filter";
import { icon } from "./icons";

export interface ErSidebarOptions {
  /** Clique numa tabela da lista. */
  onSelect?: (key: string) => void;
  /** Busca ou filtro mudaram: as tabelas que passam (com as colunas que casaram) ou null sem nada ativo. */
  onFilter?: (matches: Map<string, string[]> | null) => void;
}

export interface ErSidebar {
  root: HTMLElement;
  setSchema(tables: SchemaTable[], relations: SchemaRelation[]): void;
  /** Marca a tabela escolhida (ou nenhuma) sem disparar `onSelect`. */
  setSelected(key: string | null): void;
  setSearch(text: string): void;
  setFilter(filter: TableFilter): void;
}

const FILTER_LABELS: Record<TableFilter, MessageKey> = {
  all: "erDiagram.side.filters.all",
  with_fk: "erDiagram.side.filters.withFk",
  referenced: "erDiagram.side.filters.referenced",
  no_relations: "erDiagram.side.filters.noRelations",
};

function highlighted(text: string, search: string): (Node | string)[] {
  return highlightParts(text, search).map((part) => (part.hit ? el("mark", undefined, part.text) : part.text));
}

/** Barra lateral do diagrama: lista de tabelas com busca que destaca o termo e filtros em pílulas. */
export function createErSidebar(options: ErSidebarOptions = {}): ErSidebar {
  let tables: SchemaTable[] = [];
  let relations: SchemaRelation[] = [];
  let search = "";
  let filter: TableFilter = "all";
  let selected: string | null = null;

  const input = el("input", "field-input er-side-search");
  input.type = "search";
  input.name = "er-search";
  input.autocomplete = "off";
  bindAttr(input, "placeholder", "erDiagram.side.search");
  bindAttr(input, "aria-label", "erDiagram.side.searchLabel");
  const searchBox = el("div", "er-side-searchbox", icon(Search), input);

  const pills = TABLE_FILTERS.map((value) => {
    const pill = bindText(el("button", "er-pill"), FILTER_LABELS[value]);
    pill.type = "button";
    pill.dataset.filter = value;
    pill.addEventListener("click", () => setFilter(value));
    return pill;
  });
  const pillRow = el("div", "er-pills", ...pills);
  const count = el("p", "muted er-side-count");
  const list = el("ul", "er-side-list");
  const root = el("aside", "er-side", searchBox, pillRow, count, list);
  bindAttr(root, "aria-label", "erDiagram.side.title");

  function matches(): Map<string, string[]> {
    return matchTables(tables, relations, search, filter);
  }

  function render(): void {
    const found = matches();
    const active = search.trim() !== "" || filter !== "all";
    for (const pill of pills) pill.setAttribute("aria-pressed", String(pill.dataset.filter === filter));
    bind(count, (node) => {
      node.textContent = t("erDiagram.side.count", { shown: String(found.size), total: String(tables.length) });
    });
    const items = tables
      .filter((table) => found.has(tableKeyOf(table.schema, table.name)))
      .map((table) => {
        const key = tableKeyOf(table.schema, table.name);
        const columns = found.get(key) ?? [];
        const button = el("button", "er-side-item");
        button.type = "button";
        button.dataset.key = key;
        if (key === selected) button.setAttribute("aria-current", "true");
        const name = el("span", "er-side-name", ...highlighted(table.name, search));
        name.title = table.name; // nome inteiro ao passar o mouse
        const meta = el("span", "er-side-meta", `${table.columns.length}`);
        button.append(name, meta);
        if (columns.length) {
          const hit = el("span", "er-side-columns");
          bind(hit, (node) => {
            node.replaceChildren(t("erDiagram.side.inColumns"), " ", ...columns.flatMap((c, i) => [...(i ? [", "] : []), el("code", undefined, ...highlighted(c, search))]));
          });
          button.append(hit);
        }
        button.addEventListener("click", () => options.onSelect?.(key));
        return el("li", undefined, button);
      });
    if (items.length) list.replaceChildren(...items);
    else list.replaceChildren(el("li", "muted er-side-none", bindText(el("span"), "erDiagram.side.none")));
    options.onFilter?.(active ? found : null);
  }

  function setFilter(next: TableFilter): void {
    filter = next;
    render();
  }

  input.addEventListener("input", () => {
    search = input.value;
    render();
  });

  return {
    root,
    setSchema(nextTables, nextRelations) {
      tables = nextTables;
      relations = nextRelations;
      selected = null;
      render();
    },
    setSelected(key) {
      selected = key;
      for (const button of list.querySelectorAll<HTMLElement>(".er-side-item")) {
        if (button.dataset.key === key) {
          button.setAttribute("aria-current", "true");
          button.scrollIntoView?.({ block: "nearest" });
        } else button.removeAttribute("aria-current");
      }
    },
    setSearch(text) {
      input.value = text;
      search = text;
      render();
    },
    setFilter,
  };
}
