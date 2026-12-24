import { Play, Plug, Square, SquareTerminal } from "lucide";
import type { BridgeClient, BridgeError, BridgeResult } from "../bridge/client";
import type { BackgroundJob, BackgroundNotice, ConnectionRecord, EditApplied, EditChanges, EditInfo, EditorConfirmation, EditorRunResult, StatementResult } from "../bridge/commands";
import { openDialog } from "../components/dialog";
import { el } from "../components/dom";
import { setupTabs, type TabsHandle } from "../components/tabs";
import { createSqlBlock } from "../components/sql-block";
import { createScreenCache } from "../components/screen-cache";
import { icon } from "../components/icons";
import type { Layout } from "../components/layout";
import { createSqlCode, type SqlCode } from "../components/sql-code";
import { createResultGrid, type ResultGrid } from "../components/result-grid";
import { showToast } from "../components/toast";
import { addToDock, type DockItem } from "../components/task-dock";
import { newRunId } from "../components/progress";
import { splitStatements } from "../components/sql-split";
import { techName } from "../components/tech";
import { bind, bindAttr, bindText, t, type MessageKey } from "../i18n";
import { renderError } from "./connections";
import { formatNumber } from "./tables-indexes";

export interface SqlEditorDeps {
  connections: () => ConnectionRecord[];
  /** Conexão ligada nesta sessão do app. */
  isOpen: (id: number) => boolean;
  /** Conectar pela tela de conexões (pede a senha se precisar). */
  connect: (id: number) => Promise<boolean>;
  /** Espera antes de gravar o texto (ms). */
  saveDelayMs?: number;
}

export interface SqlEditorScreen {
  show(connectionId?: number): void;
  /** Roda a seleção ou o comando sob o cursor. */
  run(): Promise<EditorRunResult | null>;
  code(): SqlCode | null;
  /** Abre o editor da conexão e acrescenta `sql` ao fim do texto, sem apagar o que havia. */
  append(connectionId: number, sql: string): Promise<boolean>;
  /** Grava já o texto pendente (troca de conexão, fechar a tela). */
  flush(): Promise<void>;
}

/** Espera antes de mostrar a barra de "rodando" (ms): comando rápido não pisca. */
const RUNNING_BAR_DELAY_MS = 400;

/** De quanto em quanto tempo consultar o comando em segundo plano (ms). */
const BACKGROUND_POLL_MS = 2000;

const BACKGROUND_END: Record<"done" | "failed" | "stopped", MessageKey> = {
  done: "sqlEditor.background.done",
  failed: "sqlEditor.background.failed",
  stopped: "sqlEditor.background.stopped",
};

/** Erros de comando com texto próprio no editor. */
const KNOWN_ERRORS: Partial<Record<string, MessageKey>> = {
  read_only: "sqlEditor.readOnlyError",
  safe_mode_write: "sqlEditor.safeModeWrite",
  cancelled: "sqlEditor.cancelledError",
  timeout: "sqlEditor.timeoutError",
};

/** Resumo de um comando: linhas, afetadas ou o erro do banco, sempre com o tempo. */
function statementSummary(result: StatementResult): HTMLElement {
  const ms = formatNumber(result.duration_ms);
  const line = el("div", result.error ? "sql-result-line sql-result-error" : "sql-result-line");
  line.dataset.status = result.error ? "error" : "ok";
  const sqlText = el("code", "sql-result-sql", techName(result.sql.length > 120 ? `${result.sql.slice(0, 117)}…` : result.sql));
  bind(line, (node) => {
    let label: string;
    if (result.error) label = t("sqlEditor.failed", { ms });
    else if (result.columns.length) {
      label = t(result.truncated ? "sqlEditor.rowsTruncated" : "sqlEditor.rows", { count: formatNumber(result.rows.length), ms });
    } else if (result.row_count > 0) label = t("sqlEditor.affected", { count: formatNumber(result.row_count), ms });
    else label = t("sqlEditor.done", { ms });
    const parts: (Node | string)[] = [el("span", "sql-result-label", label), sqlText];
    if (result.error) {
      const key = KNOWN_ERRORS[result.error.code];
      const known = key ? t(key) : result.error.message;
      parts.push(el("p", "sql-result-message", known));
      if (result.error.detail) parts.push(el("pre", "sql-result-detail", techName(result.error.detail)));
    }
    node.replaceChildren(...parts);
  });
  return line;
}

