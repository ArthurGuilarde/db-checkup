import { ChevronDown, ChevronRight, Search } from "lucide";
import { bind, bindAttr, bindText, t } from "../i18n";
import { el } from "./dom";
import { createInlineLoading } from "./loading";
import { icon } from "./icons";

/** Nomes lidos do banco (consulta leve): bancos > schemas > tabelas. */
export interface TableTreeNames {
  /** PostgreSQL: o banco da conexão. Vazio no MySQL, onde os schemas já são os bancos. */
  database: string;
  schemas: { name: string; tables: string[] }[];
  truncated?: boolean;
}

export interface TableTreeOptions {
  /** A marcação mudou (chaves `schema.tabela`, na ordem em que aparecem na árvore). */
  onChange?: (selected: string[]) => void;
}

export interface TableTree {
  root: HTMLElement;
  setNames(names: TableTreeNames | null): void;
  /** Define a marcação sem disparar `onChange`. Nomes que não existem no banco continuam guardados. */
  setSelected(keys: string[]): void;
  selected(): string[];
  setSearch(text: string): void;
}

export const treeKey = (schema: string, table: string): string => `${schema}.${table}`;

/** Árvore leve para marcar tabelas, sem depender do diagrama: serve a qualquer tela que precise escolher tabelas. */
/** Nome de tabela, banco ou schema na árvore; o nome inteiro aparece ao passar o mouse. */
function named(text: string): HTMLElement {
  const node = el("span", "table-tree-name", text);
  node.title = text;
  return node;
}

