import { CircleCheck, Database, Pencil, Plug, Plus, RefreshCw, ShieldCheck, ShieldOff, Trash2, Unplug } from "lucide";
import type { BridgeClient, BridgeError } from "../bridge/client";
import type {
  ConnectionForm,
  ConnectionRecord,
  Engine,
  RulesSelection,
  ServerVersion,
} from "../bridge/commands";
import { ConnectionErrorCode } from "../bridge/commands";
import { openDialog } from "../components/dialog";
import { el } from "../components/dom";
import { icon } from "../components/icons";
import { DB_NAVS, type Layout } from "../components/layout";
import { fillTemplate, techName } from "../components/tech";
import { onConnectionLost } from "../components/live";
import { createPrivilegeTable } from "../components/privilege-table";
import { checkPrivileges, localized, onPrivilegesChange, privilegeState, setPrivilegeState } from "../components/privileges";
import { showToast } from "../components/toast";
import { bind, bindAttr, bindText, t, type MessageKey } from "../i18n";

/** Nomes dos bancos: nomes de produto, iguais em todos os idiomas. */
export const ENGINE_LABELS: Record<Engine, string> = { postgresql: "PostgreSQL", mysql: "MySQL" };
export const DEFAULT_PORTS: Record<Engine, number> = { postgresql: 5432, mysql: 3306 };

export interface ConnectionsDeps {
  confirmDelete: (record: ConnectionRecord) => Promise<boolean>;
  confirmSafeModeOff: (record: ConnectionRecord) => Promise<boolean>;
  askPassword: (record: ConnectionRecord) => Promise<string | null>;
  /** Chamado quando Conectar dá certo pelo botão dos detalhes: o app leva ao diagnóstico. */
  onOpened?: (id: number) => void;
}

/** Pede a senha de uma conexão que não tem senha no cofre (ela não é gravada). */
export async function askPasswordDialog(record: ConnectionRecord): Promise<string | null> {
  const value = await openDialog({
    title: t("connections.password.title", { name: record.name }),
    body: t("connections.password.body"),
    confirm: "connections.password.confirm",
    cancel: "connections.password.cancel",
    input: "password",
  });
  return typeof value === "string" ? value : null;
}

const defaultDeps: ConnectionsDeps = {
  confirmDelete: async (record) =>
    (await openDialog({
      title: t("connections.delete.title", { name: record.name }),
      body: t("connections.delete.body"),
      confirm: "connections.delete.confirm",
      cancel: "connections.delete.cancel",
      danger: true,
    })) === true,
  confirmSafeModeOff: async (record) =>
    (await openDialog({
      title: t("connections.safeMode.confirmTitle", { name: record.name }),
      body: t("connections.safeMode.confirmBody"),
      confirm: "connections.safeMode.confirm",
      cancel: "connections.safeMode.cancel",
      danger: true,
    })) === true,
  askPassword: (record) => askPasswordDialog(record),
};

export interface OpenedConnection {
  version: ServerVersion;
  rules: RulesSelection;
}

export interface ConnectionsScreen {
  /** Lista na barra lateral. */
  list: HTMLElement;
  refresh(): Promise<void>;
  showWelcome(): void;
  showForm(record?: ConnectionRecord): void;
  showDetail(id: number): void;
  open(id: number): Promise<OpenedConnection | null>;
  /** Desliga a conexão no app (para a amostragem de clientes). */
  close(id: number): Promise<boolean>;
  remove(id: number): Promise<boolean>;
  setSafeMode(id: number, enabled: boolean): Promise<boolean>;
  records(): ConnectionRecord[];
  /** Conexões ligadas nesta sessão do app (Conectar deu certo). */
  isOpen(id: number): boolean;
  /** O banco derrubou a conexão: desliga na interface e avisa. */
  markLost(id: number): void;
}

type ErrorCodeKey = (typeof ConnectionErrorCode)[number];

