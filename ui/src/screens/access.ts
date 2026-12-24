import { Plus, RefreshCw, Trash2 } from "lucide";
import type { BridgeClient } from "../bridge/client";
import type {
  AccessRole,
  AccessRolesResult,
  ConnectionRecord,
  InterventionParams,
  UserActivity,
} from "../bridge/commands";
import { createAccessMatrix } from "../components/access-matrix";
import { createDataGrid, type DataGrid, type GridColumn } from "../components/data-grid";
import { diagnosticsModule } from "../components/table-export";
import { openDialog } from "../components/dialog";
import { el } from "../components/dom";
import { setupTabs } from "../components/tabs";
import { icon } from "../components/icons";
import { createUsageReader, historyButton } from "./users";
import type { InspectionItem } from "../components/inspection";
import { runIntervention } from "../components/intervention";
import { createLoadingArea, withLoadingArea } from "../components/loading";
import { bind, bindAttr, bindText, t, type MessageKey } from "../i18n";
import { renderError } from "./connections";
import { techName } from "../components/tech";
import { formatDateTime, formatNumber } from "./tables-indexes";
import { blockReason, gateControl, memberBlockReason } from "../components/privileges";

export interface AccessDeps {
  connectionId: () => number;
  connection: (id: number) => ConnectionRecord | undefined;
  askPassword: (record: ConnectionRecord) => Promise<string | null>;
  inspect?: (build: (() => InspectionItem) | null) => void;
  /** Abre o histórico de sessões gravado deste usuário em Sessões. */
  openHistory?: (user: string) => void;
}

export interface AccessView {
  root: HTMLElement;
  refresh(): Promise<AccessRolesResult | null>;
  reset(): void;
  result(): AccessRolesResult | null;
}

/** Texto "usuário@host" de um rótulo do MySQL (a leitura devolve os membros assim). */
export function splitLabel(label: string): { name: string; host: string } {
  const at = label.lastIndexOf("@");
  return at < 0 ? { name: label, host: "" } : { name: label.slice(0, at), host: label.slice(at + 1) };
}

export const accessKey = (r: AccessRole): string => `${r.name}\u0000${r.host}`;

/** Nome mostrado de uma conta: no MySQL, `nome@host`. */
export function accessLabel(r: AccessRole): string {
  return r.host ? `${r.name}@${r.host}` : r.name;
}

/**
 * Linha da grade: uma conta do servidor ou, com `unregistered`, um nome que só aparece no uso (conta
 * já excluída, ou que o app não pôde ler). Esta não tem ações.
 */
interface AccessRow extends AccessRole {
  unregistered?: boolean;
  /** Junto com `unregistered`: a conexão não pode ler as contas, então não dá para dizer se existe. */
  accountUnread?: boolean;
}

const USAGE_STATES = ["active", "idle", "inactive", "unknown"] as const;
const PASSWORD_STATES = ["no_expiry", "valid", "expired"] as const;
type Tab = "users" | "groups" | "aborted" | "objects";

/** Estados do filtro da subaba Usuários. Uma conta pode ter mais de um: superusuário também é ativo ou inativo. */
const USER_STATES = ["active", "inactive", "superuser", "unregistered"] as const;
type UserState = (typeof USER_STATES)[number];

function inState(r: AccessRow, state: UserState): boolean {
  if (r.unregistered || state === "unregistered") return Boolean(r.unregistered && !r.accountUnread) && state === "unregistered";
  if (state === "superuser") return r.superuser;
  return r.inactive === (state === "inactive");
}

interface Field {
  name: string;
  label: string;
  /** Lista fechada de valores. */
  options?: { value: string; label: string }[];
  type?: "text" | "number" | "checkbox";
  placeholder?: string;
  required?: boolean;
  value?: string;
}

/** Diálogo curto com campos; devolve os valores ou null se cancelou. Repete até os obrigatórios estarem preenchidos. */
async function askFields(
  title: string,
  fields: Field[],
  confirm: MessageKey,
  hint?: string,
  validate?: (values: Record<string, string>) => string | null,
): Promise<Record<string, string> | null> {
  let error = "";
  const saved: Record<string, string> = {};
  for (const f of fields) saved[f.name] = f.value ?? "";
  for (;;) {
    const controls = fields.map((f) => {
      let control: HTMLInputElement | HTMLSelectElement;
      if (f.options) {
        const select = el("select", "field-input");
        for (const o of f.options) select.append(Object.assign(el("option", undefined, o.label), { value: o.value }));
        select.value = saved[f.name] ?? "";
        control = select;
      } else {
        const input = el("input", f.type === "checkbox" ? undefined : "field-input");
        input.type = f.type ?? "text";
        if (f.placeholder) input.placeholder = f.placeholder;
        if (f.type === "checkbox") input.checked = saved[f.name] === "1";
        else input.value = saved[f.name] ?? "";
        control = input;
      }
      control.name = f.name;
      return { f, control };
    });
    const content = el(
      "div",
      "access-form",
      ...(hint ? [el("p", "muted", hint)] : []),
      ...controls.map(({ f, control }) => el("label", "field", el("span", "field-label", f.label), control)),
      ...(error ? [el("p", "rules-warning access-form-error", error)] : []),
    );
    const answer = await openDialog({ title, body: "", content, confirm, cancel: "access.cancel" });
    if (answer === null) return null;
    for (const { f, control } of controls) {
      saved[f.name] =
        f.type === "checkbox" ? ((control as HTMLInputElement).checked ? "1" : "") : control.value.trim();
    }
    const missing = fields.find((f) => (f.required ?? true) && f.type !== "checkbox" && saved[f.name] === "");
    if (missing) {
      error = t("access.errors.required", { field: missing.label });
      continue;
    }
    const invalid = validate?.(saved) ?? null;
    if (invalid) {
      error = invalid;
      continue;
    }
    return { ...saved };
  }
}

