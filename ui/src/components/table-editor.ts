/**
 * Editor de tabela do Diagrama ER: colunas e índices à esquerda, o SQL e o risco de cada
 * comando à direita. A tela não monta SQL: pede o plano ao Python a cada edição.
 */
import { ArrowDown, ArrowUp, Plus, X } from "lucide";
import type { BridgeClient } from "../bridge/client";
import type { ConnectionRecord, DesignChanges, DesignColumn, DesignPlan, DesignStatement, TableDesign } from "../bridge/commands";
import { bind, bindAttr, bindText, t, type MessageKey } from "../i18n";
import { formatBytes } from "../screens/tables-indexes";
import { openDialog } from "./dialog";
import { el } from "./dom";
import { icon } from "./icons";
import { createInlineLoading } from "./loading";
import { openModal, type Modal } from "./modal";
import { createSqlBlock } from "./sql-block";
import { setupTabs } from "./tabs";
import { msgText } from "./table-editor-messages";
import { changeCount, createDraft, createIndexDraft, suggestedIndexName, toChanges, type ColumnDraft, type Draft, type IndexDraft } from "./table-editor-model";
import { countText, errorText, executeDesign, formatRows, openCheckWindow } from "./table-run";
import { techName } from "./tech";

export const PLAN_DEBOUNCE_MS = 300;
const DEFAULT_LOCK_WAIT = 5;

export interface TableEditorOptions {
  connection: ConnectionRecord;
  schema: string;
  table: string;
  /** Abre já nesta coluna (lápis). */
  column?: string;
  /** Abre já com um índice novo (Criar índice). */
  newIndex?: boolean;
  openSql?: (sql: string) => void;
  /** Liga a conexão quando o Python responde not_connected. */
  connect?: () => Promise<boolean>;
  /** O banco pode ter mudado: reler a tabela. */
  onChanged?: () => void;
}

export interface TableEditor {
  root: HTMLElement;
  close(): void;
}

let nextList = 0;

const lockKey = { none: "erTable.lockNone", writes: "erTable.lockWrites", all: "erTable.lockAll" } as const;
const commentKey = { session: "erTable.sqlSession", alter: "erTable.sqlAlter", index: "erTable.sqlIndex" } as const;

/** O texto mostrado, copiado e levado ao editor: os comandos do plano, numerados quando são vários. */
export function composeSql(statements: DesignStatement[], lockWait: number): string {
  return statements
    .map((statement, i) => {
      const sql = statement.sql.trim().replace(/;?$/, ";");
      if (statements.length === 1) return sql;
      const noWait = statement.kind === "session" && /=\s*0$/.test(statement.sql);
      const comment = t(noWait ? "erTable.sqlNoWait" : commentKey[statement.kind], { seconds: String(lockWait), subject: statement.subject });
      return `-- ${i + 1}. ${comment}\n${sql}`;
    })
    .join("\n");
}

function card(kind: string, title: string, pill: { text: string; tone: string }, texts: string[]): HTMLElement {
  const badge = el("span", "te-pill", pill.text);
  badge.dataset.tone = pill.tone;
  const node = el("section", "te-card", el("header", "te-card-head", el("h4", undefined, title), badge), ...texts.map((text) => el("p", undefined, text)));
  node.dataset.kind = kind;
  return node;
}