function isKnownCode(code: string): code is ErrorCodeKey {
  return (ConnectionErrorCode as readonly string[]).includes(code);
}

/** Pacote de regras da versão detectada, com aviso quando não é a versão exata. */
export function renderRules(rules: RulesSelection): HTMLElement {
  const node = el("span", rules.status === "exact" ? "rules-ok" : "rules-warning");
  node.dataset.rulesStatus = rules.status;
  bind(node, (target) => {
    const values: Record<string, Node> = {
      package: techName(rules.package),
      version: techName(rules.package_version ?? "—"),
      date: document.createTextNode(rules.released_at ?? "—"),
      detected: techName(rules.detected),
      target: techName(rules.target ?? "—"),
    };
    const key: MessageKey =
      rules.status === "exact"
        ? "connections.detail.rulesExact"
        : rules.status === "nearest"
          ? rules.product === "mariadb"
            ? "connections.detail.rulesMariadb"
            : "connections.detail.rulesNearest"
          : rules.status === "unsupported"
            ? "connections.detail.rulesUnsupported"
            : "connections.detail.rulesUnavailable";
    target.replaceChildren(fillTemplate(t(key), values));
  });
  return node;
}

/** Mensagem do erro no idioma da tela, com o detalhe técnico do driver quando houver. */
export function renderError(target: HTMLElement, error: BridgeError): void {
  target.className = "conn-status conn-status-error";
  target.hidden = false;
  const detail = typeof error.details?.detail === "string" ? error.details.detail : "";
  bind(target, (node) => {
    const message = isKnownCode(error.code)
      ? t(`connections.error.${error.code}` as MessageKey)
      : error.message;
    const children: (Node | string)[] = [el("p", undefined, message)];
    if (detail) {
      children.push(
        el("p", "conn-tech", el("span", undefined, `${t("connections.error.technical")}: `), techName(detail)),
      );
    }
    node.replaceChildren(...children);
  });
}

function field(label: MessageKey, control: HTMLElement, name: string): HTMLLabelElement {
  const wrapper = el("label", "field", bindText(el("span", "field-label"), label), control);
  wrapper.dataset.field = name;
  return wrapper;
}

function input(name: string, type = "text"): HTMLInputElement {
  const node = el("input", "field-input");
  node.name = name;
  node.type = type;
  node.autocomplete = "off";
  node.spellcheck = false;
  return node;
}

function button(label: MessageKey, className: string, iconNode?: Parameters<typeof icon>[0]): HTMLButtonElement {
  const node = el("button", className, ...(iconNode ? [icon(iconNode)] : []), bindText(el("span"), label));
  node.type = "button";
  return node;
}

/** Tela de conexões: lista na barra lateral, formulário e detalhes na área central. */
/**
 * Selo curto de cada conexão no menu recolhido: iniciais das palavras do nome e, se duas
 * conexões ficarem com o mesmo selo, mais letras e por fim um número, para nunca ficarem iguais.
 */
export function shortLabels(items: { id: number; name: string }[]): Map<number, string> {
  const words = (name: string): string[] => name.trim().split(/[\s_\-./]+/).filter(Boolean);
  const candidates = (name: string): string[] => {
    const parts = words(name);
    const letters = name.replace(/[^\p{L}\p{N}]/gu, "");
    const out = [
      parts.length > 1 ? parts.map((w) => w[0] ?? "").join("").slice(0, 2) : letters.slice(0, 2),
      letters.slice(0, 2),
      parts.map((w) => w[0] ?? "").join("").slice(0, 3),
      letters.slice(0, 3),
      letters.slice(0, 4),
    ];
    return out.map((c) => c.toUpperCase()).filter((c) => c.length > 0);
  };
  const taken = new Set<string>();
  const result = new Map<number, string>();
  for (const item of items) {
    const options = candidates(item.name);
    let label = options.find((c) => !taken.has(c)) ?? options[0] ?? "?";
    for (let n = 2; taken.has(label); n += 1) label = `${(options[0] ?? "?").slice(0, 1)}${n}`;
    taken.add(label);
    result.set(item.id, label);
  }
  return result;
}