/** Edição na grade: como falar com o banco e como reler o resultado depois de gravar. */
export interface GridEditingContext {
  client: BridgeClient;
  connectionId: () => number | null;
  connection: () => ConnectionRecord | undefined;
  /** Roda o comando de novo (depois de gravar) e devolve o resultado novo. */
  rerun: (sql: string) => Promise<StatementResult | null>;
}

function editNote(info: EditInfo): HTMLElement {
  const note = el("p", "muted sql-edit-note");
  note.dataset.editable = String(info.editable);
  bind(note, (node) => {
    node.textContent = info.editable
      ? t("sqlEditor.edit.editable", { table: `${info.schema}.${info.table}`, key: info.key.join(", ") })
      : t(`sqlEditor.edit.reasons.${info.reason}` as MessageKey);
  });
  return note;
}

function statementList(statements: string[]): HTMLElement {
  return el("div", "sql-confirm-list", ...statements.map((sql) => createSqlBlock({ sql, expanded: true, className: "intervention-sql" }).root));
}

function failureContent(applied: EditApplied): HTMLElement {
  const error = applied.error;
  const parts: HTMLElement[] = [bindText(el("p"), "sqlEditor.edit.failedBody")];
  if (error) {
    const sql = applied.statements[error.index];
    if (sql) parts.push(el("p", "field-label", t("sqlEditor.edit.failedCommand")), createSqlBlock({ sql, expanded: true, className: "intervention-sql" }).root);
    parts.push(
      el(
        "p",
        "field-label",
        t("sqlEditor.edit.dbMessage"),
      ),
      el(
        "pre",
        "intervention-error",
        techName(error.code === "rows_mismatch" ? t("sqlEditor.edit.rowsMismatch", { count: error.detail }) : error.detail || error.message),
      ),
    );
  }
  return el("div", "intervention-report", ...parts);
}

/** Prévia do SQL, confirmação e gravação numa transação. Devolve true se gravou. */
export async function saveGridChanges(
  ctx: GridEditingContext,
  info: EditInfo,
  changes: EditChanges,
): Promise<boolean> {
  const id = ctx.connectionId();
  if (id === null) return false;
  const target = { id, schema: info.schema, table: info.table, key: info.key, changes };
  const preview = await ctx.client.call("editor.edit_preview", target);
  if (!preview.ok) {
    showToast(preview.error.message, { kind: "error", durationMs: 0 });
    return false;
  }
  const name = ctx.connection()?.name ?? "";
  const answer = await openDialog({
    title: t("sqlEditor.edit.previewTitle", { count: String(preview.result.statements.length), name }),
    body: "",
    content: el("div", undefined, statementList(preview.result.statements), el("p", "intervention-logged", t("sqlEditor.edit.previewNote"))),
    confirm: "sqlEditor.edit.confirm",
    cancel: "sqlEditor.edit.cancel",
    danger: true,
  });
  if (answer === null) return false;
  const res = await ctx.client.call("editor.edit_apply", { ...target, confirmed: true });
  if (!res.ok) {
    showToast(res.error.message, { kind: "error", durationMs: 0 });
    return false;
  }
  if (!res.result.ok) {
    void openDialog({
      title: t("sqlEditor.edit.failedTitle", { name }),
      body: "",
      content: failureContent(res.result),
      confirm: "sqlEditor.edit.close",
    });
    return false;
  }
  showToast(t("sqlEditor.edit.saved", { count: String(res.result.results.length) }), { kind: "success" });
  return true;
}