/** Aba Acessos: usuários e grupos, quem está em cada grupo e as ações pelo fluxo de intervenção. */
export function createAccessView(client: BridgeClient, deps: AccessDeps): AccessView {
  let current: AccessRolesResult | null = null;
  let activity = new Map<string, UserActivity>();
  let search = "";
  let showSystem = false;
  // subaba escolhida: vale por conexão porque a tela é criada uma vez por conexão
  let tab: Tab = "users";
  const typed = new Map<number, string>();
  // uso das contas, lido junto e mostrado na mesma linha de cada usuário
  const usage = createUsageReader(client, {
    connectionId: deps.connectionId,
    connection: deps.connection,
    askPassword: deps.askPassword,
    passwords: typed,
    onChange: () => view.refresh(),
  });

  const refreshButton = el("button", "btn btn-primary", icon(RefreshCw), bindText(el("span"), "access.refresh"));
  refreshButton.type = "button";
  refreshButton.dataset.action = "refresh-access";
  refreshButton.addEventListener("click", () => void view.refresh());
  const createUserButton = el("button", "btn", icon(Plus), bindText(el("span"), "access.createUser"));
  createUserButton.type = "button";
  createUserButton.dataset.action = "create-user";
  createUserButton.addEventListener("click", () => void createUser());
  const createGroupButton = el("button", "btn", icon(Plus), bindText(el("span"), "access.createGroup"));
  createGroupButton.type = "button";
  createGroupButton.dataset.action = "create-group";
  createGroupButton.addEventListener("click", () => void createGroup());
  // Criar e alterar usuários e grupos pede a categoria de Administração
  for (const target of [createUserButton, createGroupButton]) gateControl(target, deps.connectionId, (id) => blockReason(id, "access.write"));
  const readAt = el("span", "ti-read-at muted");
  const searchInput = el("input", "field-input users-search");
  searchInput.type = "search";
  searchInput.name = "access-search";
  bind(searchInput, (node) => {
    node.placeholder = t("access.searchPlaceholder");
    node.setAttribute("aria-label", t("access.searchLabel"));
  });
  searchInput.addEventListener("input", () => {
    search = searchInput.value;
    render();
  });

  const systemToggle = el("label", "users-system-toggle");
  const systemBox = el("input");
  systemBox.type = "checkbox";
  systemBox.name = "access-show-system";
  systemBox.addEventListener("change", () => {
    showSystem = systemBox.checked;
    render();
  });
  systemToggle.append(systemBox, bindText(el("span"), "access.showSystem"));

  // estados como botões, no mesmo desenho da aba Sessões; sem nenhum marcado aparecem todos
  let states: UserState[] = [];
  const setStates = (list: UserState[]): void => {
    states = list;
    render();
  };
  const allStates = el("button", "client-state-chip client-state-preset");
  allStates.type = "button";
  allStates.dataset.statePreset = "all";
  bindText(allStates, "clients.allStates");
  allStates.addEventListener("click", () => setStates([]));
  const stateChips = new Map<UserState, HTMLButtonElement>();
  for (const state of USER_STATES) {
    const chip = el("button", "client-state-chip");
    chip.type = "button";
    chip.dataset.state = state;
    chip.addEventListener("click", () => setStates(states.includes(state) ? states.filter((s) => s !== state) : [...states, state]));
    stateChips.set(state, chip);
  }
  const stateGroup = el(
    "div",
    "client-states access-states",
    bindText(el("span", "client-states-label muted"), "clients.states"),
    allStates,
    ...stateChips.values(),
  );
  stateGroup.setAttribute("role", "group");
  stateGroup.dataset.filter = "access-state";
  bindAttr(stateGroup, "aria-label", "clients.filterState");
  bindAttr(stateGroup, "title", "clients.statesHint");

  /** Marca e contagem de cada estado, sobre os usuários que a busca e as contas do sistema deixam ver. */
  function updateStateChips(users: AccessRow[]): void {
    allStates.setAttribute("aria-pressed", String(states.length === 0));
    for (const [state, chip] of stateChips) {
      const count = users.filter((r) => inState(r, state)).length;
      chip.textContent = `${t(`access.state.${state}` as MessageKey)} (${count})`;
      // só há o que filtrar quando existe uma conta fora do cadastro
      chip.hidden = state === "unregistered" && count === 0 && !states.includes(state);
      chip.setAttribute("aria-pressed", String(states.includes(state)));
    }
  }

  // os outros filtros de Usuários, numa linha com a busca
  const filters = { usage: "", group: "", password: "" };
  function filterSelect(name: keyof typeof filters, label: MessageKey): HTMLSelectElement {
    const select = el("select", "field-input access-filter");
    select.name = `access-filter-${name}`;
    bindAttr(select, "aria-label", label);
    select.addEventListener("change", () => {
      filters[name] = select.value;
      render();
    });
    return select;
  }
  const usageSelect = filterSelect("usage", "access.filter.usage");
  const groupSelect = filterSelect("group", "access.filter.group");
  const passwordSelect = filterSelect("password", "access.filter.password");
  const clearFilters = el("button", "btn btn-small", bindText(el("span"), "access.filter.clear"));
  clearFilters.type = "button";
  clearFilters.dataset.action = "clear-access-filters";
  clearFilters.addEventListener("click", () => {
    filters.usage = filters.group = filters.password = "";
    search = searchInput.value = "";
    setStates([]);
  });

  function fillSelect(select: HTMLSelectElement, value: string, options: [string, string][]): void {
    // um grupo que deixou de existir continua na lista enquanto estiver escolhido: o filtro não some calado
    if (value && !options.some(([v]) => v === value)) options.push([value, value.slice(1)]);
    const key = JSON.stringify(options);
    if (select.dataset.options !== key) {
      select.dataset.options = key;
      select.replaceChildren(...options.map(([v, label]) => Object.assign(el("option", undefined, label), { value: v })));
    }
    select.value = value;
  }

  function updateFilters(): void {
    fillSelect(usageSelect, filters.usage, [["", t("access.filter.anyUsage")], ...USAGE_STATES.map((s): [string, string] => [s, t(`access.usage.${s}` as MessageKey)])]);
    fillSelect(passwordSelect, filters.password, [["", t("access.filter.anyPassword")], ...PASSWORD_STATES.map((s): [string, string] => [s, t(`access.filter.password_${s}` as MessageKey)])]);
    const names = [...new Set((current?.users ?? []).flatMap((r) => r.groups))].sort();
    // "=nome" para um grupo não se confundir com as opções fixas
    fillSelect(groupSelect, filters.group, [["", t("access.filter.anyGroup")], ["-", t("access.filter.noGroup")], ...names.map((g): [string, string] => [`=${g}`, g])]);
    groupSelect.hidden = !current?.groups_available;
    usageSelect.hidden = usage.users().length === 0 && !filters.usage;
    clearFilters.hidden = !search && !states.length && !Object.values(filters).some(Boolean);
  }

  const passes = (r: AccessRow): boolean => {
    if (filters.usage && activity.get(r.name)?.state !== filters.usage) return false;
    if (filters.password && (r.unregistered || r.password.state !== filters.password)) return false;
    if (filters.group === "-") return !r.unregistered && r.groups.length === 0;
    return !filters.group || r.groups.includes(filters.group.slice(1));
  };

  const status = el("div", "conn-status");
  status.hidden = true;
  const notice = bindText(el("p", "muted access-disabled"), "access.noConnection");
  const body = el("div", "ti-body access-body");
  body.hidden = true;
  const loading = createLoadingArea({ timeoutMs: 120_000, onRetry: () => void view.refresh() });
  loading.content.append(body);
  const filterRow = el("div", "access-filters", searchInput, usageSelect, groupSelect, passwordSelect, clearFilters, el("span", "spacer"), systemToggle);
  const root = el(
    "div",
    "users-view access-view",
    el("div", "ti-header", refreshButton, createUserButton, createGroupButton, readAt),
    filterRow,
    notice,
    status,
    loading.root,
  );
  bind(root, () => {
    if (current) render();
  });

  const hasConnection = (): boolean => deps.connectionId() > 0 && deps.connection(deps.connectionId()) !== undefined;

  /** Sem conexão ligada a tela fica desabilitada como as outras. */
  function syncEnabled(): void {
    const on = hasConnection();
    notice.hidden = on;
    refreshButton.disabled = !on;
    createUserButton.disabled = !on || !current?.readable;
    createGroupButton.disabled = !on || !current?.groups_available;
    searchInput.disabled = !on;
  }
  syncEnabled();

  const mysql = (): boolean => current?.engine === "mysql";
  const run = async (id: string, params: InterventionParams, secret?: { name: string; subject: string }, extra?: () => HTMLElement): Promise<boolean> => {
    const outcome = await runIntervention(client, deps.connectionId(), id, params, {
      askPassword: deps.askPassword,
      ...(secret ? { secret } : {}),
      ...(extra ? { extra } : {}),
    });
    if (outcome === "done") await view.refresh();
    return outcome === "done";
  };
  const iv = (action: string): string => `${current?.engine ?? "postgresql"}.access.${action}`;
  /** Parâmetros que apontam a conta: PostgreSQL `role`/`user`; MySQL `user` e `host`. */
  const account = (r: AccessRole, pgName: "role" | "user"): InterventionParams =>
    mysql() ? { user: r.name, host: r.host } : { [pgName]: r.name };
  const groupName = (label: string): string => (mysql() ? splitLabel(label).name : label);

  // --- ações -------------------------------------------------------------------------------------

  /**
   * no MySQL, entrar no grupo não basta: sem SET DEFAULT ROLE as permissões dele não valem no
   * login. A caixa vem marcada em todo caminho que coloca alguém num grupo.
   */
  const defaultField = (): Field[] => (mysql() ? [{ name: "default", label: t("access.field.setDefault"), type: "checkbox", value: "1" }] : []);
  const joinGroup = (group: string, user: InterventionParams, values: Record<string, string>): Promise<boolean> =>
    run(iv(mysql() && values.default === "1" ? "group.add_member_default" : "group.add_member"), { group, ...user });

  async function createUser(): Promise<void> {
    const groups = current?.groups ?? [];
    const fields: Field[] = [{ name: "name", label: t("access.field.user") }];
    if (mysql()) fields.push({ name: "host", label: t("access.field.host"), value: "%" });
    const values = await askFields(t("access.createUser"), fields, "access.next", t("access.createUserHint"));
    if (!values) return;
    const params: InterventionParams = mysql() ? { user: values.name as string, host: values.host as string } : { role: values.name as string };
    const ok = await run(iv("user.create"), params, { name: "password", subject: values.name as string });
    if (ok) switchTab("users");
    if (ok && groups.length && current?.groups_available) {
      // o usuário já pode entrar num grupo logo depois de criado (cada passo é uma intervenção)
      const picked = await askFields(
        t("access.addToGroup"),
        [{ name: "group", label: t("access.field.group"), options: groups.map((g) => ({ value: g.name, label: g.name })) }, ...defaultField()],
        "access.next",
        t("access.addAfterCreate"),
      );
      if (picked) {
        const member: AccessRole = { ...(groups[0] as AccessRole), name: values.name as string, host: mysql() ? (values.host as string) : "" };
        await joinGroup(picked.group as string, account(member, "user"), picked);
      }
    }
  }

  async function createGroup(): Promise<void> {
    const values = await askFields(t("access.createGroup"), [{ name: "group", label: t("access.field.group") }], "access.next");
    if (values && (await run(iv("group.create"), { group: values.group as string }))) switchTab("groups");
  }

  const toggleActive = (r: AccessRole): Promise<boolean> =>
    run(iv(r.inactive ? "user.enable" : "user.disable"), account(r, "role"), undefined, () =>
      el("p", "muted access-session-note", t("access.sessionsNote")),
    );

  const resetPassword = (r: AccessRole): Promise<boolean> =>
    run(iv("user.reset_password"), account(r, "role"), { name: "password", subject: accessLabel(r) });

  /** Pede a validade da senha; devolve o parâmetro da intervenção ou null se cancelou. */
  async function askExpiry(): Promise<InterventionParams | null> {
    const field: Field = mysql()
      ? { name: "days", label: t("access.field.days"), type: "number", placeholder: "90" }
      : { name: "valid_until", label: t("access.field.validUntil"), placeholder: "2027-12-31" };
    const values = await askFields(
      t("access.setExpiry"),
      [field],
      "access.next",
      t(mysql() ? "access.expiryHintMysql" : "access.expiryHintPg"),
      (v) => {
        if (mysql()) return /^\d+$/.test(v.days ?? "") && Number(v.days) > 0 ? null : t("access.errors.days");
        return /^\d{4}-\d{2}-\d{2}([ T].*)?$/.test(v.valid_until ?? "") ? null : t("access.errors.date");
      },
    );
    if (!values) return null;
    return mysql() ? { days: Number(values.days) } : { valid_until: values.valid_until as string };
  }

  async function setExpiry(r: AccessRole): Promise<void> {
    const params = await askExpiry();
    if (params) await run(iv("user.password_expiry_set"), { ...account(r, "role"), ...params });
  }

  const clearExpiry = (r: AccessRole): Promise<boolean> => run(iv("user.password_expiry_clear"), account(r, "role"));

  async function addToGroup(user: AccessRole): Promise<void> {
    const options = (current?.groups ?? []).filter((g) => !user.groups.some((x) => groupName(x) === g.name)).map((g) => ({ value: g.name, label: g.name }));
    if (!options.length) return void (await openDialog({ title: t("access.addToGroup"), body: t("access.noGroupToAdd"), confirm: "access.ok" }));
    const values = await askFields(
      t("access.addToGroup"),
      [{ name: "group", label: t("access.field.group"), options }, ...defaultField()],
      "access.next",
    );
    if (values) await joinGroup(values.group as string, account(user, "user"), values);
  }

  async function removeFromGroup(user: AccessRole): Promise<void> {
    const values = await askFields(
      t("access.removeFromGroup"),
      [{ name: "group", label: t("access.field.group"), options: user.groups.map((g) => ({ value: groupName(g), label: g })) }],
      "access.next",
    );
    if (values) await run(iv("group.remove_member"), { group: values.group as string, ...account(user, "user") });
  }

  /** Colocar usuário no grupo, a partir do grupo. */
  async function addMember(group: AccessRole): Promise<void> {
    const options = (current?.users ?? [])
      .filter((u) => !group.members.includes(accessLabel(u)))
      .map((u) => ({ value: accessKey(u), label: accessLabel(u) }));
    if (!options.length) return void (await openDialog({ title: t("access.addMember"), body: t("access.noUserToAdd"), confirm: "access.ok" }));
    const values = await askFields(t("access.addMember"), [{ name: "user", label: t("access.field.user"), options }, ...defaultField()], "access.next");
    const user = current?.users.find((u) => accessKey(u) === values?.user);
    if (user && values) await joinGroup(group.name, account(user, "user"), values);
  }

  async function removeMember(group: AccessRole): Promise<void> {
    const options = group.members.map((m) => ({ value: m, label: m }));
    const values = await askFields(t("access.removeMember"), [{ name: "user", label: t("access.field.user"), options }], "access.next");
    if (!values) return;
    const user = mysql()
      ? (() => {
          const { name, host } = splitLabel(values.user as string);
          return { user: name, host };
        })()
      : { user: values.user as string };
    await run(iv("group.remove_member"), { group: group.name, ...user });
  }

  // a prévia traz o `group_check` (membros e dependentes): o diálogo de confirmação o mostra
  const dropGroup = (g: AccessRole): Promise<boolean> => run(iv("group.drop"), { group: g.name });

  // --- vários usuários de uma vez ---------------------------------------------------------

  const marked = new Set<string>();
  const toPair = (r: AccessRole): [string, string] => [r.name, r.host];

  /** Contas do sistema, superusuários e a conta desta conexão não entram em lote. */
  const canMark = (r: AccessRow): boolean => !r.unregistered && !r.system && !r.superuser && !r.own;
  const markable = (): AccessRole[] => (grids.users?.rows() ?? []).filter(canMark);
  const markedUsers = (): AccessRole[] => markable().filter((r) => marked.has(accessKey(r)));

  interface BulkAction {
    data: string;
    label: MessageKey;
    danger?: boolean;
    member?: boolean;
    /** Das marcadas, as que a ação muda. */
    applies: (r: AccessRole) => boolean;
    run: (list: AccessRole[]) => Promise<unknown>;
  }

  /** Quem recebe o comando, no diálogo de confirmação. */
  function targetList(list: AccessRole[]): HTMLElement {
    return el(
      "div",
      "client-bulk-list",
      el("p", "field-label", t("access.bulk.listTitle", { count: String(list.length) })),
      el("ul", undefined, ...list.map((r) => el("li", undefined, techName(accessLabel(r))))),
    );
  }
  const runMany = (action: string, list: AccessRole[], params: InterventionParams = {}): Promise<boolean> =>
    run(iv(action), { ...params, accounts: list.map(toPair) }, undefined, () => targetList(list));

  async function addManyToGroup(list: AccessRole[]): Promise<void> {
    const options = (current?.groups ?? []).filter((g) => !g.system).map((g) => ({ value: g.name, label: g.name }));
    if (!options.length) return void (await openDialog({ title: t("access.addToGroup"), body: t("access.noGroups"), confirm: "access.ok" }));
    const values = await askFields(
      t("access.addToGroup"),
      [
        { name: "group", label: t("access.field.group"), options, value: options[0]?.value },
        // sem ser role padrão, o grupo não vale no login: em lote já vem marcado
        ...(mysql() ? [{ name: "default", label: t("access.field.setDefaultMany"), type: "checkbox" as const, value: "1" }] : []),
      ],
      "access.next",
    );
    if (values) await runMany(values.default === "1" ? "user.add_to_group_default_many" : "user.add_to_group_many", list, { group: values.group as string });
  }

  async function removeManyFromGroup(list: AccessRole[]): Promise<void> {
    const names = [...new Set(list.flatMap((r) => r.groups))].sort();
    const options = names.map((g) => ({ value: groupName(g), label: g }));
    const values = await askFields(t("access.removeFromGroup"), [{ name: "group", label: t("access.field.group"), options, value: options[0]?.value }], "access.next");
    // só quem está no grupo escolhido
    if (values) await runMany("user.remove_from_group_many", list.filter((r) => r.groups.some((g) => groupName(g) === values.group)), { group: values.group as string });
  }

  async function setManyExpiry(list: AccessRole[]): Promise<void> {
    const params = await askExpiry();
    if (params) await runMany("user.password_expiry_set_many", list, params);
  }

  const dropUsers = (list: AccessRole[]): Promise<boolean> => runMany("user.drop", list);

  const BULK: BulkAction[] = [
    { data: "bulk-add-to-group", label: "access.addToGroup", member: true, applies: () => true, run: addManyToGroup },
    { data: "bulk-remove-from-group", label: "access.removeFromGroup", member: true, applies: (r) => r.groups.length > 0, run: removeManyFromGroup },
    { data: "bulk-disable", label: "access.disable", applies: (r) => !r.inactive, run: (list) => runMany("user.disable_many", list) },
    { data: "bulk-enable", label: "access.enable", applies: (r) => r.inactive, run: (list) => runMany("user.enable_many", list) },
    { data: "bulk-set-expiry", label: "access.setExpiry", applies: () => true, run: setManyExpiry },
    { data: "bulk-clear-expiry", label: "access.clearExpiry", applies: () => true, run: (list) => runMany("user.password_expiry_clear_many", list) },
    { data: "bulk-drop", label: "access.dropUser", danger: true, applies: () => true, run: dropUsers },
  ];
  const bulkText = el("span", "client-bulk-count");
  const bulkButtons = BULK.map((action) => {
    const button = el("button", action.danger ? "btn btn-small btn-danger-ghost" : "btn btn-small", ...(action.danger ? [icon(Trash2)] : []), bindText(el("span"), action.label));
    button.type = "button";
    button.dataset.action = action.data;
    gateControl(button, deps.connectionId, action.member ? memberBlockReason : (id) => blockReason(id, "access.write"));
    button.addEventListener("click", () => {
      const list = markedUsers().filter(action.applies);
      if (list.length) void action.run(list);
    });
    return { action, button };
  });
  const bulkClear = el("button", "btn btn-small", bindText(el("span"), "clients.bulk.clear"));
  bulkClear.type = "button";
  bulkClear.dataset.action = "bulk-clear";
  bulkClear.addEventListener("click", () => {
    marked.clear();
    syncMarks();
  });
  const bulkBar = el("div", "client-bulk access-bulk", bulkText, ...bulkButtons.map((b) => b.button), el("span", "spacer"), bulkClear);
  bulkBar.setAttribute("role", "region");
  bindAttr(bulkBar, "aria-label", "access.bulk.title");

  /** Caixas da grade, a de marcar todos e a barra seguem `marked`; quem saiu da vista é desmarcado. */
  function syncMarks(): void {
    const list = markedUsers();
    const keep = new Set(list.map(accessKey));
    for (const key of [...marked]) if (!keep.has(key)) marked.delete(key);
    for (const box of root.querySelectorAll<HTMLInputElement>("input[data-mark-user]")) {
      box.checked = marked.has(box.dataset.markUser ?? "");
      box.closest("tr")?.classList.toggle("row-marked", box.checked);
    }
    const total = markable().length;
    const all = root.querySelector<HTMLInputElement>('input[name="access-select-all"]');
    if (all) {
      all.checked = total > 0 && marked.size === total;
      all.indeterminate = marked.size > 0 && marked.size < total;
      all.disabled = total === 0;
    }
    bulkBar.hidden = marked.size === 0 || tab !== "users";
    bulkBar.dataset.count = String(marked.size);
    bulkText.textContent = marked.size === 1 ? t("access.bulk.one") : t("access.bulk.count", { count: String(marked.size) });
    for (const { action, button } of bulkButtons) {
      button.hidden = Boolean(action.member) && !current?.groups_available;
      button.disabled = !list.some(action.applies);
    }
  }

  function markCell(r: AccessRole): Node {
    if (!canMark(r)) {
      const none = el("span", "client-mark-own muted", "—");
      none.title = t(r.own ? "access.bulk.own" : "access.bulk.protected");
      return none;
    }
    const box = el("input", "client-mark");
    box.type = "checkbox";
    box.dataset.markUser = accessKey(r);
    box.checked = marked.has(accessKey(r));
    box.setAttribute("aria-label", t("access.bulk.select", { name: accessLabel(r) }));
    box.addEventListener("change", () => {
      if (box.checked) marked.add(accessKey(r));
      else marked.delete(accessKey(r));
      syncMarks();
    });
    return box;
  }

  function markAllHeader(): Node {
    const box = el("input", "client-mark-all");
    box.type = "checkbox";
    box.name = "access-select-all";
    box.setAttribute("aria-label", t("access.bulk.selectAll"));
    box.title = t("access.bulk.selectAll");
    box.addEventListener("change", () => {
      if (box.checked) for (const r of markable()) marked.add(accessKey(r));
      else marked.clear();
      syncMarks();
    });
    // a grade refaz o cabeçalho: o estado vem de `marked` logo depois
    queueMicrotask(syncMarks);
    return box;
  }

  // --- Inspeção ----------------------------------------------------------------------------------

  function actionButton(action: string, label: MessageKey, handler: () => unknown, danger = false, reason = (id: number | null) => blockReason(id, "access.write")): HTMLButtonElement {
    const button = el("button", danger ? "btn btn-small btn-danger" : "btn btn-small", t(label));
    button.type = "button";
    button.dataset.action = action;
    button.disabled = !hasConnection();
    gateControl(button, deps.connectionId, reason);
    button.addEventListener("click", () => void handler());
    return button;
  }

  function passwordText(r: AccessRole): string {
    if (r.password.state === "no_expiry") return t("access.password.no_expiry");
    const when = r.password.expires_at ? formatDateTime(r.password.expires_at) : "";
    // expirada à mão no MySQL: não há data para mostrar
    if (r.password.state === "expired" && !when) return t("access.password.expiredNow");
    return t(`access.password.${r.password.state}` as MessageKey, { time: when });
  }

  function stateText(r: AccessRow): string {
    if (r.unregistered) return r.accountUnread ? "—" : t("access.state.unregistered");
    const parts: string[] = [];
    if (r.kind === "user") parts.push(t(r.inactive ? "access.state.inactive" : "access.state.active"));
    if (r.kind === "user" && !r.can_login && !r.inactive) parts.push(t("access.state.nologin"));
    if (r.superuser) parts.push(t("access.state.superuser"));
    if (r.system) parts.push(t("access.state.system"));
    return parts.join(" · ") || "—";
  }

  const usageText = (r: AccessRow): string => {
    const act = activity.get(r.name);
    return act ? t(`access.usage.${act.state}` as MessageKey) : "—";
  };

  function roleItem(r: AccessRow): InspectionItem {
    const list = (items: string[]): string => (items.length ? items.join(", ") : t("access.none"));
    const fields: InspectionItem["fields"] = [{ label: t("access.col.state"), value: stateText(r) }];
    if (r.kind === "user") {
      fields.push(
        { label: t("access.col.groups"), value: list(r.groups) },
        { label: t("access.col.password"), value: passwordText(r) },
      );
      const act = activity.get(r.name);
      fields.push({ label: t("access.col.activity"), value: usageText(r) }, ...(act ? usage.fields(act) : []));
    } else {
      fields.push({ label: t("access.col.members"), value: list(r.members) });
    }
    const box = el("div", "access-actions");
    box.dataset.kind = r.kind;
    // O histórico vale também para usuário de sistema ou superusuário (só leitura)
    const history = r.kind === "user" ? historyButton(r.name, deps.openHistory) : null;
    if (history) box.append(history);
    if (r.unregistered) {
      return { kind: "access-user", title: accessLabel(r), fields: fields.filter((f) => f.label !== t("access.col.groups") && f.label !== t("access.col.password")), findings: [], hideFindings: true, actions: box };
    }
    if (!r.system && !r.superuser) {
      if (r.kind === "user") {
        box.append(
          actionButton(r.inactive ? "enable-user" : "disable-user", r.inactive ? "access.enable" : "access.disable", () => toggleActive(r)),
          actionButton("reset-password", "access.resetPassword", () => resetPassword(r)),
          actionButton("set-expiry", "access.setExpiry", () => setExpiry(r)),
          actionButton("clear-expiry", "access.clearExpiry", () => clearExpiry(r)),
        );
        if (current?.groups_available) {
          box.append(
            actionButton("add-to-group", "access.addToGroup", () => addToGroup(r), false, memberBlockReason),
            actionButton("remove-from-group", "access.removeFromGroup", () => removeFromGroup(r), false, memberBlockReason),
          );
        }
        // a trava de verdade é do app ao rodar; aqui o botão já diz por quê
        box.append(actionButton("drop-user", "access.dropUser", () => dropUsers([r]), true, (id) => blockReason(id, "access.write") ?? (r.own ? t("access.dropOwn") : null)));
      } else {
        box.append(
          actionButton("add-member", "access.addMember", () => addMember(r), false, memberBlockReason),
          actionButton("remove-member", "access.removeMember", () => removeMember(r), false, memberBlockReason),
          actionButton("drop-group", "access.dropGroup", () => dropGroup(r), true),
        );
      }
    }
    const matrix = createAccessMatrix(client, {
      connection: deps.connection(deps.connectionId()) as ConnectionRecord,
      askPassword: deps.askPassword,
      subject: r,
      engine: current?.engine ?? "postgresql",
      ...(deps.inspect ? { inspect: deps.inspect } : {}),
      onChange: () => void view.refresh(),
    });
    void matrix.refresh();
    const seen = r.kind === "user" ? activity.get(r.name) : undefined;
    const limits = seen ? usage.limits(seen, r.host) : null;
    return { kind: r.kind === "user" ? "access-user" : "access-group", title: accessLabel(r), fields, findings: [], hideFindings: true, actions: el("div", "access-inspect", box, matrix.root, ...(limits ? [limits] : [])) };
  }

  // --- grades ------------------------------------------------------------------------------------

  const grids: { users?: DataGrid<AccessRow>; groups?: DataGrid<AccessRole> } = {};

  function columns(kind: "user" | "group"): GridColumn<AccessRow>[] {
    const name: GridColumn<AccessRow> = {
      key: "name",
      label: "access.col.name",
      value: (r) => accessLabel(r),
      render: (r) => el("span", "users-name", accessLabel(r)),
    };
    const state: GridColumn<AccessRow> = {
      key: "state",
      label: "access.col.state",
      value: (r) => stateText(r),
      render: (r) => el("span", `users-state ${r.unregistered ? "users-state-unknown" : r.inactive ? "users-state-inactive" : "users-state-active"}`, stateText(r)),
    };
    if (kind === "group") {
      return [
        name,
        { key: "members", label: "access.col.members", numeric: true, value: (r) => r.members.length, render: (r) => String(r.members.length) },
        { key: "list", label: "access.col.memberList", value: (r) => r.members.join(", "), render: (r) => r.members.join(", ") || "—" },
      ];
    }
    const seen = (r: AccessRow): UserActivity | undefined => activity.get(r.name);
    const count = (key: "interactions" | "connections" | "databases", label: MessageKey): GridColumn<AccessRow> => ({
      key,
      label,
      numeric: true,
      value: (r) => seen(r)?.[key] ?? null,
      render: (r) => {
        const n = seen(r)?.[key];
        return typeof n === "number" ? formatNumber(n) : "—";
      },
    });
    return [
      name,
      state,
      {
        key: "usage",
        label: "access.col.activity",
        value: usageText,
        render: (r) => {
          const act = seen(r);
          return act ? el("span", `users-state users-state-${act.state}`, usageText(r)) : "—";
        },
      },
      {
        key: "last",
        label: "users.col.last",
        value: (r) => seen(r)?.last_active_at ?? null,
        render: (r) => {
          const act = seen(r);
          return act ? el("span", "users-last", usage.lastText(act)) : "—";
        },
      },
      { key: "groups", label: "access.col.groups", value: (r) => r.groups.join(", "), render: (r) => r.groups.join(", ") || "—" },
      { key: "password", label: "access.col.password", value: (r) => r.password.expires_at, render: (r) => (r.unregistered ? "—" : el("span", "users-last", passwordText(r))) },
      count("interactions", "users.col.interactions"),
      { key: "aborted", label: "users.col.aborted", numeric: true, value: (r) => usage.aborted(r.name), render: (r) => String(usage.aborted(r.name) || "—") },
      ...(mysql()
        ? [count("connections", "users.col.connections"), { key: "from", label: "users.col.from", value: (r) => seen(r)?.hosts?.join(", ") ?? "", render: (r) => seen(r)?.hosts?.join(", ") || "—" } satisfies GridColumn<AccessRow>]
        : [count("databases", "users.col.databases")]),
      { key: "select", label: "clients.col.select", pinned: true, noExport: true, value: (r) => (marked.has(accessKey(r)) ? 1 : 0), render: markCell, header: markAllHeader },
    ];
  }

  function makeGrid(kind: "user" | "group"): DataGrid<AccessRow> {
    return createDataGrid<AccessRow>({
      id: `access-${kind}s`,
      // Exportar na barra da grade, com módulo e tabela no arquivo
      exportOrigin: () => ({ module: diagnosticsModule("users"), table: t(kind === "user" ? "tableExport.tables.accessUsers" : "tableExport.tables.accessGroups") }),
      exportClient: client,
      columns: columns(kind),
      // origem, conexões e bancos ficam no seletor de colunas, para a grade caber com a Inspeção
      ...(kind === "user" ? { defaultHidden: ["connections", "from", "databases"] } : {}),
      rowKey: accessKey,
      rowAttrs: (r) => ({ name: r.name, kind: r.kind, ...(r.inactive ? { inactive: "true" } : {}) }),
      tableClass: "users-table access-table",
      tableAttrs: { kind },
      rowSignature: (r) => JSON.stringify([r, activity.get(r.name) ?? null, usage.aborted(r.name)]),
      onSelect(row) {
        if (row) deps.inspect?.(() => roleItem(row));
        else deps.inspect?.(null);
      },
    });
  }

  /** Nomes vistos no uso que não estão entre as contas lidas: sem eles a tela perderia esse uso. */
  function unregistered(): AccessRow[] {
    if (!current) return [];
    const known = new Set([...current.users, ...current.groups].map((r) => r.name));
    return usage
      .users()
      .filter((u) => u.registered !== true && !known.has(u.user))
      .map((u) => ({
        name: u.user,
        host: "",
        kind: "user",
        can_login: false,
        inactive: false,
        superuser: false,
        // o agendador de eventos do MySQL aparece no uso, mas não é uma conta de ninguém
        system: u.user === "event_scheduler",
        password: { state: "no_expiry", expires_at: null },
        groups: [],
        members: [],
        unregistered: true,
        accountUnread: u.registered === null,
      }));
  }

  /** Uma linha com o resumo do uso; aberta, diz de onde vêm os números e o que falta ligar. */
  const about = el("details", "access-about");
  function renderAbout(): void {
    // conta as mesmas linhas da grade: o uso traz também grupos e contas do sistema
    const users = [...(current?.users ?? []), ...unregistered()].filter((r) => activity.has(r.name) && (showSystem || !r.system));
    const info = usage.about();
    const count = (state: string): string => String(users.filter((r) => activity.get(r.name)?.state === state).length);
    const summary = users.length
      ? t("access.usageSummary", { active: count("active"), idle: count("idle"), inactive: count("inactive"), unknown: count("unknown") })
      : t("access.about");
    about.replaceChildren(
      el("summary", undefined, summary, ...(info.warnings.length ? [el("span", "access-about-warning", t("access.usageWarnings", { n: String(info.warnings.length) }))] : [])),
      el("p", "muted", t("access.intro")),
      ...(users.length ? [el("p", "muted", t("users.intro")), ...info.warnings, ...(info.facts ? [el("p", "muted", info.facts)] : [])] : []),
    );
  }

  const matches = (r: AccessRole): boolean => {
    const needle = search.trim().toLowerCase();
    if (r.system && !showSystem) return false;
    return needle === "" || accessLabel(r).toLowerCase().includes(needle);
  };

  /** Troca a subaba e fecha a Inspeção do item da outra. */
  function switchTab(next: Tab): void {
    if (next === tab) return;
    tab = next;
    grids.users?.select(null);
    grids.groups?.select(null);
    deps.inspect?.(null);
    render();
  }

  function render(): void {
    if (!current) return;
    // antes de mover qualquer nó: tirar o filtro da página faz o botão clicado perder o foco
    const focused = document.activeElement;
    const chipFocus = focused instanceof HTMLElement && stateGroup.contains(focused) ? focused : null;
    renderAbout();
    updateFilters();
    const parts: HTMLElement[] = [about];
    for (const w of current.warnings) {
      // sem permissão para ler nada: a mensagem de "não lê as contas" abaixo já diz tudo
      if (w.code === "permission_denied" && !current.readable) continue;
      const warning = el("p", "rules-warning users-warning", t(`access.warning.${w.code}` as MessageKey));
      warning.dataset.warning = w.code;
      parts.push(warning);
    }
    if (!current.readable) parts.push(el("p", "rules-warning users-warning", t("access.unreadable")));
    const usageError = usage.error();
    if (usageError) {
      const detail = el("div");
      renderError(detail, usageError);
      const note = el("div", "users-warning", el("p", "rules-warning", t("access.usageError")), detail);
      note.dataset.warning = "usage_error";
      parts.push(note);
    }
    const groupsOn = current.groups_available;
    if (!groupsOn) {
      if (current.warnings.some((w) => w.code === "groups_unavailable")) {
        // MySQL 5.7 (ou MariaDB): o servidor não tem roles, então grupos não existem
        parts.push(el("p", "rules-warning access-no-groups", t("access.noGroups")));
      }
      if (tab === "groups") tab = "users";
    }
    // o que era a parte de baixo da aba Usuários; cada uma só existe se deu para ler
    const extras = { aborted: usage.abortedSection(), objects: usage.objectsSection() };
    if ((tab === "aborted" || tab === "objects") && !extras[tab]) tab = "users";
    const found = [...current.users, ...unregistered()].filter((r) => matches(r) && passes(r));
    updateStateChips(found);
    const shown = { users: found.filter((r) => states.length === 0 || states.some((s) => inState(r, s))), groups: groupsOn ? current.groups.filter(matches) : [] };
    const tabButton = (value: Tab): HTMLButtonElement => {
      const label =
        value === "users" || value === "groups"
          ? t(value === "users" ? "access.usersTitle" : "access.groupsTitle", { n: String(shown[value].length) })
          : t(value === "aborted" ? "access.abortedTab" : "access.objectsTab");
      const button = el("button", "diag-tab", label);
      button.type = "button";
      button.setAttribute("role", "tab");
      button.dataset.tab = value;
      button.setAttribute("aria-selected", String(tab === value));
      if (value === "groups" && !groupsOn) {
        button.disabled = true;
        button.title = t("access.noGroups");
      }
      button.addEventListener("click", () => switchTab(value));
      return button;
    };
    const tabs = el("div", "diag-tabs access-tabs", tabButton("users"), tabButton("groups"), ...(["aborted", "objects"] as const).filter((x) => extras[x]).map(tabButton));
    const tabsKeys = setupTabs(tabs, t("access.subtabs"));
    // o filtro de estado vale só para usuários: grupo não tem estado
    parts.push(el("div", "access-bar", tabs, ...(tab === "users" ? [stateGroup] : [])));
    for (const node of [usageSelect, groupSelect, passwordSelect]) node.disabled = tab !== "users";
    filterRow.hidden = tab === "aborted" || tab === "objects";
    let panel: HTMLElement;
    if (tab === "users" || tab === "groups") {
      const grid = (tab === "users" ? (grids.users ??= makeGrid("user")) : (grids.groups ??= makeGrid("group")));
      grid.setRows(shown[tab]);
      panel = el("div", "ti-table-wrap", grid.root);
    } else panel = extras[tab] as HTMLElement;
    const selectedTab = tabs.querySelector<HTMLButtonElement>(`[data-tab="${tab}"]`);
    if (selectedTab) tabsKeys.linkPanel(selectedTab, panel);
    parts.push(panel, bulkBar);
    syncMarks();
    // a lista é refeita a cada troca: quem trocou pelo teclado continua na aba
    const hadFocus = body.querySelector(".access-tabs")?.contains(focused) ?? false;
    body.replaceChildren(...parts);
    if (hadFocus) selectedTab?.focus();
    chipFocus?.focus();
    readAt.textContent = t("tablesIndexes.readAt", { time: formatDateTime(new Date().toISOString()) });
    body.hidden = false;
    syncEnabled();
  }

  async function call(command: "access.roles") {
    const id = deps.connectionId();
    const saved = typed.get(id);
    const params = { id, ...(saved ? { password: saved } : {}) };
    let res = await client.call(command, params as never);
    if (!res.ok && res.error.code === "password_required") {
      const record = deps.connection(id);
      const password = record ? await deps.askPassword(record) : null;
      if (password === null) return null;
      typed.set(id, password);
      res = await client.call(command, { ...params, password } as never);
    }
    return res;
  }

  const view: AccessView = {
    root,
    result: () => current,
    reset() {
      current = null;
      activity = new Map();
      usage.reset();
      body.hidden = true;
      status.hidden = true;
      readAt.textContent = "";
      grids.users = undefined;
      grids.groups = undefined;
      marked.clear();
      deps.inspect?.(null);
      syncEnabled();
    },
    async refresh() {
      syncEnabled();
      if (!hasConnection()) return null;
      refreshButton.disabled = true;
      status.hidden = true;
      const res = await call("access.roles");
      let result: AccessRolesResult | null = null;
      if (res && !res.ok) renderError(status, res.error);
      else if (res) result = res.result as AccessRolesResult;
      if (result) {
        // o uso é outra leitura; se ela falhar, as colunas de uso mostram "—"
        await usage.refresh();
        activity = new Map(usage.users().map((u) => [u.user, u]));
        current = result;
        render();
      }
      syncEnabled();
      return result;
    },
  };
  view.refresh = withLoadingArea(loading, view.refresh, () => t("access.loadingStep"));
  return view;
}