export function createTableTree(options: TableTreeOptions = {}): TableTree {
  let names: TableTreeNames | null = null;
  let marked = new Set<string>();
  let search = "";
  // abertura sob demanda: só os grupos abertos desenham as tabelas
  const open = new Set<string>();

  const input = el("input", "field-input table-tree-search");
  input.type = "search";
  input.name = "table-tree-search";
  input.autocomplete = "off";
  bindAttr(input, "placeholder", "tableTree.search");
  bindAttr(input, "aria-label", "tableTree.searchLabel");
  const searchBox = el("div", "er-side-searchbox", icon(Search), input);
  const count = el("p", "muted table-tree-count");
  const clear = bindText(el("button", "btn btn-small table-tree-clear"), "tableTree.clear");
  clear.type = "button";
  // Caixa geral, marca ou desmarca tudo o que a busca mostra
  const all = el("input", "table-tree-check table-tree-all-check");
  all.type = "checkbox";
  all.name = "table-tree-all";
  const allLabel = el("label", "table-tree-all", all, bindText(el("span"), "tableTree.all"));
  const list = el("ul", "table-tree-list");
  const root = el("section", "table-tree", searchBox, el("div", "table-tree-head", allLabel, clear), count, list);
  bindAttr(root, "aria-label", "tableTree.title");

  /**
   * Tabelas do schema que a busca mostra. A busca casa com o nome da tabela; se casar com o nome do
   * schema, o schema aparece com todas as tabelas; `schema.tabela` filtra as tabelas daquele schema.
   */
  function shownTables(schema: { name: string; tables: string[] }): string[] {
    const query = search.trim().toLowerCase();
    if (query === "") return schema.tables;
    const name = schema.name.toLowerCase();
    if (name.includes(query)) return schema.tables;
    const dot = query.indexOf(".");
    if (dot > 0) {
      const schemaPart = query.slice(0, dot);
      const tablePart = query.slice(dot + 1);
      if (name.includes(schemaPart)) return schema.tables.filter((table) => table.toLowerCase().includes(tablePart));
    }
    return schema.tables.filter((table) => table.toLowerCase().includes(query));
  }

  function emit(): void {
    options.onChange?.(selected());
  }

  function selected(): string[] {
    if (!names) return [...marked];
    const known: string[] = [];
    const seen = new Set<string>();
    for (const schema of names.schemas) {
      for (const table of schema.tables) {
        const key = treeKey(schema.name, table);
        seen.add(key);
        if (marked.has(key)) known.push(key);
      }
    }
    return [...known, ...[...marked].filter((key) => !seen.has(key))];
  }

  function toggle(keys: string[], on: boolean): void {
    for (const key of keys) {
      if (on) marked.add(key);
      else marked.delete(key);
    }
    render();
    emit();
  }

  function checkbox(keys: string[], labelKey: "tableTree.markGroup" | "tableTree.markTable", name: string): HTMLInputElement {
    const box = el("input", "table-tree-check");
    box.type = "checkbox";
    const on = keys.filter((key) => marked.has(key)).length;
    box.checked = keys.length > 0 && on === keys.length;
    box.indeterminate = on > 0 && on < keys.length;
    box.disabled = keys.length === 0;
    bind(box, (node) => node.setAttribute("aria-label", t(labelKey, { name })));
    box.addEventListener("change", () => toggle(keys, box.checked));
    return box;
  }

  function group(id: string, name: string, keys: string[], children: () => HTMLElement[], meta: string): HTMLElement {
    const searching = search.trim() !== "";
    const isOpen = searching || open.has(id);
    const chevron = el("button", "table-tree-chevron", icon(isOpen ? ChevronDown : ChevronRight));
    chevron.type = "button";
    chevron.dataset.node = id;
    chevron.setAttribute("aria-expanded", String(isOpen));
    bind(chevron, (node) => node.setAttribute("aria-label", t(isOpen ? "tableTree.collapse" : "tableTree.expand", { name })));
    chevron.disabled = searching;
    chevron.addEventListener("click", () => {
      if (open.has(id)) open.delete(id);
      else open.add(id);
      render();
    });
    const row = el("div", "table-tree-row", chevron, checkbox(keys, "tableTree.markGroup", name), named(name), el("span", "muted table-tree-meta", meta));
    const item = el("li", "table-tree-group", row);
    if (isOpen) item.append(el("ul", "table-tree-list", ...children()));
    return item;
  }

  function schemaNode(schema: { name: string; tables: string[] }): HTMLElement | null {
    const shown = shownTables(schema);
    if (!shown.length) return null;
    const keys = shown.map((table) => treeKey(schema.name, table));
    const done = keys.filter((key) => marked.has(key)).length;
    return group(
      `s:${schema.name}`,
      schema.name,
      keys,
      () =>
        shown.map((table) => {
          const key = treeKey(schema.name, table);
          const box = checkbox([key], "tableTree.markTable", table);
          box.dataset.key = key;
          return el("li", "table-tree-leaf", el("label", "table-tree-row", box, named(table)));
        }),
      `${done}/${keys.length}`,
    );
  }

  function render(): void {
    const data = names;
    const total = data ? data.schemas.reduce((sum, s) => sum + s.tables.length, 0) : 0;
    bind(count, (node) => {
      node.textContent = t("tableTree.selected", { selected: String(selected().length), total: String(total) });
    });
    clear.disabled = marked.size === 0;
    const visible = data ? data.schemas.flatMap((s) => shownTables(s).map((table) => treeKey(s.name, table))) : [];
    const on = visible.filter((key) => marked.has(key)).length;
    all.checked = visible.length > 0 && on === visible.length;
    all.indeterminate = on > 0 && on < visible.length;
    all.disabled = visible.length === 0;
    if (!data) {
      list.replaceChildren(el("li", undefined, createInlineLoading("tableTree.loading")));
      return;
    }
    const schemas = data.schemas.map(schemaNode).filter((node): node is HTMLElement => node !== null);
    const items: HTMLElement[] = [];
    if (data.database && schemas.length) {
      const keys = data.schemas.flatMap((s) => shownTables(s).map((table) => treeKey(s.name, table)));
      const dbOpen = !open.has("!db"); // o banco começa aberto; `open` guarda quando foi fechado
      const chevron = el("button", "table-tree-chevron", icon(dbOpen || search.trim() ? ChevronDown : ChevronRight));
      chevron.type = "button";
      chevron.dataset.node = "db";
      chevron.setAttribute("aria-expanded", String(dbOpen));
      chevron.addEventListener("click", () => {
        if (open.has("!db")) open.delete("!db");
        else open.add("!db");
        render();
      });
      const row = el("div", "table-tree-row", chevron, checkbox(keys, "tableTree.markGroup", data.database), named(data.database));
      const item = el("li", "table-tree-group", row);
      if (dbOpen || search.trim()) item.append(el("ul", "table-tree-list", ...schemas));
      items.push(item);
    } else {
      items.push(...schemas);
    }
    if (!items.length) {
      list.replaceChildren(el("li", "muted", bindText(el("span"), total ? "tableTree.none" : "tableTree.empty")));
    } else {
      list.replaceChildren(...items);
    }
    if (data.truncated) {
      const note = el("li", "muted");
      bind(note, (node) => {
        node.textContent = t("tableTree.truncated", { count: String(total) });
      });
      list.append(note);
    }
  }

  input.addEventListener("input", () => {
    search = input.value;
    render();
  });
  all.addEventListener("change", () => {
    if (!names) return;
    toggle(
      names.schemas.flatMap((s) => shownTables(s).map((table) => treeKey(s.name, table))),
      all.checked,
    );
  });
  clear.addEventListener("click", () => {
    marked = new Set();
    render();
    emit();
  });
  render();

  return {
    root,
    setNames(next) {
      names = next;
      render();
    },
    setSelected(keys) {
      marked = new Set(keys);
      render();
    },
    selected,
    setSearch(text) {
      input.value = text;
      search = text;
      render();
    },
  };
}