/** Descobre se a grade dá para editar e, se der, liga a edição. */
async function attachEditing(
  ctx: GridEditingContext,
  grid: ResultGrid,
  block: HTMLElement,
  result: StatementResult,
  onSaved: (fresh: StatementResult) => void,
): Promise<void> {
  const id = ctx.connectionId();
  if (id === null) return;
  const res = await ctx.client.call("editor.edit_info", { id, sql: result.sql, columns: result.columns });
  if (!res.ok) return;
  const info = res.result;
  block.prepend(editNote(info));
  if (!info.editable) return;
  grid.enableEditing({
    info,
    onSave: async (changes) => {
      if (!(await saveGridChanges(ctx, info, changes))) return;
      const fresh = await ctx.rerun(result.sql);
      if (fresh) onSaved(fresh);
    },
  });
}

/** Grade de um resultado com o aviso de linhas cortadas pelo limite. */
function resultBlock(
  result: StatementResult,
  editing?: GridEditingContext,
  onSaved?: (fresh: StatementResult) => void,
  tableName: () => string = () => t("tableExport.tables.sqlResult"),
): HTMLElement {
  if (!result.rows.length && !editing) return bindText(el("p", "diag-empty"), "sqlEditor.empty");
  const parts: HTMLElement[] = [];
  if (result.truncated) {
    parts.push(
      bind(el("p", "rules-warning sql-truncated"), (node) => {
        node.textContent = t("sqlEditor.truncatedNote", { count: formatNumber(result.rows.length) });
      }),
    );
  }
  // Exportar o resultado, com o módulo, a tabela e o SQL no topo do arquivo
  const grid = createResultGrid(result, {
    exportOrigin: () => ({
      module: t("sqlEditor.title"),
      table: tableName(),
      details: [{ label: t("tableExport.origin.sql"), value: result.sql.slice(0, 2000) }],
    }),
  });
  parts.push(grid.root);
  const block = el("div", "sql-result-block", ...parts);
  if (editing && onSaved) void attachEditing(editing, grid, block, result, onSaved);
  return block;
}

/** Aviso do comando que passou do tempo limite e segue no servidor. */
function backgroundNotice(background: BackgroundNotice): HTMLElement {
  const title = bind(el("p", "sql-background-title"), (node) => {
    node.textContent = t("sqlEditor.background.title", { limit: formatNumber(background.limit_s) });
  });
  const parts: HTMLElement[] = [title, createSqlBlock({ sql: background.sql, className: "intervention-sql" }).root];
  if (background.skipped > 0) {
    parts.push(
      bind(el("p", "sql-background-skipped"), (node) => {
        node.textContent = t("sqlEditor.background.skipped", { count: formatNumber(background.skipped) });
      }),
    );
  }
  parts.push(bindText(el("p", "muted"), "sqlEditor.background.howToStop"), bindText(el("p", "muted"), "sqlEditor.background.closeNote"));
  const notice = el("div", "sql-background rules-warning", ...parts);
  notice.setAttribute("role", "status");
  notice.dataset.job = background.job_id;
  notice.dataset.state = "running";
  return notice;
}

/** O resultado real de um comando que terminou em segundo plano. */
function backgroundResult(job: BackgroundJob): HTMLElement {
  const state = job.state === "running" ? "done" : job.state;
  const parts: HTMLElement[] = [bindText(el("p", "sql-background-title"), BACKGROUND_END[state])];
  if (job.result) {
    parts.push(statementSummary(job.result));
    if (!job.result.error && job.result.columns.length) parts.push(resultBlock(job.result));
  }
  return el("div", "sql-background-result", ...parts);
}

