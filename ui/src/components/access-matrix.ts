import { Copy, FileDown, RefreshCw, ShieldCheck } from "lucide";
import type { BridgeClient } from "../bridge/client";
import type {
  AccessRole,
  AccessRolesResult,
  ConnectionRecord,
  Engine,
  GrantObject,
  GrantPrivilege,
  GrantSource,
  GrantsResult,
  InterventionParams,
  ReconcilePlan,
  ReconcileAction,
  ReconcileModel,
  ReconcileItem,
} from "../bridge/commands";
import { bind, bindText, t, type MessageKey } from "../i18n";
import { cloneFlow } from "./access-clone";
import { openDialog } from "./dialog";
import { el } from "./dom";
import { diagnosticsModule, saveTable } from "./table-export";
import { icon } from "./icons";
import type { InspectionItem } from "./inspection";
import { runIntervention, type InterventionOutcome } from "./intervention";
import { createLoadingArea, runLoading } from "./loading";
import { showToast } from "./toast";
import { blockReason, gateControl } from "./privileges";

/**
 * Visão de permissões: a matriz objeto x permissão de um usuário ou grupo, com a
 * origem de cada célula (direta ou herdada do grupo X), filtros, conceder e revogar pelas
 * Intervenções de permissão, o botão Reconciliar e, para um grupo, a visão de membros.
 * Só lê pela ponte; toda mudança passa pelo fluxo de intervenção (prévia, confirmação, registro).
 */

export type PermissionModelId = "read" | "read_write" | "all";
export type PermissionTarget = "database" | "schema" | "table" | "sequence";
export type GrantLevel = "database" | "schema" | "table" | "all_tables";
export type AccessMatrixView = "permissions" | "members";

/**
 * Espelho de `PERMISSION_MODELS` (interventions/access_grants.py): o que cada modelo inclui em cada
 * tipo de objeto. A tela expande o modelo e manda a lista pronta no parâmetro `privs`.
 */
export const PERMISSION_MODELS: Record<PermissionModelId, Record<Engine, Partial<Record<PermissionTarget, string[]>>>> = {
  read: {
    postgresql: { database: ["CONNECT"], schema: ["USAGE"], table: ["SELECT"], sequence: ["SELECT"] },
    mysql: { database: ["SELECT", "SHOW VIEW"], table: ["SELECT", "SHOW VIEW"] },
  },
  read_write: {
    postgresql: {
      database: ["CONNECT", "TEMPORARY"],
      schema: ["USAGE"],
      table: ["SELECT", "INSERT", "UPDATE", "DELETE"],
      sequence: ["USAGE", "SELECT", "UPDATE"],
    },
    mysql: {
      database: ["SELECT", "INSERT", "UPDATE", "DELETE", "SHOW VIEW"],
      table: ["SELECT", "INSERT", "UPDATE", "DELETE", "SHOW VIEW"],
    },
  },
  all: {
    postgresql: { database: ["ALL"], schema: ["ALL"], table: ["ALL"], sequence: ["ALL"] },
    mysql: { database: ["ALL PRIVILEGES"], table: ["ALL PRIVILEGES"] },
  },
};
export const MODEL_IDS: PermissionModelId[] = ["read", "read_write", "all"];

/** Permissões que o modelo inclui naquele tipo de objeto (lista vazia se o motor não tem o tipo). */
export function modelPrivileges(engine: Engine, model: PermissionModelId, target: PermissionTarget): string[] {
  return [...(PERMISSION_MODELS[model][engine][target] ?? [])];
}

export function levelsFor(engine: Engine): GrantLevel[] {
  return engine === "postgresql" ? ["database", "schema", "table", "all_tables"] : ["database", "table"];
}

/** Parâmetros do alvo de uma intervenção de conceder ou revogar, do lado do usuário ou grupo. */
export function granteeParams(engine: Engine, subject: AccessMatrixSubject): InterventionParams {
  return engine === "mysql" ? { user: subject.name, host: subject.host ?? "" } : { grantee: subject.name };
}

export interface GrantStep {
  intervention: string;
  params: InterventionParams;
}

export interface GrantRequest {
  engine: Engine;
  action: "grant" | "revoke";
  level: GrantLevel;
  model: PermissionModelId;
  subject: AccessMatrixSubject;
  database?: string;
  schema?: string;
  table?: string;
  /** PostgreSQL: também mexer em ALTER DEFAULT PRIVILEGES (níveis schema e todas as tabelas). */
  defaults?: boolean;
  /** Donos dos objetos novos: uma execução de `*_default` por dono. */
  owners?: string[];
}