export function createConnectionsScreen(
  layout: Layout,
  client: BridgeClient,
  deps: Partial<ConnectionsDeps> = {},
): ConnectionsScreen {
  const { confirmDelete, confirmSafeModeOff, askPassword, onOpened } = { ...defaultDeps, ...deps };
  let records: ConnectionRecord[] = [];
  let vaultAvailable = true;
  let selected: number | null = null;
  const opened = new Map<number, OpenedConnection>();
  // Conexões que caíram: o botão da conexão passa a dizer Reconectar
  const lost = new Set<number>();
  const welcome = layout.main.firstElementChild;

  const items = el("ul", "conn-list");
  const emptyHint = bindText(el("p", "conn-empty"), "connections.empty");
  const list = el(
    "section",
    "sidebar-section conn-section",
    bindText(el("h2", "sidebar-title"), "connections.title"),
    layout.connectionsNav,
    items,
    emptyHint,
  );
  layout.sidebar.prepend(list);
  // a conexão ativa mudou (aqui ou numa lista de uma tela): o destaque acompanha
  layout.active.subscribe(() => paintList());
  // qualquer aba que receba connection_lost desliga a conexão aqui
  onConnectionLost((id) => screen.markLost(id));

  function versionLabel(record: ConnectionRecord): HTMLElement {
    const span = el("span", "conn-version");
    if (record.server_version) span.textContent = record.server_version;
    else bindText(span, "connections.notChecked");
    return span;
  }

  /** Atualiza o que a conexão ativa sabe das salvas; o desenho da lista vem do aviso dela. */
  function renderList(): void {
    layout.active.setConnected([...opened.keys()]);
    layout.setDbNavEnabled(layout.active.isConnected());
    layout.active.describe(records);
  }

  /** Sem conexão ativa ligada, uma tela que lê banco não pode ficar aberta: volta para a conexão. */
  function leaveDbScreen(): void {
    if (layout.active.isConnected() || !DB_NAVS.includes(layout.getActiveNav())) return;
    layout.setActiveNav("connections");
    layout.setPanelContent(null);
    const id = layout.active.id();
    if (id !== null) screen.showDetail(id);
    else screen.showWelcome();
  }

  /** Clicar na conexão salva: liga (senha do cofre; pede só se não houver) e torna ativa. */
  async function activate(id: number): Promise<void> {
    // clicar de novo na conexão que já é a ativa abre o cartão dela (Desconectar, Editar), de qualquer tela
    if (id === layout.active.id() && opened.has(id)) {
      if (layout.getActiveNav() !== "connections") {
        layout.setActiveNav("connections");
        layout.setPanelContent(null);
      }
      screen.showDetail(id);
      return;
    }
    if (!opened.has(id)) {
      const record = find(id);
      const info = await openWithStatus(id, undefined, (error) =>
        showToast(t("connections.openFailed", { name: record?.name ?? "", message: error.message }), {
          kind: "error",
          durationMs: 8000,
        }),
      );
      if (!info) lost.add(id);
      else lost.delete(id);
    }
    layout.active.set(id);
    if (layout.getActiveNav() === "connections") screen.showDetail(id);
    else leaveDbScreen();
  }

  function paintList(): void {
    emptyHint.hidden = records.length > 0;
    const shorts = shortLabels(records.map((r) => ({ id: r.id, name: r.name })));
    items.replaceChildren(
      ...records.map((record) => {
        const engineBadge = el("span", `engine-badge engine-${record.engine}`, ENGINE_LABELS[record.engine]);
        // Menu recolhido: selo de tamanho fixo com o ícone do banco e as iniciais do nome
        const tile = el(
          "span",
          `conn-tile engine-${record.engine}`,
          icon(Database),
          el("span", "conn-tile-text", shorts.get(record.id) ?? record.name.slice(0, 2).toUpperCase()),
        );
        const item = el(
          "button",
          "conn-item",
          engineBadge,
          tile,
          el("span", "conn-name", record.name),
          versionLabel(record),
        );
        if (opened.has(record.id)) {
          const live = el("span", "conn-live");
          live.dataset.live = "true";
          bindAttr(live, "title", "connections.connectedBadge");
          bindAttr(live, "aria-label", "connections.connectedBadge");
          item.append(live);
        }
        if (!record.safe_mode) {
          const badge = el("span", "safe-off-badge", icon(ShieldOff));
          bindAttr(badge, "title", "connections.safeMode.offBadge");
          bindAttr(badge, "aria-label", "connections.safeMode.offBadge");
          item.append(badge);
        }
        item.type = "button";
        // Menu recolhido: só o selo fica; nome, banco, versão e estado vêm da dica
        const hint = t("connections.itemHint", {
          name: record.name,
          engine: ENGINE_LABELS[record.engine],
          version: record.server_version ?? t("connections.notChecked"),
          state: t(opened.has(record.id) ? "connections.itemOn" : "connections.itemOff"),
        });
        item.title = hint;
        item.setAttribute("aria-label", hint);
        item.dataset.id = String(record.id);
        // o destaque é da conexão ativa global (a que todas as telas usam)
        if (record.id === layout.active.id()) {
          item.setAttribute("aria-current", "true");
          item.dataset.active = "true";
        }
        item.addEventListener("click", () => void activate(record.id));
        return el("li", undefined, item);
      }),
    );
  }

  let shown: Node | null = null;
  function show(view: Node): void {
    shown = view;
    layout.main.replaceChildren(view);
  }

  function find(id: number): ConnectionRecord | undefined {
    return records.find((r) => r.id === id);
  }

  function upsert(record: ConnectionRecord): void {
    const index = records.findIndex((r) => r.id === record.id);
    if (index >= 0) records[index] = record;
    else records.push(record);
    records.sort((a, b) => a.name.localeCompare(b.name, undefined, { sensitivity: "base" }));
    renderList();
  }

  function buildForm(record?: ConnectionRecord): HTMLElement {
    const name = input("name");
    bindAttr(name, "placeholder", "connections.form.namePlaceholder");
    const engine = el("select", "field-input");
    engine.name = "engine";
    for (const value of Object.keys(ENGINE_LABELS) as Engine[]) {
      const option = el("option", undefined, ENGINE_LABELS[value]);
      option.value = value;
      engine.append(option);
    }
    const host = input("host");
    const port = input("port", "number");
    port.min = "1";
    port.max = "65535";
    const username = input("username");
    const database = input("database");
    const databaseHint = el("p", "field-hint");
    databaseHint.dataset.hint = "database";
    const password = input("password", "password");
    if (record?.password_saved) bindAttr(password, "placeholder", "connections.form.passwordKeep");
    const savePassword = el("input");
    savePassword.type = "checkbox";
    savePassword.name = "save_password";
    const vaultHint = bindText(el("p", "field-hint"), "connections.form.vaultUnavailable");
    vaultHint.hidden = vaultAvailable;
    savePassword.checked = vaultAvailable && (record ? record.password_saved : true);
    savePassword.disabled = !vaultAvailable;

    const portPlaceholder = (): void => {
      port.placeholder = t("connections.form.portPlaceholder", {
        port: String(DEFAULT_PORTS[engine.value as Engine]),
      });
    };
    bind(port, portPlaceholder);
    engine.addEventListener("change", portPlaceholder);
    // no PostgreSQL o banco é obrigatório: a sessão só enxerga o banco em que conecta
    const databaseRules = (): void => {
      const required = engine.value === "postgresql";
      database.setAttribute("aria-required", String(required));
      database.placeholder = t(
        required ? "connections.form.databaseRequiredPlaceholder" : "connections.form.databasePlaceholder",
      );
      databaseHint.textContent = t("connections.form.databaseRequiredHint");
      databaseHint.hidden = !required;
    };
    bind(database, databaseRules);
    engine.addEventListener("change", databaseRules);

    name.value = record?.name ?? "";
    engine.value = record?.engine ?? "postgresql";
    host.value = record?.host ?? "localhost";
    port.value = record ? String(record.port) : "";
    username.value = record?.username ?? "";
    database.value = record?.database ?? "";
    portPlaceholder();
    databaseRules();

    // Tabela de permissões recomendadas do motor escolhido; o Testar marca o que o usuário atende
    const permissions = createPrivilegeTable(client, { open: !record, engine: engine.value as Engine });
    engine.addEventListener("change", () => void permissions.setEngine(engine.value as Engine));

    const status = el("div", "conn-status");
    status.setAttribute("role", "status");
    status.hidden = true;
    const testButton = button("connections.form.test", "btn", Plug);
    testButton.dataset.action = "test";
    const saveButton = el("button", "btn btn-primary", bindText(el("span"), "connections.form.save"));
    saveButton.type = "submit";
    saveButton.dataset.action = "save";
    const cancelButton = button("connections.form.cancel", "btn");
    cancelButton.dataset.action = "cancel";

    const values = (): ConnectionForm => ({
      name: name.value,
      engine: engine.value as Engine,
      host: host.value,
      port: port.value === "" ? null : port.value,
      username: username.value,
      database: database.value,
    });
    const typedPassword = (): string | null => (password.value === "" ? null : password.value);

    const fields = [name, engine, host, port, username, database, password];
    const clearInvalid = (): void => {
      for (const f of fields) f.removeAttribute("aria-invalid");
    };
    const fail = (error: BridgeError): void => {
      const invalid = error.details?.field;
      if (typeof invalid === "string") {
        const target = fields.find((f) => f.name === invalid);
        target?.setAttribute("aria-invalid", "true");
        target?.focus();
      }
      renderError(status, error);
    };

    testButton.addEventListener("click", () => {
      void (async () => {
        clearInvalid();
        testButton.disabled = true;
        permissions.setResult(null);
        status.hidden = false;
        status.className = "conn-status";
        bindText(status, "connections.form.testing");
        const res = await client.call("connections.test", {
          connection: values(),
          password: typedPassword(),
          id: record?.id ?? null,
        });
        testButton.disabled = false;
        if (!res.ok) {
          fail(res.error);
          return;
        }
        status.className = "conn-status conn-status-ok";
        const { version } = res.result;
        bind(status, (node) => {
          node.replaceChildren(
            el("p", undefined, t("connections.test.ok", { version: version.display })),
          );
        });
        if (res.result.privileges) {
          permissions.setResult(res.result.privileges);
          permissions.root.open = true;
        }
      })();
    });

    const form = el(
      "form",
      "card conn-form",
      bindText(el("h2"), record ? "connections.form.editTitle" : "connections.form.newTitle"),
      el(
        "div",
        "conn-grid",
        field("connections.form.name", name, "name"),
        field("connections.form.engine", engine, "engine"),
        field("connections.form.host", host, "host"),
        field("connections.form.port", port, "port"),
        field("connections.form.username", username, "username"),
        field("connections.form.database", database, "database"),
        databaseHint,
        field("connections.form.password", password, "password"),
      ),
      el("label", "check", savePassword, bindText(el("span"), "connections.form.savePassword")),
      vaultHint,
      permissions.root,
      status,
      el("div", "conn-actions", testButton, el("span", "spacer"), cancelButton, saveButton),
    );
    form.noValidate = true;
    form.addEventListener("submit", (event) => {
      event.preventDefault();
      void (async () => {
        clearInvalid();
        saveButton.disabled = true;
        const params = {
          connection: values(),
          password: typedPassword(),
          save_password: savePassword.checked,
        };
        const res = record
          ? await client.call("connections.update", { id: record.id, ...params })
          : await client.call("connections.create", params);
        saveButton.disabled = false;
        if (!res.ok) {
          fail(res.error);
          return;
        }
        opened.delete(res.result.id);
        setPrivilegeState(res.result.id, null);
        upsert(res.result);
        showToast(t("connections.form.saved", { name: res.result.name }), { kind: "success" });
        screen.showDetail(res.result.id);
      })();
    });
    cancelButton.addEventListener("click", () => {
      if (record) screen.showDetail(record.id);
      else screen.showWelcome();
    });
    return form;
  }

  function row(label: MessageKey, value: Node | string): HTMLElement[] {
    return [bindText(el("dt"), label), el("dd", undefined, value)];
  }

  function buildDetail(record: ConnectionRecord): HTMLElement {
    const info = opened.get(record.id);
    const target = `${record.host}:${record.port}${record.database ? `/${record.database}` : ""}`;
    const version = info
      ? el("span", undefined, info.version.display)
      : record.server_version
        ? el("span", undefined, `${ENGINE_LABELS[record.engine]} ${record.server_version}`)
        : bindText(el("span", "muted"), "connections.detail.notConnected");
    const rows = [
      ...row("connections.detail.state", connectionState(info)),
      ...row("connections.detail.server", techName(target)),
      ...row("connections.detail.user", techName(record.username)),
      ...row("connections.detail.version", version),
    ];
    if (info) {
      const rules = renderRules(info.rules);
      rows.push(...row("connections.detail.rules", rules));
    }
    if (info) rows.push(...row("privileges.detail.label", permissionLevel(record)));
    rows.push(
      ...row("connections.detail.safeMode", safeModeControl(record)),
      ...row(
        "connections.detail.passwordSaved",
        bindText(
          el("span"),
          record.password_saved ? "connections.detail.passwordInVault" : "connections.detail.passwordAsk",
        ),
      ),
    );
    const status = el("div", "conn-status");
    status.setAttribute("role", "status");
    status.hidden = true;
    const openButton = button(lost.has(record.id) ? "connections.detail.reconnect" : "connections.detail.open", "btn btn-primary", Plug);
    openButton.dataset.action = "open";
    openButton.addEventListener("click", () => {
      void (async () => {
        openButton.disabled = true;
        status.hidden = true;
        const result = await openWithStatus(record.id, status);
        openButton.disabled = screen.isOpen(record.id);
        if (!result || selected !== record.id) return;
        if (onOpened) onOpened(record.id);
        else screen.showDetail(record.id);
      })();
    });
    const actions: HTMLElement[] = [openButton];
    if (info) {
      // já conectada: Conectar fica desligado até Desconectar
      openButton.disabled = true;
      bindAttr(openButton, "title", "connections.detail.alreadyOpen");
      const closeButton = button("connections.detail.close", "btn", Unplug);
      closeButton.dataset.action = "close";
      closeButton.addEventListener("click", () => void screen.close(record.id));
      actions.push(closeButton);
    }
    const editButton = button("connections.detail.edit", "btn", Pencil);
    editButton.dataset.action = "edit";
    editButton.addEventListener("click", () => screen.showForm(find(record.id)));
    const deleteButton = button("connections.detail.delete", "btn btn-danger-ghost", Trash2);
    deleteButton.dataset.action = "delete";
    deleteButton.addEventListener("click", () => void screen.remove(record.id));
    return el(
      "section",
      "card conn-detail",
      el(
        "header",
        "conn-detail-header",
        el("span", "conn-detail-icon", icon(Database)),
        el("h2", undefined, record.name),
        el("span", `engine-badge engine-${record.engine}`, ENGINE_LABELS[record.engine]),
      ),
      el("dl", "conn-facts", ...rows),
      status,
      el("div", "conn-actions", ...actions, editButton, el("span", "spacer"), deleteButton),
    );
  }

  /** Categoria de permissão da conexão e o botão para verificar de novo. */
  function permissionLevel(record: ConnectionRecord): HTMLElement {
    const label = el("span", "perm-level");
    const recheck = button("privileges.detail.recheck", "btn btn-small", RefreshCw);
    recheck.dataset.action = "recheck-privileges";
    const paint = (): void => {
      const state = privilegeState(record.id);
      const level = state?.report.level ?? null;
      const category = state?.catalog.categories.find((c) => c.id === level);
      label.dataset.level = state ? (level ?? "none") : "unknown";
      label.textContent = !state
        ? t("privileges.detail.none")
        : category
          ? localized(category.name)
          : t("privileges.detail.noneFound");
    };
    bind(label, paint);
    const stop = onPrivilegesChange(() => {
      if (!label.isConnected) stop();
      else paint();
    });
    recheck.addEventListener("click", () => {
      void (async () => {
        recheck.disabled = true;
        bindText(recheck.querySelector("span") ?? recheck, "privileges.detail.checking");
        let res = await checkPrivileges(client, record.id, record.engine);
        if (res.error?.code === "password_required") {
          const password = await askPassword(record);
          if (password !== null) res = await checkPrivileges(client, record.id, record.engine, password);
        }
        recheck.disabled = false;
        bindText(recheck.querySelector("span") ?? recheck, "privileges.detail.recheck");
        if (res.error) {
          showToast(t("privileges.detail.failed", { message: res.error.message }), { kind: "error" });
          return;
        }
        showToast(t("privileges.detail.done"), { kind: "success" });
      })();
    });
    return el("span", "perm-row", label, recheck);
  }

  /** Conectada nesta sessão (com a versão detectada) ou ainda não. */
  function connectionState(info: OpenedConnection | undefined): HTMLElement {
    if (!info) return bindText(el("span", "conn-state muted"), "connections.detail.stateIdle");
    const label = el("span");
    bind(label, (node) => {
      node.textContent = t("connections.detail.stateConnected", { version: info.version.display });
    });
    const state = el("span", "conn-state conn-state-live", icon(CircleCheck), label);
    state.dataset.live = "true";
    return state;
  }

  /** Estado do modo seguro, sempre visível, com o botão de ligar ou desligar. */
  function safeModeControl(record: ConnectionRecord): HTMLElement {
    const on = record.safe_mode;
    const state = el(
      "span",
      on ? "safe-on" : "safe-off",
      icon(on ? ShieldCheck : ShieldOff),
      bindText(el("span"), on ? "connections.detail.safeModeOn" : "connections.detail.safeModeOff"),
    );
    const toggle = button(on ? "connections.safeMode.turnOff" : "connections.safeMode.turnOn", "btn btn-small");
    toggle.dataset.action = "toggle-safe-mode";
    toggle.addEventListener("click", () => void screen.setSafeMode(record.id, !on));
    return el("span", "safe-mode", state, toggle);
  }

  async function openWithStatus(
    id: number,
    status?: HTMLElement,
    onError?: (error: BridgeError) => void,
  ): Promise<OpenedConnection | null> {
    const record = find(id);
    if (!record) return null;
    let res = await client.call("connections.open", { id });
    let typed: string | null = null;
    if (!res.ok && res.error.code === "password_required") {
      const password = await askPassword(record);
      if (password === null) return null;
      typed = password;
      res = await client.call("connections.open", { id, password });
    }
    if (!res.ok) {
      if (status) renderError(status, res.error);
      onError?.(res.error);
      return null;
    }
    const info = { version: res.result.version, rules: res.result.rules };
    opened.set(id, info);
    lost.delete(id);
    upsert(res.result.connection);
    // O que o usuário do banco pode fazer fica guardado para a barra lateral, as abas e os botões
    setPrivilegeState(id, null);
    void checkPrivileges(client, id, res.result.connection.engine, typed);
    return info;
  }

  const screen: ConnectionsScreen = {
    list,
    records: () => records,
    isOpen: (id) => opened.has(id),
    markLost(id) {
      const record = find(id);
      const wasOpen = opened.delete(id);
      if (wasOpen) lost.add(id);
      setPrivilegeState(id, null);
      renderList();
      leaveDbScreen();
      // só redesenha os detalhes se eles estão na tela (o usuário pode estar no diagnóstico)
      if (selected === id && shown?.parentNode === layout.main) screen.showDetail(id);
      if (wasOpen && record) {
        showToast(t("connections.lost", { name: record.name }), { kind: "warning", durationMs: 0 });
      }
    },
    async close(id) {
      const res = await client.call("connections.close", { id });
      if (!res.ok) {
        showToast(res.error.message, { kind: "error" });
        return false;
      }
      opened.delete(id);
      setPrivilegeState(id, null);
      renderList();
      if (selected === id) screen.showDetail(id);
      leaveDbScreen();
      return true;
    },
    async refresh() {
      const [listRes, vaultRes] = await Promise.all([
        client.call("connections.list"),
        client.call("vault.status"),
      ]);
      if (vaultRes.ok) vaultAvailable = vaultRes.result.available;
      if (!listRes.ok) {
        showToast(t("connections.loadFailed", { message: listRes.error.message }), { kind: "error" });
        return;
      }
      records = listRes.result;
      renderList();
    },
    showWelcome() {
      selected = null;
      renderList();
      const action = button("connections.new", "btn btn-primary", Plus);
      action.dataset.action = "new-connection";
      action.addEventListener("click", () => screen.showForm());
      // Já há conexões salvas: a boas-vindas de primeira vez engana; pede para escolher uma
      const pick = el(
        "section",
        "card",
        bindText(el("h2"), "welcome.pickTitle"),
        bindText(el("p", "muted"), "welcome.pickBody"),
      );
      pick.dataset.welcome = "pick";
      const container = el("div", "conn-welcome", ...(records.length ? [pick] : welcome ? [welcome] : []), action);
      show(container);
    },
    showForm(record) {
      selected = record?.id ?? null;
      renderList();
      show(buildForm(record));
    },
    showDetail(id) {
      const record = find(id);
      if (!record) {
        screen.showWelcome();
        return;
      }
      selected = id;
      renderList();
      show(buildDetail(record));
    },
    open: (id) => openWithStatus(id),
    async setSafeMode(id, enabled) {
      const record = find(id);
      if (!record) return false;
      if (!enabled && !(await confirmSafeModeOff(record))) return false;
      const res = await client.call("connections.set_safe_mode", { id, enabled, confirmed: !enabled });
      if (!res.ok) {
        showToast(res.error.message, { kind: "error" });
        return false;
      }
      upsert(res.result);
      showToast(
        t(enabled ? "connections.safeMode.turnedOn" : "connections.safeMode.turnedOff", { name: record.name }),
        { kind: enabled ? "success" : "warning" },
      );
      if (selected === id) screen.showDetail(id);
      return true;
    },
    async remove(id) {
      const record = find(id);
      if (!record || !(await confirmDelete(record))) return false;
      const res = await client.call("connections.delete", { id });
      if (!res.ok) {
        showToast(res.error.message, { kind: "error" });
        return false;
      }
      records = records.filter((r) => r.id !== id);
      opened.delete(id);
      setPrivilegeState(id, null);
      showToast(t("connections.delete.done", { name: record.name }), { kind: "success" });
      screen.showWelcome();
      leaveDbScreen();
      return true;
    },
  };
  return screen;
}
