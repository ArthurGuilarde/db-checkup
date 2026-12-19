import { Plus, RefreshCw } from "lucide";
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
import { historyButton } from "./users";
import type { InspectionItem } from "../components/inspection";
import { runIntervention } from "../components/intervention";
import { createLoadingArea, withLoadingArea } from "../components/loading";
import { bind, bindText, t, type MessageKey } from "../i18n";
import { renderError } from "./connections";
import { formatDateTime } from "./tables-indexes";
import { blockReason, gateControl } from "../components/privileges";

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
  // Subaba escolhida: vale por conexão porque a tela é criada uma vez por conexão
  let tab: "users" | "groups" = "users";
  const typed = new Map<number, string>();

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

  const status = el("div", "conn-status");
  status.hidden = true;
  const notice = bindText(el("p", "muted access-disabled"), "access.noConnection");
  const body = el("div", "ti-body access-body");
  body.hidden = true;
  const loading = createLoadingArea({ timeoutMs: 120_000, onRetry: () => void view.refresh() });
  loading.content.append(body);
  const root = el(
    "div",
    "users-view access-view",
    el("div", "ti-header", refreshButton, createUserButton, createGroupButton, readAt, el("span", "spacer"), systemToggle, searchInput),
    bindText(el("p", "muted lock-intro"), "access.intro"),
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
        [{ name: "group", label: t("access.field.group"), options: groups.map((g) => ({ value: g.name, label: g.name })) }],
        "access.next",
        t("access.addAfterCreate"),
      );
      if (picked) {
        const member: AccessRole = { ...(groups[0] as AccessRole), name: values.name as string, host: mysql() ? (values.host as string) : "" };
        await run(iv("group.add_member"), { group: picked.group as string, ...account(member, "user") });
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

  async function setExpiry(r: AccessRole): Promise<void> {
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
    if (!values) return;
    const params: InterventionParams = mysql()
      ? { ...account(r, "role"), days: Number(values.days) }
      : { ...account(r, "role"), valid_until: values.valid_until as string };
    await run(iv("user.password_expiry_set"), params);
  }

  const clearExpiry = (r: AccessRole): Promise<boolean> => run(iv("user.password_expiry_clear"), account(r, "role"));

  async function addToGroup(user: AccessRole): Promise<void> {
    const options = (current?.groups ?? []).filter((g) => !user.groups.some((x) => groupName(x) === g.name)).map((g) => ({ value: g.name, label: g.name }));
    if (!options.length) return void (await openDialog({ title: t("access.addToGroup"), body: t("access.noGroupToAdd"), confirm: "access.ok" }));
    const values = await askFields(
      t("access.addToGroup"),
      [
        { name: "group", label: t("access.field.group"), options },
        ...(mysql() ? [{ name: "default", label: t("access.field.setDefault"), type: "checkbox" as const }] : []),
      ],
      "access.next",
    );
    if (!values) return;
    const id = mysql() && values.default === "1" ? iv("group.add_member_default") : iv("group.add_member");
    await run(id, { group: values.group as string, ...account(user, "user") });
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
    const values = await askFields(t("access.addMember"), [{ name: "user", label: t("access.field.user"), options }], "access.next");
    const user = current?.users.find((u) => accessKey(u) === values?.user);
    if (user) await run(iv("group.add_member"), { group: group.name, ...account(user, "user") });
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

  // --- Inspeção ----------------------------------------------------------------------------------

  function actionButton(action: string, label: MessageKey, handler: () => unknown, danger = false): HTMLButtonElement {
    const button = el("button", danger ? "btn btn-small btn-danger" : "btn btn-small", t(label));
    button.type = "button";
    button.dataset.action = action;
    button.disabled = !hasConnection();
    gateControl(button, deps.connectionId, (id) => blockReason(id, "access.write"));
    button.addEventListener("click", () => void handler());
    return button;
  }

  function passwordText(r: AccessRole): string {
    if (r.password.state === "no_expiry") return t("access.password.no_expiry");
    const when = r.password.expires_at ? formatDateTime(r.password.expires_at) : "";
    return t(`access.password.${r.password.state}` as MessageKey, { time: when });
  }

  function stateText(r: AccessRole): string {
    const parts: string[] = [];
    if (r.kind === "user") parts.push(t(r.inactive ? "access.state.inactive" : "access.state.active"));
    if (r.kind === "user" && !r.can_login && !r.inactive) parts.push(t("access.state.nologin"));
    if (r.superuser) parts.push(t("access.state.superuser"));
    if (r.system) parts.push(t("access.state.system"));
    return parts.join(" · ") || "—";
  }

  function roleItem(r: AccessRole): InspectionItem {
    const list = (items: string[]): string => (items.length ? items.join(", ") : t("access.none"));
    const fields: InspectionItem["fields"] = [{ label: t("access.col.state"), value: stateText(r) }];
    if (r.kind === "user") {
      fields.push(
        { label: t("access.col.groups"), value: list(r.groups) },
        { label: t("access.col.password"), value: passwordText(r) },
      );
      const act = activity.get(r.name);
      fields.push({ label: t("access.col.activity"), value: act ? t(`users.state.${act.state}` as MessageKey) : "—" });
    } else {
      fields.push({ label: t("access.col.members"), value: list(r.members) });
    }
    const box = el("div", "access-actions");
    box.dataset.kind = r.kind;
    // O histórico vale também para usuário de sistema ou superusuário (só leitura)
    const history = r.kind === "user" ? historyButton(r.name, deps.openHistory) : null;
    if (history) box.append(history);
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
            actionButton("add-to-group", "access.addToGroup", () => addToGroup(r)),
            actionButton("remove-from-group", "access.removeFromGroup", () => removeFromGroup(r)),
          );
        }
      } else {
        box.append(
          actionButton("add-member", "access.addMember", () => addMember(r)),
          actionButton("remove-member", "access.removeMember", () => removeMember(r)),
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
    return { kind: r.kind === "user" ? "access-user" : "access-group", title: accessLabel(r), fields, findings: [], hideFindings: true, actions: el("div", "access-inspect", box, matrix.root) };
  }

  // --- grades ------------------------------------------------------------------------------------

  const grids: { users?: DataGrid<AccessRole>; groups?: DataGrid<AccessRole> } = {};

  function columns(kind: "user" | "group"): GridColumn<AccessRole>[] {
    const name: GridColumn<AccessRole> = {
      key: "name",
      label: "access.col.name",
      value: (r) => accessLabel(r),
      render: (r) => el("span", "users-name", accessLabel(r)),
    };
    const state: GridColumn<AccessRole> = {
      key: "state",
      label: "access.col.state",
      value: (r) => stateText(r),
      render: (r) => el("span", `users-state ${r.inactive ? "users-state-inactive" : "users-state-active"}`, stateText(r)),
    };
    if (kind === "group") {
      return [
        name,
        { key: "members", label: "access.col.members", numeric: true, value: (r) => r.members.length, render: (r) => String(r.members.length) },
        { key: "list", label: "access.col.memberList", value: (r) => r.members.join(", "), render: (r) => r.members.join(", ") || "—" },
      ];
    }
    return [
      name,
      state,
      { key: "groups", label: "access.col.groups", value: (r) => r.groups.join(", "), render: (r) => r.groups.join(", ") || "—" },
      { key: "password", label: "access.col.password", value: (r) => r.password.expires_at, render: (r) => passwordText(r) },
    ];
  }

  function makeGrid(kind: "user" | "group"): DataGrid<AccessRole> {
    return createDataGrid<AccessRole>({
      id: `access-${kind}s`,
      // Exportar na barra da grade, com módulo e tabela no arquivo
      exportOrigin: () => ({ module: diagnosticsModule("access"), table: t(kind === "user" ? "tableExport.tables.accessUsers" : "tableExport.tables.accessGroups") }),
      exportClient: client,
      columns: columns(kind),
      rowKey: accessKey,
      rowAttrs: (r) => ({ name: r.name, kind: r.kind, ...(r.inactive ? { inactive: "true" } : {}) }),
      tableClass: "users-table access-table",
      tableAttrs: { kind },
      rowSignature: (r) => JSON.stringify([r, activity.get(r.name)?.state ?? null]),
      onSelect(row) {
        if (row) deps.inspect?.(() => roleItem(row));
        else deps.inspect?.(null);
      },
    });
  }

  const matches = (r: AccessRole): boolean => {
    const needle = search.trim().toLowerCase();
    if (r.system && !showSystem) return false;
    return needle === "" || accessLabel(r).toLowerCase().includes(needle);
  };

  /** Troca a subaba e fecha a Inspeção do item da outra. */
  function switchTab(next: "users" | "groups"): void {
    if (next === tab) return;
    tab = next;
    grids.users?.select(null);
    grids.groups?.select(null);
    deps.inspect?.(null);
    render();
  }

  function render(): void {
    if (!current) return;
    const parts: HTMLElement[] = [];
    for (const w of current.warnings) {
      // sem permissão para ler nada: a mensagem de "não lê as contas" abaixo já diz tudo
      if (w.code === "permission_denied" && !current.readable) continue;
      const warning = el("p", "rules-warning users-warning", t(`access.warning.${w.code}` as MessageKey));
      warning.dataset.warning = w.code;
      parts.push(warning);
    }
    if (!current.readable) parts.push(el("p", "rules-warning users-warning", t("access.unreadable")));
    const groupsOn = current.groups_available;
    if (!groupsOn) {
      if (current.warnings.some((w) => w.code === "groups_unavailable")) {
        // MySQL 5.7 (ou MariaDB): o servidor não tem roles, então grupos não existem
        parts.push(el("p", "rules-warning access-no-groups", t("access.noGroups")));
      }
      tab = "users";
    }
    const shown = { users: current.users.filter(matches), groups: groupsOn ? current.groups.filter(matches) : [] };
    const tabButton = (value: "users" | "groups"): HTMLButtonElement => {
      const button = el("button", "diag-tab", t(value === "users" ? "access.usersTitle" : "access.groupsTitle", { n: String(shown[value].length) }));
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
    const tabs = el("div", "diag-tabs access-tabs", tabButton("users"), tabButton("groups"));
    const tabsKeys = setupTabs(tabs, t("access.subtabs"));
    parts.push(tabs);
    const grid = (tab === "users" ? (grids.users ??= makeGrid("user")) : (grids.groups ??= makeGrid("group")));
    grid.setRows(shown[tab]);
    const panel = el("div", "ti-table-wrap", grid.root);
    const selectedTab = tabs.querySelector<HTMLButtonElement>(`[data-tab="${tab}"]`);
    if (selectedTab) tabsKeys.linkPanel(selectedTab, panel);
    parts.push(panel);
    // A lista é refeita a cada troca: quem trocou pelo teclado continua na aba
    const hadFocus = body.querySelector(".access-tabs")?.contains(document.activeElement) ?? false;
    body.replaceChildren(...parts);
    if (hadFocus) selectedTab?.focus();
    readAt.textContent = t("tablesIndexes.readAt", { time: formatDateTime(new Date().toISOString()) });
    body.hidden = false;
    syncEnabled();
  }

  async function call<K extends "access.roles" | "users.list">(command: K) {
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
      body.hidden = true;
      status.hidden = true;
      readAt.textContent = "";
      grids.users = undefined;
      grids.groups = undefined;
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
        // a atividade vem da aba Usuários; se ela falhar, a Inspeção só mostra "—"
        const act = await call("users.list");
        activity = new Map(act?.ok ? (act.result as { users: { users: UserActivity[] } }).users.users.map((u) => [u.user, u]) : []);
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
