import type { BridgeClient } from "../bridge/client";
import type { ConnectionRecord, GrantObject, GrantsResult } from "../bridge/commands";
import { t } from "../i18n";
import { el } from "./dom";
import { createTableTree, treeKey, type TableTreeNames } from "./table-tree";

/**
 * Escolha de várias tabelas no Conceder e no Revogar: a árvore do Diagrama ER e da Escuta
 * (schemas > tabelas, com busca e caixa por schema). Ao conceder, mostra todas as tabelas do banco;
 * ao revogar, só as que têm permissão guardada na própria tabela para o usuário.
 */

/** [schema ou banco, tabela], como a intervenção em lote recebe. */
export type TablePair = [string, string];

/** Igual a `MAX_REPEAT_TABLES` (interventions/catalog.py). */
export const MAX_GRANT_TABLES = 2000;
/** Máximo do `access.grants` por leitura. */
const PAGE = 2000;

export interface TablePickerDeps {
  client: BridgeClient;
  connection: ConnectionRecord;
  action: "grant" | "revoke";
  /** Lê uma página das permissões do usuário (só ao revogar, quando a tela não tem todas). */
  grants: GrantsResult | null;
  subject: { name: string; host?: string };
  askPassword: (record: ConnectionRecord) => Promise<string | null>;
  /** Tabela já escolhida na matriz: começa marcada. */
  picked?: TablePair;
  onChange?: () => void;
  /** Os nomes chegaram: a tela usa os schemas como sugestão nos outros níveis. */
  onNames?: (names: TableTreeNames) => void;
}

export interface TablePicker {
  root: HTMLElement;
  /** Só devolve tabelas que a árvore conhece, na ordem em que aparecem. */
  selected(): TablePair[];
  /** Os nomes não puderam ser lidos: resta digitar o nome. */
  failed(): boolean;
  /** Recusa o envio do diálogo com esta mensagem, na busca da árvore ("" libera). */
  setProblem(message: string): void;
  load(): Promise<void>;
}

/** Tabelas com permissão guardada nelas para o usuário (as únicas que um REVOKE de tabela muda). */
export function heldTables(objects: GrantObject[]): TableTreeNames {
  const schemas = new Map<string, string[]>();
  for (const o of objects) {
    if (o.kind !== "table") continue;
    const own = o.privileges.some((p) => p.sources.some((s) => s.origin === "direct" && s.level !== "global" && s.level !== "database"));
    if (!own) continue;
    const schema = o.schema || o.database;
    const tables = schemas.get(schema) ?? [];
    tables.push(o.name);
    schemas.set(schema, tables);
  }
  return {
    database: "",
    schemas: [...schemas].sort(([a], [b]) => a.localeCompare(b)).map(([name, tables]) => ({ name, tables: tables.sort((a, b) => a.localeCompare(b)) })),
  };
}

export function createTablePicker(deps: TablePickerDeps): TablePicker {
  const { client, connection, action } = deps;
  let pairs = new Map<string, TablePair>();
  let names: TableTreeNames | null = null;
  let broken = false;
  const whole = el("p", "muted am-whole-hint");
  const error = el("p", "rules-warning am-tree-error");
  error.setAttribute("role", "alert");
  whole.hidden = error.hidden = true;

  const tree = createTableTree({ onChange: () => changed() });
  const search = tree.root.querySelector<HTMLInputElement>(".table-tree-search");
  // Enter na busca não pode enviar o diálogo
  search?.addEventListener("keydown", (event) => {
    if (event.key === "Enter") event.preventDefault();
  });
  const box = el("div", "am-tree", tree.root);
  const root = el("div", "am-table-picker", el("span", "field-label", t("accessMatrix.dialog.tables")), box, whole, error);

  function selected(): TablePair[] {
    return tree.selected().flatMap((key) => {
      const pair = pairs.get(key);
      return pair ? [pair] : [];
    });
  }

  function changed(): void {
    const marked = new Set(tree.selected());
    // marcar o schema inteiro não cobre as tabelas criadas depois: diz qual nível cobre
    const full = (names?.schemas ?? []).filter((s) => s.tables.length > 0 && s.tables.every((name) => marked.has(treeKey(s.name, name))));
    whole.hidden = action !== "grant" || full.length === 0;
    if (!whole.hidden)
      whole.textContent = t(connection.engine === "mysql" ? "accessMatrix.dialog.wholeMysql" : "accessMatrix.dialog.wholePostgres", { schemas: full.map((s) => s.name).join(", ") });
    deps.onChange?.();
  }

  async function allGrants(): Promise<GrantObject[]> {
    if (deps.grants && deps.grants.omitted === 0) return deps.grants.objects;
    const objects: GrantObject[] = [];
    for (let left = 1; left > 0; ) {
      const res = await client.call("access.grants", {
        id: connection.id,
        name: deps.subject.name,
        ...(connection.engine === "mysql" ? { host: deps.subject.host ?? "" } : {}),
        limit: PAGE,
        offset: objects.length,
      });
      if (!res.ok) throw new Error(res.error.message);
      objects.push(...res.result.objects);
      left = res.result.objects.length ? res.result.omitted : 0;
    }
    return objects;
  }

  async function allNames(): Promise<TableTreeNames> {
    let res = await client.call("schema.names", { id: connection.id });
    if (!res.ok && res.error.code === "password_required") {
      const password = await deps.askPassword(connection);
      if (password !== null) res = await client.call("schema.names", { id: connection.id, password });
    }
    if (!res.ok) throw new Error(res.error.message);
    return res.result.names;
  }

  async function load(): Promise<void> {
    try {
      names = action === "grant" ? await allNames() : heldTables(await allGrants());
    } catch (cause) {
      broken = true;
      box.hidden = true;
      error.hidden = false;
      error.textContent = t("accessMatrix.dialog.tablesFailed", { message: cause instanceof Error ? cause.message : String(cause) });
      changed();
      return;
    }
    pairs = new Map(names.schemas.flatMap((s) => s.tables.map((name): [string, TablePair] => [treeKey(s.name, name), [s.name, name]])));
    tree.setNames(names);
    const start = deps.picked ? treeKey(...deps.picked) : "";
    if (pairs.has(start)) tree.setSelected([start]);
    deps.onNames?.(names);
    changed();
  }

  return {
    root,
    selected,
    failed: () => broken,
    setProblem: (message) => search?.setCustomValidity(message),
    load,
  };
}