/** As execuções, em ordem, que o diálogo de conceder/revogar roda (a principal e uma por dono). */
export function grantSteps(req: GrantRequest): GrantStep[] {
  const prefix = `${req.engine}.access.${req.action}`;
  const who = granteeParams(req.engine, req.subject);
  const privs = (target: PermissionTarget): string => modelPrivileges(req.engine, req.model, target).join(",");
  if (req.engine === "mysql") {
    const base: InterventionParams = { database: req.database ?? "", privs: privs(req.level === "table" ? "table" : "database"), ...who };
    if (req.level === "table") base.table = req.table ?? "";
    return [{ intervention: `${prefix}_${req.level === "table" ? "table" : "database"}`, params: base }];
  }
  const steps: GrantStep[] = [];
  if (req.level === "database") steps.push({ intervention: `${prefix}_database`, params: { database: req.database ?? "", privs: privs("database"), ...who } });
  else if (req.level === "schema") steps.push({ intervention: `${prefix}_schema`, params: { schema: req.schema ?? "", privs: privs("schema"), ...who } });
  else if (req.level === "table") steps.push({ intervention: `${prefix}_table`, params: { schema: req.schema ?? "", table: req.table ?? "", privs: privs("table"), ...who } });
  else
    steps.push({
      intervention: `${prefix}_all_tables`,
      params: { schema: req.schema ?? "", privs: privs("table"), seq_privs: privs("sequence"), ...who },
    });
  if (req.defaults && (req.level === "schema" || req.level === "all_tables"))
    for (const owner of req.owners ?? [])
      steps.push({
        intervention: `${prefix}_default`,
        params: { owner, schema: req.schema ?? "", privs: privs("table"), seq_privs: privs("sequence"), ...who },
      });
  return steps;
}

export interface AccessMatrixSubject {
  name: string;
  /** MySQL: host da conta; PostgreSQL: vazio. */
  host?: string;
  kind: "user" | "group";
}

export interface AccessMatrixDeps {
  connection: ConnectionRecord;
  subject: AccessMatrixSubject;
  engine: Engine;
  /** Mostra o item na Inspeção; null limpa. */
  inspect?: (build: (() => InspectionItem) | null) => void;
  /** Depois de uma mudança aplicada: a tela de Acessos relê usuários e grupos. */
  onChange?: () => void;
  askPassword?: (record: ConnectionRecord) => Promise<string | null>;
  host?: HTMLElement;
}

export interface AccessMatrix {
  root: HTMLElement;
  refresh(): Promise<GrantsResult | null>;
}

// ---- cálculo (puro, testado) -------------------------------------------------------------------

const PERMISSION_ORDER = [
  "CONNECT", "USAGE", "SELECT", "INSERT", "UPDATE", "DELETE", "TRUNCATE", "REFERENCES", "TRIGGER",
  "CREATE", "TEMPORARY", "EXECUTE", "DROP", "ALTER", "INDEX", "CREATE VIEW", "SHOW VIEW",
  "ALL", "ALL PRIVILEGES",
];

/** Colunas da matriz: as permissões que aparecem nos objetos, numa ordem estável. */
export function permissionColumns(objects: GrantObject[]): string[] {
  const seen = new Set<string>();
  for (const object of objects) for (const p of object.privileges) seen.add(p.privilege);
  const rank = (name: string): number => {
    const i = PERMISSION_ORDER.indexOf(name);
    return i < 0 ? PERMISSION_ORDER.length : i;
  };
  return [...seen].sort((a, b) => rank(a) - rank(b) || a.localeCompare(b));
}

export type CellOrigin = "direct" | "inherited" | "inactive" | "public" | "superuser" | "other";

export interface Cell {
  origin: CellOrigin;
  /** Cadeia de grupos (da mais próxima à que guarda a permissão), vazia se direta. */
  via: string[];
}

/** Origem mostrada na célula: a direta vale mais que a herdada; herança desligada fica à parte. */
export function cellOf(privilege: GrantPrivilege | undefined): Cell | null {
  if (!privilege || privilege.sources.length === 0) return null;
  const pick = (origin: GrantSource["origin"]): GrantSource | undefined =>
    privilege.sources.find((s) => s.origin === origin && s.active);
  const direct = pick("direct");
  if (direct) return { origin: "direct", via: [] };
  const inherited = pick("inherited");
  if (inherited) return { origin: "inherited", via: inherited.via };
  for (const origin of ["superuser", "public", "other"] as const) if (pick(origin)) return { origin, via: [] };
  const off = privilege.sources.find((s) => s.origin === "inherited");
  return off ? { origin: "inactive", via: off.via } : { origin: "other", via: [] };
}