export function renderRun(run: EditorRunResult, editing?: GridEditingContext): HTMLElement {
  const parts: HTMLElement[] = [];
  const total = bind(el("p", "muted sql-total"), (node) => {
    node.textContent = t("sqlEditor.total", { count: formatNumber(run.results.length), ms: formatNumber(run.duration_ms) });
  });
  parts.push(total, ...run.results.map(statementSummary));
  if (run.background) parts.push(backgroundNotice(run.background));
  if (run.cancelled) parts.push(bindText(el("p", "rules-warning"), "sqlEditor.cancelledRun"));
  else if (run.stopped) parts.push(bindText(el("p", "rules-warning"), "sqlEditor.stopped"));
  // uma aba por comando que devolveu colunas; abre na do último
  const tables = run.results.filter((r) => !r.error && r.columns.length);
  if (tables.length) {
    const host = el("div", "sql-result-host");
    const show = (index: number): void => {
      const item = tables[index];
      if (!item) return;
      host.replaceChildren(
        resultBlock(
          item,
          editing,
          (fresh) => {
            tables[index] = fresh;
            show(index);
          },
          () => (tables.length > 1 ? t("tableExport.tables.sqlResultN", { n: String(index + 1) }) : t("tableExport.tables.sqlResult")),
        ),
      );
      tabs?.querySelectorAll<HTMLButtonElement>("button").forEach((b, i) => {
        b.classList.toggle("is-active", i === index);
        b.setAttribute("aria-selected", String(i === index));
        if (i === index) tabsKeys?.linkPanel(b, host);
      });
      tabsKeys?.sync();
    };
    let tabs: HTMLElement | null = null;
    let tabsKeys: TabsHandle | null = null;
    if (tables.length > 1) {
      tabs = el(
        "div",
        "diag-tabs sql-result-tabs",
        ...tables.map((_, i) => {
          const tab = bind(el("button", "diag-tab"), (node) => {
            node.textContent = t("sqlEditor.result", { n: String(i + 1) });
          });
          tab.type = "button";
          tab.setAttribute("role", "tab");
          tab.dataset.result = String(i);
          tab.addEventListener("click", () => show(i));
          return tab;
        }),
      );
      bindAttr(tabs, "aria-label", "sqlEditor.resultsLabel");
      tabsKeys = setupTabs(tabs);
      parts.push(tabs);
    }
    parts.push(host);
    show(tables.length - 1);
  }
  return el("div", "sql-results", ...parts);
}