export function openTableEditor(client: BridgeClient, options: TableEditorOptions): TableEditor {
  const { connection, schema, table } = options;
  const id = connection.id;
  let design: TableDesign | null = null;
  let draft: Draft | null = null;
  let tab: "columns" | "indexes" = options.newIndex ? "indexes" : "columns";
  let lockWait: number | null = DEFAULT_LOCK_WAIT;
  // cada edição tem um número: resposta de plano (ou de verificação) de número antigo é descartada
  let revision = 0;
  let plan: DesignPlan | null = null;
  let planRevision = -1;
  let planError: string | null = null;
  let checking = false;
  let closed = false;
  let timer: ReturnType<typeof setTimeout> | undefined;
  let modal: Modal | null = null;

  const title = bindText(el("h2"), "erTable.title");
  const meta = el("span", "muted te-head-meta");
  const header = el("header", "te-head", title, el("code", "tech te-head-table", `${schema}.${table}`), meta);
  const content = el("div", "te-content");
  const count = el("span", "muted te-count");
  count.setAttribute("role", "status");
  const safeNote = el("span", "rules-warning te-safe-note");
  const discard = el("button", "btn");
  discard.type = "button";
  discard.dataset.action = "discard-design";
  const openSql = bindText(el("button", "btn"), "erTable.openSql");
  openSql.type = "button";
  openSql.dataset.action = "open-sql";
  openSql.hidden = !options.openSql;
  const verify = el("button", "btn btn-primary");
  verify.type = "button";
  verify.dataset.action = "verify-design";
  const footer = el("div", "dialog-actions te-foot", el("div", "te-foot-info", count, safeNote), discard, openSql, verify);
  const root = el("div", "dialog te-editor", header, content, footer);

  // --- partes montadas depois da leitura -----------------------------------------------------
  const columnRows = new Map<string, HTMLElement>();
  const badges = { columns: el("span", "te-badge"), indexes: el("span", "te-badge") };
  const panels = { columns: el("div", "te-panel"), indexes: el("div", "te-panel") };
  const indexHost = el("div", "te-new-indexes");
  const sqlLabel = el("p", "field-label");
  const sqlNote = el("p", "muted te-sql-note");
  const sqlBlock = createSqlBlock({ sql: "", expanded: true, className: "te-sql" });
  const cards = el("div", "te-cards");

  const changes = (): DesignChanges | null => (design && draft ? toChanges(design, draft, lockWait ?? DEFAULT_LOCK_WAIT) : null);
  const current = (): DesignPlan | null => (planRevision === revision ? plan : null);

  function edited(): void {
    revision += 1;
    planError = null;
    clearTimeout(timer);
    const now = changes();
    if (now && changeCount(now) > 0 && lockWait !== null) timer = setTimeout(() => void readPlan(), PLAN_DEBOUNCE_MS);
    else plan = null;
    paint();
  }

  async function readPlan(): Promise<void> {
    const mine = revision;
    const now = changes();
    if (!now || closed) return;
    const res = await client.call("table.design_plan", { id, schema, table, changes: now });
    if (closed || mine !== revision) return;
    if (res.ok) {
      plan = res.result;
      planRevision = mine;
    } else {
      plan = null;
      planError = errorText(res.error);
    }
    paint();
  }

  /** Repinta o que depende das mudanças: destaques, contadores, SQL, riscos e botões. */
  function paint(): void {
    const now = changes();
    const total = now ? changeCount(now) : 0;
    discard.textContent = t(total ? "erTable.discard" : "erTable.close");
    verify.textContent = t(checking ? "erTable.verifying" : "erTable.verify");
    count.textContent = design ? countText(total) : "";
    safeNote.hidden = !design?.safe_mode;
    safeNote.textContent = design?.safe_mode ? t("erTable.safeNote") : "";
    const ready = current();
    const runnable = ready !== null && !ready.problems.length && ready.statements.length > 0 && !design?.blocked;
    verify.disabled = !runnable || checking;
    openSql.disabled = !runnable;
    if (!design || !draft || !now) return;

    meta.textContent = [
      `${design.engine === "mysql" ? "MySQL" : "PostgreSQL"} ${design.version}`,
      ...(design.rows_estimate === null ? [] : [t("erTable.rows", { count: formatRows(design.rows_estimate) })]),
      ...(design.bytes === null ? [] : [formatBytes(design.bytes)]),
    ].join(" · ");
    badges.columns.textContent = String(now.columns.length);
    badges.columns.hidden = !now.columns.length;
    badges.indexes.textContent = String(now.indexes.length);
    badges.indexes.hidden = !now.indexes.length;

    const shown = plan && total ? plan : null;
    const problems = shown?.problems ?? [];
    for (const column of design.columns) paintColumn(column, now, problems.some((p) => p.params.column === column.name && !p.params.index));
    for (const node of indexHost.querySelectorAll<HTMLElement>(".te-index")) {
      const index = draft.indexes[Number(node.dataset.index)];
      const bad = index !== undefined && problems.some((p) => p.params.index === index.name.trim());
      node.toggleAttribute("data-problem", bad);
    }

    sqlLabel.textContent = t(shown && shown.statements.length > 1 ? "erTable.sqlOrdered" : "erTable.sqlLabel");
    const sql = shown ? composeSql(shown.statements, now.lock_wait_s) : "";
    sqlBlock.setSql(sql);
    sqlBlock.root.hidden = !sql;
    sqlBlock.root.toggleAttribute("data-stale", ready === null);
    sqlNote.textContent = planError
      ? t("erTable.planFailed", { message: planError })
      : !total
        ? t("erTable.sqlEmpty")
        : ready === null && lockWait !== null
          ? t("erTable.sqlUpdating")
          : "";
    sqlNote.hidden = !sqlNote.textContent;

    const list: HTMLElement[] = [];
    if (design.blocked) list.push(card("problem", t("erTable.blockedTitle"), { text: t("erTable.blockedPill"), tone: "red" }, [msgText(design.blocked)]));
    if (problems.length) list.push(card("problem", t("erTable.blockedTitle"), { text: t("erTable.blockedPill"), tone: "red" }, problems.map(msgText)));
    for (const statement of shown?.statements ?? []) {
      if (statement.kind === "session") continue;
      list.push(
        card(
          statement.kind,
          t(statement.kind === "alter" ? "erTable.cardAlter" : "erTable.cardIndex", { subject: statement.subject }),
          { text: t(lockKey[statement.lock]), tone: statement.lock === "none" ? "green" : "red" },
          statement.notes.map(msgText),
        ),
      );
    }
    const warnings = shown?.warnings ?? [];
    const similar = warnings.filter((w) => w.code === "similar_index" || w.code === "replaces_index");
    const others = warnings.filter((w) => !similar.includes(w));
    const attention = { text: t("erTable.attention"), tone: "yellow" };
    if (similar.length) list.push(card("warning", t("erTable.similarTitle"), attention, similar.map(msgText)));
    if (others.length) list.push(card("warning", t(shown?.lossy ? "erTable.lossy" : "erTable.attentionTitle"), attention, others.map(msgText)));
    cards.replaceChildren(...list);
  }

  function paintColumn(column: DesignColumn, now: DesignChanges, problem: boolean): void {
    const row = columnRows.get(column.name);
    if (!row) return;
    const change = now.columns.find((c) => c.name === column.name);
    row.toggleAttribute("data-changed", change !== undefined);
    row.toggleAttribute("data-problem", problem);
    const note = (field: string, text: string): void => {
      const node = row.querySelector<HTMLElement>(`[data-before="${field}"]`);
      if (!node) return;
      node.textContent = text;
      node.hidden = !text;
    };
    note("type", change?.type !== undefined ? t("erTable.before", { value: column.type }) : "");
    note("nullable", change?.nullable !== undefined ? t(column.nullable ? "erTable.beforeNullable" : "erTable.beforeRequired") : "");
    note("default", change && change.default !== undefined ? t("erTable.before", { value: column.default ?? t("erTable.noDefault") }) : "");
    for (const input of row.querySelectorAll("input")) input.setAttribute("aria-invalid", String(problem));
  }

  // --- Colunas ---------------------------------------------------------------------------------
  function buildColumns(info: TableDesign, state: Draft): HTMLElement {
    const list = el("datalist");
    list.id = `te-types-${++nextList}`;
    list.append(...info.type_suggestions.map((value) => new Option(value, value)));

    const rows = info.columns.map((column) => {
      // o rascunho tem uma entrada por coluna do desenho
      const value = state.columns.get(column.name) as ColumnDraft;
      const locked = column.locked !== null || info.blocked !== null;
      const type = el("input", "field-input te-mono");
      type.name = "type";
      type.value = value.type;
      type.setAttribute("list", list.id);
      type.autocomplete = "off";
      type.spellcheck = false;
      type.disabled = locked || column.type_locked !== null;
      type.addEventListener("input", () => {
        value.type = type.value;
        edited();
      });
      const nullable = el("input", "te-check-box");
      nullable.type = "checkbox";
      nullable.name = "nullable";
      nullable.checked = value.nullable;
      nullable.disabled = locked;
      nullable.addEventListener("change", () => {
        value.nullable = nullable.checked;
        edited();
      });
      const fallback = el("input", "field-input te-mono");
      fallback.name = "default";
      fallback.value = value.defaultText;
      fallback.autocomplete = "off";
      fallback.spellcheck = false;
      fallback.disabled = locked || column.auto_increment;
      fallback.addEventListener("input", () => {
        value.defaultText = fallback.value;
        edited();
      });
      for (const [input, key] of [[type, "erTable.typeLabel"], [nullable, "erTable.nullableLabel"], [fallback, "erTable.defaultLabel"]] as const) {
        bind(input, (node) => node.setAttribute("aria-label", t(key, { column: column.name })));
      }
      const before = (field: string): HTMLElement => {
        const node = el("span", "te-before");
        node.dataset.before = field;
        node.hidden = true;
        return node;
      };
      const reason = column.locked ?? column.type_locked;
      const name = el("th", "te-col-name", techName(column.name));
      name.scope = "row";
      name.append(bindText(el("span", "te-sr te-changed-word"), "erTable.changed"));
      if (reason) name.append(bind(el("span", "te-reason"), (node) => (node.textContent = msgText(reason))));
      const row = el(
        "tr",
        undefined,
        name,
        el("td", undefined, type, before("type")),
        el("td", "te-center", nullable, before("nullable")),
        el("td", undefined, fallback, before("default")),
      );
      row.dataset.column = column.name;
      columnRows.set(column.name, row);
      return row;
    });
    const head = (["erTable.column", "erTable.type", "erTable.nullable", "erTable.default"] as const).map((key) => {
      const th = bindText(el("th"), key);
      th.scope = "col";
      return th;
    });
    return el(
      "div",
      undefined,
      list,
      el("table", "te-table", el("thead", undefined, el("tr", undefined, ...head)), el("tbody", undefined, ...rows)),
      bindText(el("p", "muted te-note"), "erTable.keeps"),
    );
  }

  // --- Índices ----------------------------------------------------------------------------------
  function iconButton(action: string, glyph: typeof X, label: MessageKey, params: Record<string, string>, run: () => void): HTMLButtonElement {
    const button = el("button", "btn btn-small btn-quiet te-icon", icon(glyph));
    button.type = "button";
    button.dataset.action = action;
    bind(button, (node) => {
      node.setAttribute("aria-label", t(label, params));
      node.title = t(label, params);
    });
    button.addEventListener("click", run);
    return button;
  }

  function indexCard(info: TableDesign, state: Draft, index: IndexDraft, position: number): HTMLElement {
    const nameInput = el("input", "field-input te-mono");
    nameInput.name = "index-name";
    nameInput.value = index.name;
    nameInput.autocomplete = "off";
    nameInput.spellcheck = false;
    nameInput.addEventListener("input", () => {
      index.name = nameInput.value;
      index.named = true;
      edited();
    });
    const rebuild = (focus: string): void => {
      if (!index.named) index.name = suggestedIndexName(info.table, index.columns.map((c) => c.name));
      renderIndexes();
      const node = indexHost.querySelector(`[data-index="${position}"]`);
      (node?.querySelector<HTMLElement>(focus) ?? node?.querySelector<HTMLElement>('[name="add-column"]'))?.focus();
      edited();
    };
    const chips = index.columns.map((column, i) => {
      const direction = el("select", "field-input te-direction");
      direction.name = "direction";
      for (const value of ["asc", "desc"] as const) {
        direction.append(bindText(new Option("", value), `erTable.${value}`));
      }
      direction.value = column.desc ? "desc" : "asc";
      bind(direction, (node) => node.setAttribute("aria-label", t("erTable.direction", { column: column.name })));
      direction.addEventListener("change", () => {
        column.desc = direction.value === "desc";
        edited();
      });
      const swap = (to: number): void => {
        const other = index.columns[to];
        if (!other) return;
        index.columns[to] = column;
        index.columns[i] = other;
        rebuild(`li:nth-child(${to + 1}) [data-action="${to < i ? "column-up" : "column-down"}"]:not(:disabled), li:nth-child(${to + 1}) button`);
      };
      const up = iconButton("column-up", ArrowUp, "erTable.moveUp", { column: column.name }, () => swap(i - 1));
      up.disabled = i === 0;
      const down = iconButton("column-down", ArrowDown, "erTable.moveDown", { column: column.name }, () => swap(i + 1));
      down.disabled = i === index.columns.length - 1;
      const remove = iconButton("column-remove", X, "erTable.removeColumn", { column: column.name }, () => {
        index.columns.splice(i, 1);
        rebuild('[name="add-column"]');
      });
      return el("li", "te-chip", el("span", "te-chip-order", `${i + 1}.`), techName(column.name), direction, up, down, remove);
    });
    const add = el("select", "field-input te-add");
    add.name = "add-column";
    add.append(bindText(new Option("", ""), "erTable.addColumn"));
    for (const column of info.columns) {
      if (!index.columns.some((c) => c.name === column.name)) add.append(new Option(column.name, column.name));
    }
    bindAttr(add, "aria-label", "erTable.addColumn");
    add.addEventListener("change", () => {
      if (!add.value) return;
      index.columns.push({ name: add.value, desc: false });
      rebuild('[name="add-column"]');
    });
    const option = (name: string, checked: boolean, label: MessageKey, hint: MessageKey, set: (value: boolean) => void): HTMLElement => {
      const box = el("input", "te-check-box");
      box.type = "checkbox";
      box.name = name;
      box.checked = checked;
      box.addEventListener("change", () => {
        set(box.checked);
        edited();
      });
      return el("label", "te-option", box, el("span", undefined, bindText(el("span"), label), bindText(el("small", "muted"), hint)));
    };
    const remove = bindText(el("button", "btn btn-small btn-quiet"), "erTable.removeIndex");
    remove.type = "button";
    remove.dataset.action = "remove-index";
    remove.addEventListener("click", () => {
      state.indexes.splice(position, 1);
      renderIndexes();
      indexHost.parentElement?.querySelector<HTMLElement>('[data-action="new-index"]')?.focus();
      edited();
    });
    const node = el(
      "fieldset",
      "te-index",
      bind(el("legend", "te-sr"), (node) => (node.textContent = t("erTable.indexNumber", { number: String(position + 1) }))),
      el("div", "te-index-head", bindText(el("span", "field-label"), "erTable.indexColumns"), remove),
      ...(chips.length ? [el("ol", "te-chips", ...chips)] : [bindText(el("p", "muted te-note"), "erTable.pickColumn")]),
      add,
      el("label", "te-field", bindText(el("span", "field-label"), "erTable.name"), nameInput),
      option("unique", index.unique, "erTable.unique", "erTable.uniqueHint", (value) => (index.unique = value)),
      ...(info.engine === "postgresql"
        ? [option("concurrently", index.concurrently, "erTable.concurrently", "erTable.concurrentlyHint", (value) => (index.concurrently = value))]
        : []),
    );
    node.dataset.index = String(position);
    node.disabled = info.blocked !== null;
    return node;
  }

  function renderIndexes(): void {
    if (!design || !draft) return;
    const info = design;
    const state = draft;
    indexHost.replaceChildren(...state.indexes.map((index, i) => indexCard(info, state, index, i)));
  }

  function buildIndexes(info: TableDesign, state: Draft): HTMLElement {
    const add = el("button", "btn btn-small", icon(Plus), bindText(el("span"), "erTable.newIndex"));
    add.type = "button";
    add.dataset.action = "new-index";
    add.disabled = info.blocked !== null;
    add.addEventListener("click", () => {
      state.indexes.push(createIndexDraft(info.table));
      renderIndexes();
      indexHost.lastElementChild?.querySelector<HTMLElement>('[name="add-column"]')?.focus();
      edited();
    });
    const existing = info.indexes.map((index) =>
      el(
        "li",
        undefined,
        techName(index.name),
        el("code", "muted", `(${index.columns.join(", ")})`),
        ...(index.is_primary
          ? [bindText(el("span", "te-tag"), "erTable.primary")]
          : index.is_unique
            ? [bindText(el("span", "te-tag"), "erTable.unique")]
            : []),
      ),
    );
    return el(
      "div",
      undefined,
      indexHost,
      add,
      bindText(el("h3", "field-label te-existing-title"), "erTable.existing"),
      existing.length ? el("ul", "te-existing", ...existing) : bindText(el("p", "muted te-note"), "erTable.noExisting"),
    );
  }

  // --- montagem -----------------------------------------------------------------------------------
  function build(info: TableDesign): void {
    design = info;
    const state = createDraft(info);
    draft = state;
    if (options.newIndex) state.indexes.push(createIndexDraft(info.table));

    const names = ["columns", "indexes"] as const;
    const buttons = names.map((name) => {
      const button = el("button", "te-tab", bindText(el("span"), `erTable.tabs.${name}`), badges[name]);
      button.type = "button";
      button.setAttribute("role", "tab");
      button.dataset.tab = name;
      button.addEventListener("click", () => select(name));
      return button;
    });
    const tabs = el("div", "te-tabs", ...buttons);
    bindAttr(tabs, "aria-label", "erTable.tabsLabel");
    const keys = setupTabs(tabs);
    function select(name: "columns" | "indexes"): void {
      tab = name;
      for (const button of buttons) button.setAttribute("aria-selected", String(button.dataset.tab === name));
      for (const key of names) panels[key].hidden = key !== name;
      keys.sync();
    }
    for (const button of buttons) keys.linkPanel(button, panels[button.dataset.tab === "indexes" ? "indexes" : "columns"]);
    panels.columns.replaceChildren(buildColumns(info, state));
    panels.indexes.replaceChildren(buildIndexes(info, state));
    renderIndexes();

    const wait = el("input", "field-input te-wait-input");
    wait.type = "number";
    wait.name = "lock-wait";
    wait.min = "1";
    wait.max = "3600";
    wait.value = String(DEFAULT_LOCK_WAIT);
    wait.addEventListener("input", () => {
      const value = Number(wait.value);
      lockWait = Number.isInteger(value) && value >= 1 && value <= 3600 ? value : null;
      wait.setAttribute("aria-invalid", String(lockWait === null));
      edited();
    });
    const waitField = el(
      "div",
      "te-wait",
      el("label", "te-wait-line", bindText(el("span"), "erTable.lockWait"), wait, bindText(el("span"), "erTable.seconds")),
      bindText(el("p", "muted te-note"), "erTable.lockWaitHint"),
    );

    const left = el("div", "te-left", tabs, panels.columns, panels.indexes);
    const right = el("div", "te-right", sqlLabel, sqlNote, sqlBlock.root, cards, waitField);
    content.replaceChildren(el("div", "te-body", left, right));
    select(tab);
    edited();

    const row = options.column ? columnRows.get(options.column) : undefined;
    const target = options.newIndex
      ? indexHost.querySelector<HTMLElement>('[name="add-column"]')
      : (row ?? columnRows.values().next().value)?.querySelector<HTMLElement>("input:not(:disabled)");
    row?.scrollIntoView?.({ block: "center" });
    (target ?? buttons[0])?.focus();
  }

  async function load(): Promise<void> {
    content.replaceChildren(createInlineLoading("erTable.loading"));
    paint();
    const res = await client.call("table.design_read", { id, schema, table });
    if (closed) return;
    if (res.ok) {
      build(res.result);
      return;
    }
    const error = res.error;
    const box = el("div", "te-message");
    box.append(
      bind(el("p", "rules-warning"), (node) => {
        node.textContent = error.code === "not_connected" ? t("erTable.notConnected") : t("erTable.loadFailed", { message: error.message });
      }),
    );
    const connect = options.connect;
    if (error.code === "not_connected" && connect) {
      const button = bindText(el("button", "btn btn-primary"), "erTable.connect");
      button.type = "button";
      button.dataset.action = "editor-connect";
      button.addEventListener("click", () => {
        // o pedido de senha é outro diálogo, por cima deste
        void connect().then((ok) => {
          if (ok && !closed) void load();
        });
      });
      box.append(button);
    }
    content.replaceChildren(box);
  }

  // --- abrir, fechar, executar -------------------------------------------------------------------
  function open(): void {
    // Esc passa pela confirmação: por isso o diálogo não fecha sozinho
    modal = openModal(root, { closedBy: "none", title, className: "te-modal" });
    modal.dialog.addEventListener("keydown", (event) => {
      if (event.key !== "Escape") return;
      event.preventDefault();
      void attemptClose();
    });
  }

  function hide(): void {
    modal?.close();
    modal = null;
  }

  function close(): void {
    closed = true;
    clearTimeout(timer);
    hide();
  }

  let asking = false;
  async function attemptClose(): Promise<void> {
    if (asking) return;
    const now = changes();
    if (now && changeCount(now) > 0) {
      asking = true;
      const answer = await openDialog({
        title: t("erTable.discardTitle"),
        body: t("erTable.discardBody"),
        confirm: "erTable.discard",
        cancel: "erTable.keep",
        danger: true,
      });
      asking = false;
      if (answer === null) return;
    }
    close();
  }

  discard.addEventListener("click", () => void attemptClose());

  openSql.addEventListener("click", () => {
    const ready = current();
    if (!ready || !options.openSql) return;
    const sql = composeSql(ready.statements, lockWait ?? DEFAULT_LOCK_WAIT);
    close();
    options.openSql(sql);
  });

  verify.addEventListener("click", () => {
    void (async () => {
      const ready = current();
      const now = changes();
      if (!ready || !now || !design || checking) return;
      if (design.safe_mode) {
        await openDialog({
          title: t("interventions.blockedTitle", { name: connection.name }),
          body: t("erTable.safeBody"),
          confirm: "interventions.blockedOk",
        });
        return;
      }
      const mine = revision;
      checking = true;
      paint();
      const res = await client.call("table.design_check", { id, schema, table, changes: now });
      checking = false;
      if (closed) return;
      paint();
      if (mine !== revision) return;
      if (!res.ok) {
        planError = null;
        await openDialog({ title: t("erTable.notRunTitle"), body: t("erTable.checkFailed", { message: errorText(res.error) }), confirm: "erTable.close" });
        return;
      }
      const info = design;
      const answer = await openCheckWindow({ connectionName: connection.name, design: info, plan: ready, check: res.result, lockWait: now.lock_wait_s });
      if (!answer || closed) return;
      // o editor sai da frente: a execução pode ser minimizada e o app continua em uso
      hide();
      await executeDesign(client, {
        connectionId: id,
        connectionName: connection.name,
        design: info,
        changes: now,
        statements: ready.statements.map((s) => s.sql),
        typedName: answer.typedName,
        onChanged: () => options.onChanged?.(),
        onBack: () => {
          open();
          // a tabela ou o plano podem ter mudado: pede de novo
          edited();
        },
      });
    })();
  });

  bind(root, paint);
  open();
  void load();
  return { root, close };
}