export interface MatrixFilters {
  database: string;
  schema: string;
  table: string;
}

export function matchesFilters(object: GrantObject, filters: MatrixFilters): boolean {
  if (filters.database && object.database !== filters.database) return false;
  if (filters.schema && object.schema !== filters.schema) return false;
  const needle = filters.table.trim().toLowerCase();
  return needle === "" || object.name.toLowerCase().includes(needle);
}

export const objectKey = (o: GrantObject): string => [o.kind, o.database, o.schema, o.name].join("\u0000");

export function objectLabel(o: GrantObject): string {
  const parts = o.kind === "database" ? [o.name || o.database] : [o.schema || o.database, o.name];
  return parts.filter((part, i) => part !== "" && part !== parts[i - 1]).join(".");
}

/** "herdada de A > B": a cadeia, ou o nome da origem se não houver. */
function originText(cell: Cell): string {
  if (cell.origin === "inherited") return t("accessMatrix.origin.inheritedFrom", { chain: cell.via.join(" > ") });
  if (cell.origin === "inactive") return t("accessMatrix.origin.inactiveFrom", { chain: cell.via.join(" > ") });
  return t(`accessMatrix.origin.${cell.origin}` as MessageKey);
}

/** Linhas do CSV/xlsx: o que a matriz mostra, com a origem por extenso. */
export function exportTable(objects: GrantObject[], columns: string[]): { headers: string[]; rows: string[][] } {
  const headers = [
    t("accessMatrix.col.kind"),
    t("accessMatrix.col.database"),
    t("accessMatrix.col.schema"),
    t("accessMatrix.col.object"),
    t("accessMatrix.col.owner"),
    ...columns,
  ];
  const rows = objects.map((o) => [
    o.kind,
    o.database,
    o.schema,
    o.name,
    o.owner,
    ...columns.map((c) => {
      const cell = cellOf(o.privileges.find((p) => p.privilege === c));
      return cell ? originText(cell) : "";
    }),
  ]);
  return { headers, rows };
}

/** Quais `actions` do plano cobrem o item (`schema.tabela` ou schema; default casa pelo dono). */
export function actionCovers(action: ReconcileAction, item: ReconcileItem): boolean {
  const isDefault = action.intervention.endsWith("_default");
  if ((item.kind === "missing_default") !== isDefault) return false;
  const schema = item.object.split(".")[0] ?? "";
  if (action.params.schema !== undefined && action.params.schema !== schema) return false;
  if (isDefault && item.owner !== undefined && action.params.owner !== item.owner) return false;
  if (action.params.table !== undefined) return item.object === `${schema}.${String(action.params.table)}`;
  return true;
}

/** As ações que ficam depois de desmarcar itens: some a que só cobria itens desmarcados. */
export function selectedActions(plan: ReconcilePlan, unchecked: Set<number>): ReconcileAction[] {
  return plan.actions.filter((action) => {
    const covered = plan.items.map((item, i) => [item, i] as const).filter(([item]) => actionCovers(action, item));
    return covered.length === 0 || covered.some(([, i]) => !unchecked.has(i));
  });
}

// ---- componente --------------------------------------------------------------------------------