/** Tela do editor SQL: CodeMirror com o dialeto do banco, rodar com Ctrl+Enter. */
export function createSqlEditorScreen(layout: Layout, client: BridgeClient, deps: SqlEditorDeps): SqlEditorScreen {
  const saveDelay = deps.saveDelayMs ?? 600;
  let current: number | null = null;
  let code: SqlCode | null = null;
  // a leitura do texto guardado em andamento: false = falhou (acrescentar gravaria por cima)
  let loading: Promise<boolean> = Promise.resolve(true);
  let pending: { id: number; text: string } | null = null;
  let timer: ReturnType<typeof setTimeout> | null = null;
  // conexões com o editor rodando agora (cada conexão roda uma execução por vez)
  const running = new Set<number>();
  let output: HTMLElement | null = null;
  let status: HTMLElement | null = null;
  let runButton: HTMLButtonElement | null = null;
  let modeNote: HTMLElement | null = null;
  let maxRows: number | null = null;
  // O editor de cada conexão (texto, resultados, rolagem) fica guardado enquanto o app está aberto
  interface EditorSnapshot {
    card: HTMLElement;
    noticeHost: HTMLElement;
    code: SqlCode;
    output: HTMLElement;
    status: HTMLElement;
    runButton: HTMLButtonElement;
    modeNote: HTMLElement;
  }
  const cache = createScreenCache<EditorSnapshot>();
  let currentCard: { card: HTMLElement; noticeHost: HTMLElement } | null = null;

  async function flush(): Promise<void> {
    if (timer) clearTimeout(timer);
    timer = null;
    const item = pending;
    pending = null;
    if (item) await client.call("editor.save_text", item);
  }

  function scheduleSave(id: number, text: string): void {
    pending = { id, text };
    if (timer) clearTimeout(timer);
    timer = setTimeout(() => void flush(), saveDelay);
  }

  function record(id: number | null): ConnectionRecord | undefined {
    return deps.connections().find((r) => r.id === id);
  }

  function notice(target: HTMLElement, id: number): void {
    const item = record(id);
    if (!item || deps.isOpen(id)) {
      target.hidden = true;
      target.replaceChildren();
      return;
    }
    const connect = el("button", "btn btn-primary btn-small", icon(Plug), bindText(el("span"), "sqlEditor.connect"));
    connect.type = "button";
    connect.dataset.action = "editor-connect";
    connect.addEventListener("click", () => {
      void deps.connect(id).then((ok) => {
        if (ok) notice(target, id);
      });
    });
    const text = bind(el("span"), (node) => {
      node.textContent = t("sqlEditor.notConnected", { name: item.name });
    });
    target.hidden = false;
    target.replaceChildren(text, connect);
  }

  /** Modo seguro da conexão: só leitura ou escrita com confirmação. */
  function showMode(id: number): void {
    if (!modeNote) return;
    const safe = record(id)?.safe_mode ?? true;
    modeNote.dataset.mode = safe ? "read-only" : "writable";
    modeNote.className = safe ? "muted sql-mode" : "rules-warning sql-mode";
    modeNote.textContent = t(safe ? "sqlEditor.readOnly" : "sqlEditor.writable");
  }

  async function load(id: number, noticeHost: HTMLElement): Promise<boolean> {
    current = id;
    const item = record(id);
    if (code && item) code.setDialect(item.engine);
    notice(noticeHost, id);
    showMode(id);
    const res = await client.call("editor.get_text", { id });
    // trocou de conexão enquanto lia: ignora
    if (current !== id || !code) return false;
    pending = null;
    code.setText(res.ok ? res.result.text : "");
    pending = null;
    return res.ok;
  }

  const editingContext: GridEditingContext = {
    client,
    connectionId: () => current,
    connection: () => record(current),
    rerun: async (sql) => {
      if (current === null) return null;
      const res = await client.call("editor.run", { id: current, statements: [sql], ...(maxRows ? { max_rows: maxRows } : {}) });
      const first = res.ok ? res.result.results[0] : undefined;
      if (!first || first.error) {
        if (!res.ok) showError(res.error);
        return null;
      }
      return first;
    },
  };

  // trocar a conexão ativa pela barra lateral refaz o editor no banco novo
  let syncing = false;
  layout.active.subscribe((id) => {
    if (syncing || id === null || id === current || layout.getActiveNav() !== "sql-editor") return;
    screen.show(id);
  });

  const screen: SqlEditorScreen = {
    code: () => code,
    flush,
    async append(connectionId, sql) {
      layout.setActiveNav("sql-editor");
      screen.show(connectionId);
      const loaded = await loading;
      if (!loaded || current !== connectionId || !code) {
        showToast(t("sqlEditor.appendFailed"), { kind: "error" });
        return false;
      }
      const text = code.getText().replace(/\s+$/, "");
      code.setText(text ? `${text}\n\n${sql}\n` : `${sql}\n`);
      scheduleSave(connectionId, code.getText());
      code.focus();
      return true;
    },
    show(connectionId) {
      void flush();
      if (current !== null && currentCard && code && output && status && runButton && modeNote) {
        cache.set(current, { ...currentCard, code, output, status, runButton, modeNote });
      } else {
        code?.destroy();
      }
      code = null;
      currentCard = null;
      const records = deps.connections();
      cache.keepOnly(records.map((r) => r.id));
      const want = connectionId ?? layout.active.id() ?? current;
      const snap = want !== null ? cache.get(want) : undefined;
      if (snap && records.some((r) => r.id === want)) {
        // volta ao editor como estava: texto e resultados, sem ler nada
        cache.delete(want as number);
        ({ code, output, status, runButton, modeNote } = snap);
        currentCard = { card: snap.card, noticeHost: snap.noticeHost };
        current = want;
        syncing = true;
        layout.active.set(want as number);
        syncing = false;
        layout.main.replaceChildren(snap.card);
        notice(snap.noticeHost, current as number);
        showMode(current as number);
        return;
      }
      const header = el(
        "header",
        "conn-detail-header",
        el("span", "conn-detail-icon", icon(SquareTerminal)),
        bindText(el("h2"), "sqlEditor.title"),
      );
      if (!records.length) {
        layout.main.replaceChildren(el("section", "card diag-card", header, bindText(el("p", "muted"), "sqlEditor.noConnections")));
        return;
      }
      // a conexão ativa global (escolhida na barra lateral) é a desta tela
      const wanted = connectionId ?? layout.active.id() ?? current;
      const startId = wanted !== null && records.some((r) => r.id === wanted) ? wanted : (records[0]?.id ?? 0);
      syncing = true;
      layout.active.set(startId);
      syncing = false;
      const noticeHost = el("div", "rules-warning sql-notice");
      noticeHost.hidden = true;
      const runLabel = bindText(el("span"), "sqlEditor.run");
      runButton = el("button", "btn btn-primary", icon(Play), runLabel, el("kbd", "sql-kbd", t("sqlEditor.shortcut")));
      runButton.type = "button";
      runButton.dataset.action = "run-sql";
      runButton.addEventListener("click", () => void screen.run());
      status = el("div", "conn-status");
      status.hidden = true;
      output = el("div", "sql-output");
      modeNote = bind(el("p", "muted sql-mode"), (node) => {
        if (node.dataset.mode) node.textContent = t(node.dataset.mode === "writable" ? "sqlEditor.writable" : "sqlEditor.readOnly");
      });
      const limit = el("select", "field-input");
      limit.name = "max_rows";
      const limitField = el("label", "field sql-limit", bindText(el("span", "field-label"), "sqlEditor.maxRows"), limit);
      void client.call("editor.settings", {}).then((res) => {
        if (!res.ok) return;
        maxRows = res.result.max_rows;
        limit.replaceChildren(
          ...res.result.choices.map((value) => {
            const option = el("option", undefined, formatNumber(value));
            option.value = String(value);
            return option;
          }),
        );
        limit.value = String(maxRows);
      });
      limit.addEventListener("change", () => {
        maxRows = Number(limit.value);
        void client.call("editor.set_settings", { max_rows: maxRows });
      });
      code = createSqlCode({
        dialect: record(startId)?.engine ?? "postgresql",
        placeholder: t("sqlEditor.placeholder"),
        onRun: () => void screen.run(),
        onChange: (text) => {
          if (current !== null) scheduleSave(current, text);
        },
      });
      const card = el(
        "section",
        "card diag-card sql-card",
          header,
          bindText(el("p", "muted"), "sqlEditor.intro"),
          el("div", "diag-controls sql-controls", limitField, runButton),
          noticeHost,
          modeNote,
          el("div", "sql-code-host", code.root),
          status,
          output,
      );
      card.dataset.connection = String(startId);
      layout.main.replaceChildren(card);
      currentCard = { card, noticeHost };
      loading = load(startId, noticeHost);
    },
    async run() {
      if (!code || current === null || !output || !status || !runButton || !currentCard) return null;
      const id = current;
      if (running.has(id)) return null;
      const target = code.target();
      const engine = record(id)?.engine ?? "postgresql";
      // cada execução escreve nos elementos da conexão em que começou, mesmo que o
      // usuário troque de conexão ou de tela enquanto ela roda
      const out = output;
      const st = status;
      const button = runButton;
      const card = currentCard.card;
      if (!target) {
        out.replaceChildren(bindText(el("p", "muted"), "sqlEditor.nothing"));
        return null;
      }
      const statements = splitStatements(target.text, engine).map((s) => s.text);
      if (!statements.length) {
        out.replaceChildren(bindText(el("p", "muted"), "sqlEditor.nothing"));
        return null;
      }
      running.add(id);
      button.disabled = true;
      st.hidden = true;
      const params = { id, statements, ...(maxRows ? { max_rows: maxRows } : {}) };
      let res = await trackRun(id, card, out, (runId) => client.call("editor.run", { ...params, run_id: runId }));
      if (!res.ok && res.error.code === "confirmation_required") {
        // modo seguro desligado: mostra os comandos que alteram o banco e pede confirmação
        const ok = await confirmWrites(id, res.error.details as EditorConfirmation | undefined);
        if (ok) res = await trackRun(id, card, out, (runId) => client.call("editor.run", { ...params, confirmed: true, run_id: runId }));
        else {
          running.delete(id);
          button.disabled = false;
          return null;
        }
      }
      running.delete(id);
      button.disabled = false;
      if (!res.ok) {
        showError(res.error, out, st);
        return null;
      }
      out.replaceChildren(renderRun(res.result, editingContext));
      const notice = out.querySelector<HTMLElement>(".sql-background");
      if (res.result.background && notice) followBackground(id, res.result.background, notice);
      return res.result;
    },
  };

  /** Volta ao editor da conexão (pela bandeja). */
  function openEditor(id: number): void {
    layout.setActiveNav("sql-editor");
    screen.show(id);
  }

  /**
   * o comando em segundo plano fica na bandeja, com o tempo e Parar, até o banco responder.
   * No fim o aviso no editor mostra o resultado, que também abre pelo Ver resultado.
   */
  function followBackground(id: number, background: BackgroundNotice, notice: HTMLElement): void {
    const jobId = background.job_id;
    let polling = false;
    const item = addToDock(
      {
        title: t("sqlEditor.dockTitle", { name: record(id)?.name ?? "" }),
        detail: t("sqlEditor.background.dockDetail"),
        percent: null,
        startedAt: performance.now() - background.limit_s * 1000,
      },
      () => openEditor(id),
      {
        keepOnRestore: true,
        stop: async () => {
          const res = await client.call("editor.background_cancel", { job_id: jobId });
          if (!res.ok) showToast(t("sqlEditor.stopFailed", { message: res.error.message }), { kind: "error" });
          return res.ok && res.result.sent > 0;
        },
        onDismiss: () => void client.call("editor.background_dismiss", { job_id: jobId }),
      },
    );
    const timer = setInterval(() => {
      if (polling) return;
      polling = true;
      void client.call("editor.background_get", { job_id: jobId }).then((res) => {
        polling = false;
        if (!res.ok) {
          // outro erro de ponte é passageiro: tenta de novo na próxima volta
          if (res.error.code !== "unknown_job") return;
          clearInterval(timer);
          notice.dataset.state = "lost";
          notice.replaceChildren(bindText(el("p"), "sqlEditor.background.lost"));
          item.finish("failed");
          return;
        }
        const job = res.result;
        if (job.state === "running") {
          item.update({ detail: t("sqlEditor.background.dockDetail") });
          return;
        }
        clearInterval(timer);
        notice.dataset.state = job.state;
        notice.classList.toggle("rules-warning", job.state !== "done");
        notice.replaceChildren(backgroundResult(job));
        item.finish(job.state, () => {
          openEditor(id);
          void openDialog({
            title: t("sqlEditor.background.resultTitle"),
            body: "",
            content: el("div", undefined, createSqlBlock({ sql: job.sql, className: "intervention-sql" }).root, backgroundResult(job)),
            confirm: "sqlEditor.edit.close",
          });
        });
      });
    }, BACKGROUND_POLL_MS);
  }

  /**
   * roda `task` mostrando, acima do resultado, há quanto tempo o comando roda, qual comando
   * é (quando são vários) e o botão Parar. Se o usuário sai do editor, a execução vai para a
   * bandeja do canto e o resultado fica no editor da conexão, aberto pelo "Ver resultado".
   */
  async function trackRun(
    id: number,
    card: HTMLElement,
    out: HTMLElement,
    task: (runId: string) => Promise<BridgeResult<EditorRunResult>>,
  ): Promise<BridgeResult<EditorRunResult>> {
    const runId = newRunId();
    const startedAt = performance.now();
    const spinner = el("span", "progress-spinner");
    spinner.setAttribute("aria-hidden", "true");
    const elapsed = el("span", "sql-running-time");
    const commandLabel = el("span", "muted sql-running-command");
    commandLabel.hidden = true;
    const stopLabel = bindText(el("span"), "sqlEditor.stop");
    const stop = el("button", "btn btn-small btn-danger", icon(Square), stopLabel);
    stop.type = "button";
    stop.dataset.action = "stop-sql";
    const note = bindText(el("p", "muted sql-running-note"), "sqlEditor.runningNote");
    const bar = el("div", "sql-running", el("div", "sql-running-head", spinner, elapsed, commandLabel, stop), note);
    bar.setAttribute("role", "status");
    let command: { index: number; total: number } | null = null;
    let dockItem: DockItem | null = null;
    let finished = false;

    const name = record(id)?.name ?? "";
    const detail = (): string =>
      command && command.total > 1 ? t("sqlEditor.runningCommand", { index: String(command.index), total: String(command.total) }) : "";
    const paint = (): void => {
      const secs = (performance.now() - startedAt) / 1000;
      elapsed.textContent = t("sqlEditor.runningFor", { time: formatNumber(Math.floor(secs)) });
      commandLabel.textContent = detail();
      commandLabel.hidden = commandLabel.textContent === "";
      // saiu do editor dessa conexão: a execução vai para a bandeja; voltou: sai dela
      if (!card.isConnected && !dockItem) {
        dockItem = addToDock({ title: t("sqlEditor.dockTitle", { name }), detail: detail(), percent: null, startedAt }, () => {
          dockItem = null;
          openEditor(id);
        });
      } else if (card.isConnected && dockItem) {
        dockItem.remove();
        dockItem = null;
      } else dockItem?.update({ detail: detail() });
    };
    bind(bar, paint);

    stop.addEventListener("click", () => {
      stop.disabled = true;
      stopLabel.textContent = t("sqlEditor.stopping");
      void client.call("editor.cancel", { id, run_id: runId }).then((res) => {
        if (res.ok || finished) return;
        stop.disabled = false;
        stopLabel.textContent = t("sqlEditor.stop");
        showToast(t("sqlEditor.stopFailed", { message: res.error.message }), { kind: "error" });
      });
    });

    let polling = false;
    const tick = (): void => {
      if (finished) return;
      if (!bar.isConnected && out.isConnected) out.before(bar);
      paint();
      if (polling) return;
      polling = true;
      void client.call("progress.get", { run_id: runId }).then((res) => {
        polling = false;
        const info = res.ok ? res.result : null;
        if (info?.command_total) command = { index: info.command_index ?? 1, total: info.command_total };
      });
    };
    // comando rápido não pisca a barra: ela só aparece se passar de um instante
    const first = setTimeout(tick, RUNNING_BAR_DELAY_MS);
    const timer = setInterval(tick, 1000);
    let res: BridgeResult<EditorRunResult>;
    try {
      res = await task(runId);
    } finally {
      finished = true;
      clearTimeout(first);
      clearInterval(timer);
      bar.remove();
    }
    // o que foi para segundo plano tem o próprio item na bandeja
    if (dockItem && res.ok && res.result.background) (dockItem as DockItem).remove();
    else if (dockItem) {
      const item: DockItem = dockItem;
      const ok = res.ok && res.result.results.every((r) => r.error === null);
      item.finish(ok ? "done" : "failed", () => openEditor(id));
    }
    return res;
  }

  async function confirmWrites(id: number, details: EditorConfirmation | undefined): Promise<boolean> {
    const writes = details?.statements ?? [];
    const content = el(
      "div",
      "sql-confirm-list",
      ...writes.map((sql) => createSqlBlock({ sql, expanded: true, className: "intervention-sql" }).root),
    );
    const answer = await openDialog({
      title: t("sqlEditor.confirmTitle"),
      body: t("sqlEditor.confirmBody", { count: formatNumber(writes.length), name: record(id)?.name ?? "" }),
      confirm: "sqlEditor.confirm",
      cancel: "sqlEditor.cancel",
      danger: true,
      content,
    });
    return answer === true;
  }

  function showError(error: BridgeError, out: HTMLElement | null = output, st: HTMLElement | null = status): void {
    if (!st || !out) return;
    out.replaceChildren();
    renderError(st, error);
    const host = layout.main.querySelector<HTMLElement>(".sql-notice");
    if (host && current !== null && (error.code === "not_connected" || error.code === "connection_lost")) notice(host, current);
  }

  return screen;
}