export function createAccessMatrix(client: BridgeClient, deps: AccessMatrixDeps): AccessMatrix {
  const { connection, subject, engine } = deps;
  const askPassword = deps.askPassword ?? (async () => null);
  let result: GrantsResult | null = null;
  let roles: AccessRolesResult | null = null;
  let view: AccessMatrixView = "permissions";
  const filters: MatrixFilters = { database: "", schema: "", table: "" };
  let selected: string | null = null;

  const button = (key: MessageKey, action: string, className = "btn btn-small", glyph?: Parameters<typeof icon>[0]): HTMLButtonElement => {
    const b = el("button", className, ...(glyph ? [icon(glyph)] : []), bindText(el("span"), key));
    b.type = "button";
    b.dataset.action = action;
    return b;
  };

  const refreshButton = button("accessMatrix.refresh", "am-refresh", "btn btn-small", RefreshCw);
  const grantButton = button("accessMatrix.grant", "am-grant", "btn btn-small btn-primary");
  const revokeButton = button("accessMatrix.revoke", "am-revoke");
  const reconcileButton = button("accessMatrix.reconcile.button", "am-reconcile", "btn btn-small", ShieldCheck);
  reconcileButton.hidden = engine !== "postgresql";
  const cloneButton = button("accessMatrix.clone.button", "am-clone", "btn btn-small", Copy);
  // Conceder, revogar, reconciliar e clonar são ações de Acessos: opacas sem a categoria que as libera
  for (const target of [grantButton, revokeButton, reconcileButton, cloneButton]) gateControl(target, () => connection.id, (id) => blockReason(id, "access.write"));
  const csvButton = button("accessMatrix.exportCsv", "am-export-csv", "btn btn-small", FileDown);
  const xlsxButton = button("accessMatrix.exportXlsx", "am-export-xlsx", "btn btn-small", FileDown);
  const permissionsTab = button("accessMatrix.tab.permissions", "am-tab-permissions", "btn btn-small am-tab");
  const membersTab = button("accessMatrix.tab.members", "am-tab-members", "btn btn-small am-tab");
  membersTab.hidden = subject.kind !== "group";

  const select = (name: string, label: MessageKey): HTMLSelectElement => {
    const s = el("select", "field-input am-filter");
    s.name = name;
    bind(s, (n) => n.setAttribute("aria-label", t(label)));
    return s;
  };
  const databaseSelect = select("am-database", "accessMatrix.filter.database");
  const schemaSelect = select("am-schema", "accessMatrix.filter.schema");
  const tableInput = el("input", "field-input am-filter-table");
  tableInput.type = "search";
  tableInput.name = "am-table";
  bind(tableInput, (n) => {
    n.placeholder = t("accessMatrix.filter.table");
    n.setAttribute("aria-label", t("accessMatrix.filter.table"));
  });

  const warnings = el("div", "am-warnings");
  const body = el("div", "am-body");
  const loading = createLoadingArea({ timeoutMs: 120_000, onRetry: () => void refresh() });
  loading.content.append(warnings, body);
  // Três faixas em vez de uma nuvem de botões: a escolha da vista com Atualizar, as ações que
  // mudam permissões e, depois da tabela, a exportação (ação de apoio, sem caixa)
  refreshButton.classList.add("btn-quiet");
  csvButton.classList.add("btn-quiet");
  xlsxButton.classList.add("btn-quiet");
  const toolbar = el("div", "am-toolbar", el("div", "am-tabs", permissionsTab, membersTab), el("span", "spacer"), refreshButton);
  const actionBar = el("div", "am-actions", grantButton, revokeButton, reconcileButton, cloneButton);
  // Duas áreas com título: o que muda (conceder, revogar, reconciliar) e o que já existe
  const title = (key: MessageKey): HTMLElement => bindText(el("h4", "am-section-title"), key);
  const changeSection = el(
    "section",
    "am-section am-section-change",
    title("accessMatrix.section.change"),
    bindText(el("p", "muted am-section-hint"), "accessMatrix.section.changeHint"),
    actionBar,
  );
  const filterBar = el("div", "am-filters", databaseSelect, schemaSelect, tableInput);
  const exportBar = el("div", "am-export", csvButton, xlsxButton);
  const currentSection = el("section", "am-section am-section-current", title("accessMatrix.section.current"), toolbar, filterBar, loading.root, exportBar);
  const root = el("div", "access-matrix", changeSection, currentSection);
  root.dataset.subject = subject.name;

  function fillSelect(node: HTMLSelectElement, allKey: MessageKey, values: string[], current: string): string {
    node.replaceChildren(Object.assign(el("option", undefined, t(allKey)), { value: "" }));
    for (const v of values) node.append(Object.assign(el("option", undefined, v), { value: v }));
    const keep = values.includes(current) ? current : "";
    node.value = keep;
    return keep;
  }

  const distinct = (values: string[]): string[] => [...new Set(values.filter((v) => v !== ""))].sort((a, b) => a.localeCompare(b));

  function visibleObjects(): GrantObject[] {
    return (result?.objects ?? []).filter((o) => matchesFilters(o, filters));
  }

  function syncFilters(): void {
    const objects = result?.objects ?? [];
    filters.database = fillSelect(databaseSelect, "accessMatrix.filter.allDatabases", distinct(objects.map((o) => o.database)), filters.database);
    const inDb = objects.filter((o) => !filters.database || o.database === filters.database);
    filters.schema = fillSelect(schemaSelect, "accessMatrix.filter.allSchemas", distinct(inDb.map((o) => o.schema)), filters.schema);
    schemaSelect.hidden = engine === "mysql";
    filterBar.hidden = view !== "permissions";
  }

  function objectItem(o: GrantObject): InspectionItem {
    const fields = [
      { label: t("accessMatrix.col.kind"), value: o.kind },
      { label: t("accessMatrix.col.owner"), value: o.owner || "—" },
    ];
    for (const p of o.privileges) {
      const text = p.sources
        .map((s) => (s.origin === "inherited" ? t(s.active ? "accessMatrix.origin.inheritedFrom" : "accessMatrix.origin.inactiveFrom", { chain: s.via.join(" > ") }) : t(`accessMatrix.origin.${s.origin}` as MessageKey)))
        .join("; ");
      fields.push({ label: p.privilege, value: text || "—" });
    }
    return { kind: "grant", title: objectLabel(o), fields, findings: [] };
  }

  function glyph(cell: Cell): string {
    return cell.origin === "direct" ? "●" : cell.origin === "inherited" ? "↳" : cell.origin === "inactive" ? "○" : "◆";
  }

  function renderMatrix(): void {
    const objects = visibleObjects();
    const columns = permissionColumns(objects);
    if (objects.length === 0) {
      body.replaceChildren(el("p", "muted am-empty", t(result?.objects.length ? "accessMatrix.noMatch" : "accessMatrix.empty")));
      return;
    }
    const head = el("tr", undefined, ...[t("accessMatrix.col.kind"), t("accessMatrix.col.object"), ...columns].map((h) => el("th", undefined, h)));
    const rows = objects.map((o) => {
      const tr = el("tr", "am-row");
      tr.dataset.key = objectKey(o);
      if (objectKey(o) === selected) tr.classList.add("row-selected");
      tr.append(el("td", "am-kind", o.kind), el("td", "am-object", objectLabel(o)));
      for (const c of columns) {
        const p = o.privileges.find((x) => x.privilege === c);
        const cell = cellOf(p);
        const td = el("td", "am-cell");
        if (cell) {
          td.classList.add(`am-${cell.origin}`);
          td.dataset.origin = cell.origin;
          td.title = originText(cell);
          td.setAttribute("aria-label", `${c}: ${originText(cell)}`);
          td.append(el("span", "am-mark", glyph(cell)));
        }
        tr.append(td);
      }
      tr.addEventListener("click", () => {
        selected = objectKey(o);
        for (const row of body.querySelectorAll(".am-row")) row.classList.toggle("row-selected", row === tr);
        deps.inspect?.(() => objectItem(o));
      });
      return tr;
    });
    const legend = el(
      "p",
      "muted am-legend",
      `● ${t("accessMatrix.origin.direct")} · ↳ ${t("accessMatrix.legend.inherited")} · ○ ${t("accessMatrix.legend.inactive")}`,
    );
    const table = el("table", "am-table", el("thead", undefined, head), el("tbody", undefined, ...rows));
    body.replaceChildren(legend, el("div", "am-scroll", table));
  }

  function groupRole(): AccessRole | undefined {
    return roles?.groups.find((g) => g.name === subject.name && (engine === "postgresql" || g.host === (subject.host ?? "")));
  }

  function renderMembers(): void {
    const group = groupRole();
    const members = group?.members ?? [];
    const memberRows = members.map((name) => {
      const known = roles ? [...roles.users, ...roles.groups].find((r) => r.name === name) : undefined;
      return el(
        "tr",
        "am-member",
        el("td", undefined, name),
        el("td", undefined, known ? t(known.kind === "group" ? "accessMatrix.members.group" : "accessMatrix.members.user") : "—"),
        el("td", undefined, known ? t(known.inactive ? "accessMatrix.members.inactive" : "accessMatrix.members.active") : "—"),
      );
    });
    const membersTable = members.length
      ? el(
          "table",
          "am-table am-members",
          el("thead", undefined, el("tr", undefined, ...(["name", "kind", "state"] as const).map((k) => el("th", undefined, t(`accessMatrix.members.col.${k}` as MessageKey))))),
          el("tbody", undefined, ...memberRows),
        )
      : el("p", "muted am-empty", t("accessMatrix.members.none"));
    // permissões do próprio grupo: só o que ele guarda, uma linha por objeto
    const own = (result?.objects ?? []).filter((o) => o.privileges.some((p) => p.sources.some((s) => s.origin === "direct")));
    const permRows = own.map((o) =>
      el(
        "tr",
        "am-group-perm",
        el("td", undefined, objectLabel(o)),
        el("td", undefined, o.privileges.filter((p) => p.sources.some((s) => s.origin === "direct")).map((p) => p.privilege).join(", ")),
      ),
    );
    const permsTable = own.length
      ? el("table", "am-table am-group-perms", el("tbody", undefined, ...permRows))
      : el("p", "muted am-empty", t("accessMatrix.members.noPermissions"));
    body.replaceChildren(
      el("h3", undefined, t("accessMatrix.members.title", { n: String(members.length) })),
      membersTable,
      el("h3", undefined, t("accessMatrix.members.permissionsTitle")),
      permsTable,
    );
  }

  function render(): void {
    permissionsTab.classList.toggle("active", view === "permissions");
    membersTab.classList.toggle("active", view === "members");
    permissionsTab.setAttribute("aria-pressed", String(view === "permissions"));
    membersTab.setAttribute("aria-pressed", String(view === "members"));
    csvButton.hidden = xlsxButton.hidden = view !== "permissions";
    syncFilters();
    warnings.replaceChildren(...(result?.warnings ?? []).map((w) => el("p", "rules-warning", w)));
    if (result && result.omitted > 0)
      warnings.append(el("p", "rules-warning", t("accessMatrix.omitted", { n: String(result.omitted) })));
    if (!result) return;
    if (view === "members") renderMembers();
    else renderMatrix();
  }

  bind(root, () => {
    if (result) render();
  });

  async function refresh(): Promise<GrantsResult | null> {
    const loaded = await runLoading(loading, async () => {
      const res = await client.call("access.grants", {
        id: connection.id,
        name: subject.name,
        ...(engine === "mysql" ? { host: subject.host ?? "" } : {}),
      });
      if (!res.ok) throw new Error(res.error.message);
      if (subject.kind === "group") {
        const r = await client.call("access.roles", { id: connection.id });
        roles = r.ok ? r.result : null;
      }
      return res.result;
    });
    if (!loaded) return null;
    result = loaded;
    render();
    return loaded;
  }

  // ---- filtros e abas
  databaseSelect.addEventListener("change", () => {
    filters.database = databaseSelect.value;
    render();
  });
  schemaSelect.addEventListener("change", () => {
    filters.schema = schemaSelect.value;
    render();
  });
  tableInput.addEventListener("input", () => {
    filters.table = tableInput.value;
    render();
  });
  permissionsTab.addEventListener("click", () => {
    view = "permissions";
    render();
  });
  membersTab.addEventListener("click", () => {
    view = "members";
    render();
  });
  refreshButton.addEventListener("click", () => void refresh());

  // ---- conceder e revogar
  const interventionDeps = { askPassword, host: deps.host };

  async function runSteps(steps: GrantStep[]): Promise<void> {
    let changed = false;
    for (const step of steps) {
      const outcome: InterventionOutcome = await runIntervention(client, connection.id, step.intervention, step.params, interventionDeps);
      if (outcome === "done") changed = true;
      else break;
    }
    if (changed) {
      await refresh();
      deps.onChange?.();
    }
  }

  async function askGrant(action: "grant" | "revoke"): Promise<void> {
    const objects = result?.objects ?? [];
    const levels = levelsFor(engine);
    const levelSelect = el("select", "field-input am-level");
    levelSelect.name = "am-level";
    for (const l of levels) levelSelect.append(Object.assign(el("option", undefined, t(`accessMatrix.level.${l}` as MessageKey)), { value: l }));
    const modelSelect = el("select", "field-input am-model");
    modelSelect.name = "am-model";
    for (const m of MODEL_IDS) modelSelect.append(Object.assign(el("option", undefined, t(`accessMatrix.model.${m}` as MessageKey)), { value: m }));
    const field = (name: string, label: MessageKey, values: string[], initial: string): [HTMLElement, HTMLInputElement] => {
      const input = el("input", "field-input");
      input.name = name;
      input.value = initial;
      input.setAttribute("list", `am-list-${name}`);
      const list = el("datalist");
      list.id = `am-list-${name}`;
      for (const v of values) list.append(Object.assign(el("option"), { value: v }));
      return [el("label", "field am-field", el("span", "field-label", t(label)), input, list), input];
    };
    const picked = objects.find((o) => objectKey(o) === selected);
    const [databaseRow, databaseInput] = field("am-db", engine === "mysql" ? "accessMatrix.dialog.databaseMysql" : "accessMatrix.dialog.database", distinct(objects.map((o) => o.database)), picked?.database || filters.database || connection.database);
    if (engine === "mysql") databaseRow.insertBefore(el("small", "muted am-field-hint", t("accessMatrix.dialog.databaseMysqlHelp")), databaseRow.querySelector("input"));
    const [schemaRow, schemaInput] = field("am-sch", "accessMatrix.dialog.schema", distinct(objects.map((o) => o.schema)), picked?.schema || filters.schema);
    const [tableRow, tableInput2] = field("am-tbl", "accessMatrix.dialog.table", distinct(objects.filter((o) => o.kind === "table").map((o) => o.name)), picked?.kind === "table" ? picked.name : "");
    const defaultsBox = el("input");
    defaultsBox.type = "checkbox";
    defaultsBox.name = "am-defaults";
    defaultsBox.checked = true;
    const ownersHost = el("div", "am-owners");
    const defaultsRow = el("div", "am-defaults", el("label", undefined, defaultsBox, " ", t("accessMatrix.dialog.defaults")), el("p", "muted", t("accessMatrix.dialog.defaultsHelp")), ownersHost);
    const ownerBoxes = new Map<string, HTMLInputElement>();
    const syncOwners = (): void => {
      const schema = schemaInput.value;
      const owners = distinct([connection.username, ...objects.filter((o) => !schema || o.schema === schema).map((o) => o.owner)]);
      ownerBoxes.clear();
      ownersHost.replaceChildren(
        ...owners.map((owner) => {
          const box = el("input");
          box.type = "checkbox";
          box.checked = true;
          box.value = owner;
          ownerBoxes.set(owner, box);
          return el("label", "am-owner", box, " ", owner);
        }),
      );
    };
    const preview = el("p", "muted am-model-preview");
    const syncLevel = (): void => {
      const level = levelSelect.value as GrantLevel;
      databaseRow.hidden = !(level === "database" || engine === "mysql");
      schemaRow.hidden = engine === "mysql" || level === "database";
      tableRow.hidden = level !== "table";
      defaultsRow.hidden = !(engine === "postgresql" && (level === "schema" || level === "all_tables"));
      const target: PermissionTarget = level === "all_tables" ? "table" : level;
      const model = modelSelect.value as PermissionModelId;
      preview.textContent = t("accessMatrix.dialog.includes", { privs: modelPrivileges(engine, model, level === "database" && engine === "mysql" ? "database" : target).join(", ") });
      syncOwners();
    };
    levelSelect.value = picked && levels.includes(picked.kind as GrantLevel) ? (picked.kind as GrantLevel) : levels[levels.length - 1] ?? "table";
    if (!levels.includes(levelSelect.value as GrantLevel)) levelSelect.value = levels[0] ?? "database";
    levelSelect.addEventListener("change", syncLevel);
    modelSelect.addEventListener("change", syncLevel);
    schemaInput.addEventListener("input", syncOwners);
    syncLevel();
    const label = (key: MessageKey, node: HTMLElement): HTMLElement => el("label", "field am-field", el("span", "field-label", t(key)), node);
    const content = el(
      "div",
      "am-dialog",
      label("accessMatrix.dialog.level", levelSelect),
      databaseRow,
      schemaRow,
      tableRow,
      label("accessMatrix.dialog.model", modelSelect),
      preview,
      defaultsRow,
    );
    const answer = await openDialog({
      title: t(action === "grant" ? "accessMatrix.dialog.grantTitle" : "accessMatrix.dialog.revokeTitle", { name: subject.name }),
      body: t("accessMatrix.dialog.body"),
      content,
      confirm: "accessMatrix.dialog.next",
      cancel: "interventions.cancel",
      host: deps.host,
    });
    if (answer === null) return;
    const level = levelSelect.value as GrantLevel;
    const steps = grantSteps({
      engine,
      action,
      level,
      model: modelSelect.value as PermissionModelId,
      subject,
      database: databaseInput.value.trim() || connection.database,
      schema: schemaInput.value.trim(),
      table: tableInput2.value.trim(),
      defaults: engine === "postgresql" && defaultsBox.checked,
      owners: [...ownerBoxes].filter(([, box]) => box.checked).map(([owner]) => owner),
    });
    await runSteps(steps);
  }

  grantButton.addEventListener("click", () => void askGrant("grant"));
  revokeButton.addEventListener("click", () => void askGrant("revoke"));

  // ---- reconciliar (PostgreSQL)
  async function reconcile(): Promise<void> {
    const modelSelect = el("select", "field-input am-model");
    modelSelect.name = "am-reconcile-model";
    for (const m of MODEL_IDS) modelSelect.append(Object.assign(el("option", undefined, t(`accessMatrix.model.${m}` as MessageKey)), { value: m }));
    const schemaChoice = el("select", "field-input am-schema-choice");
    schemaChoice.name = "am-reconcile-schema";
    schemaChoice.append(Object.assign(el("option", undefined, t("accessMatrix.filter.allSchemas")), { value: "" }));
    for (const s of distinct((result?.objects ?? []).map((o) => o.schema))) schemaChoice.append(Object.assign(el("option", undefined, s), { value: s }));
    schemaChoice.value = filters.schema;
    const ask = await openDialog({
      title: t("accessMatrix.reconcile.title", { name: subject.name }),
      body: t("accessMatrix.reconcile.body"),
      content: el(
        "div",
        "am-dialog",
        el("label", "field am-field", el("span", "field-label", t("accessMatrix.dialog.model")), modelSelect),
        el("label", "field am-field", el("span", "field-label", t("accessMatrix.dialog.schema")), schemaChoice),
      ),
      confirm: "accessMatrix.reconcile.check",
      cancel: "interventions.cancel",
      host: deps.host,
    });
    if (ask === null) return;
    const res = await client.call("access.reconcile_plan", {
      id: connection.id,
      group: subject.name,
      ...(schemaChoice.value ? { schema: schemaChoice.value } : {}),
      model: modelSelect.value as ReconcileModel,
    });
    if (!res.ok) {
      showToast(t("accessMatrix.reconcile.failed", { message: res.error.message }), { kind: "error", durationMs: 8000 });
      return;
    }
    const plan = res.result;
    if (!plan.applicable || plan.items.length === 0) {
      await openDialog({
        title: t("accessMatrix.reconcile.title", { name: subject.name }),
        body: t(plan.applicable ? "accessMatrix.reconcile.nothing" : "accessMatrix.reconcile.notApplicable"),
        content: plan.warnings.length ? el("div", undefined, ...plan.warnings.map((w) => el("p", "rules-warning", w))) : undefined,
        confirm: "interventions.result.close",
        host: deps.host,
      });
      return;
    }
    const unchecked = new Set<number>();
    const list = el(
      "ul",
      "am-reconcile-list",
      ...plan.items.map((item, i) => {
        const box = el("input");
        box.type = "checkbox";
        box.checked = true;
        box.dataset.index = String(i);
        box.addEventListener("change", () => (box.checked ? unchecked.delete(i) : unchecked.add(i)));
        const what = t(item.kind === "missing_default" ? "accessMatrix.reconcile.missingDefault" : "accessMatrix.reconcile.missingGrant");
        return el("li", "am-reconcile-item", el("label", undefined, box, " ", el("strong", undefined, item.object), ` (${what}${item.owner ? `, ${item.owner}` : ""}): ${item.missing.join(", ")}`));
      }),
    );
    const confirmed = await openDialog({
      title: t("accessMatrix.reconcile.listTitle", { n: String(plan.items.length) }),
      body: t("accessMatrix.reconcile.listBody"),
      content: el("div", undefined, ...plan.warnings.map((w) => el("p", "rules-warning", w)), list),
      confirm: "accessMatrix.reconcile.apply",
      cancel: "interventions.cancel",
      host: deps.host,
    });
    if (confirmed === null) return;
    const actions = selectedActions(plan, unchecked);
    if (actions.length === 0) return;
    await runSteps(
      actions.map((a) => ({
        intervention: a.intervention,
        // as permissões chegam em lista; o catálogo aceita o texto separado por vírgula
        params: Object.fromEntries(
          Object.entries(a.params).map(([k, v]) => [k, Array.isArray(v) ? v.join(",") : (v as string | number)]),
        ),
      })),
    );
  }
  reconcileButton.addEventListener("click", () => void reconcile());

  // ---- clonar para outro usuário ou grupo
  cloneButton.addEventListener(
    "click",
    () =>
      void cloneFlow(client, {
        connection,
        subject,
        engine,
        askPassword,
        host: deps.host,
        onChange: async () => {
          await refresh();
          deps.onChange?.();
        },
      }),
  );

  // ---- exportar, com a origem no arquivo como toda grade
  async function exportAs(format: "csv" | "xlsx"): Promise<void> {
    const objects = visibleObjects();
    const { headers, rows } = exportTable(objects, permissionColumns(objects));
    const origin = {
      module: diagnosticsModule("access"),
      table: t("tableExport.tables.permissions"),
      connection: connection.name,
      filters: [{ label: `${t("tableExport.origin.subject")}: ${subject.name}`, slug: subject.name }],
    };
    await saveTable(format, origin, headers, rows, client);
  }
  csvButton.addEventListener("click", () => void exportAs("csv"));
  xlsxButton.addEventListener("click", () => void exportAs("xlsx"));

  return { root, refresh };
}
