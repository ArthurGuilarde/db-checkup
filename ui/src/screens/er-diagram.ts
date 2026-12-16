import { Network, RefreshCw, RotateCcw } from "lucide";
import type { BridgeClient } from "../bridge/client";
import type { ConnectionRecord, SchemaResult, TablesIndexesResult } from "../bridge/commands";
import { createErCanvas, type ErCanvas, type Positions } from "../components/er-canvas";
import { el } from "../components/dom";
import { isLargeSchema, mostConnected, neighborhood } from "../components/er-scope";
import { createErInspector, type ErInspector } from "../components/er-inspector";
import { createErSidebar, type ErSidebar } from "../components/er-sidebar";
import { icon } from "../components/icons";
import type { Layout } from "../components/layout";
import { bind, bindAttr, bindText, t } from "../i18n";
import { askPasswordDialog, ENGINE_LABELS, renderError } from "./connections";
import { formatDateTime, formatNumber } from "./tables-indexes";

export interface ErDiagramDeps {
  connections: () => ConnectionRecord[];
  /** Conexão ligada nesta sessão do app: lê sem pedir a senha. */
  isOpen: (id: number) => boolean;
  askPassword?: (record: ConnectionRecord) => Promise<string | null>;
  /** Abre a tela de índices do Diagnóstico filtrada nesta tabela. */
  openIndexes?: (connectionId: number, schema: string, table: string) => void;
  /** Espera antes de gravar as posições (ms). */
  saveDelayMs?: number;
}

export interface ErDiagramScreen {
  show(connectionId?: number): void;
  /** Lê de novo o esquema da conexão escolhida e redesenha. */
  refresh(): Promise<SchemaResult | null>;
  canvas(): ErCanvas | null;
  inspector(): ErInspector | null;
  /** Seleciona a tabela (`schema.tabela`) no diagrama, na lista e no painel; null limpa. */
  selectTable(key: string | null, options?: { focus?: boolean }): void;
  result(): SchemaResult | null;
  /** Grava já as posições pendentes. */
  flush(): Promise<void>;
}

/** Diagrama ER: tabelas lidas do banco num canvas navegável, com o arranjo guardado. */
export function createErDiagramScreen(layout: Layout, client: BridgeClient, deps: ErDiagramDeps): ErDiagramScreen {
  const askPassword = deps.askPassword ?? askPasswordDialog;
  const saveDelay = deps.saveDelayMs ?? 500;
  let currentId: number | null = null;
  let canvas: ErCanvas | null = null;
  let sidebar: ErSidebar | null = null;
  let inspector: ErInspector | null = null;
  // senha digitada para ler o esquema: só em memória, para ler o uso dos índices sem perguntar de novo
  let password: string | null = null;
  let usage: Promise<TablesIndexesResult | null> | null = null;
  let result: SchemaResult | null = null;
  let busy = false;
  let pending: { id: number; positions: Positions } | null = null;
  let timer: ReturnType<typeof setTimeout> | null = null;
  let status: HTMLElement | null = null;
  let summary: HTMLElement | null = null;
  let refreshButton: HTMLButtonElement | null = null;
  let hint: HTMLElement | null = null;
  // banco grande: o canvas mostra só a vizinhança de `scopeFocus`, até o usuário pedir todas
  let scopeFocus: string | null = null;
  let showAll = false;
  let scopeBar: HTMLElement | null = null;
  let allPositions: Positions = {};

  const record = (id: number | null): ConnectionRecord | undefined => deps.connections().find((r) => r.id === id);

  async function flush(): Promise<void> {
    if (timer) clearTimeout(timer);
    timer = null;
    const item = pending;
    pending = null;
    if (item) await client.call("er.save_positions", { id: item.id, positions: item.positions });
  }

  function scheduleSave(id: number, positions: Positions): void {
    pending = { id, positions };
    if (timer) clearTimeout(timer);
    timer = setTimeout(() => void flush(), saveDelay);
  }

  const scoped = (): boolean => result !== null && isLargeSchema(result.schema.tables.length) && !showAll;

  /** Desenha tudo, ou só a vizinhança da tabela de foco quando o banco é grande. */
  function applyScope(): void {
    if (!canvas || !result) return;
    const { tables, relations } = result.schema;
    if (!isLargeSchema(tables.length)) {
      canvas.setSchema(tables, relations, allPositions);
      if (scopeBar) scopeBar.hidden = true;
      return;
    }
    if (showAll) {
      canvas.setSchema(tables, relations, allPositions);
    } else {
      scopeFocus ??= mostConnected(tables, relations);
      const part = scopeFocus ? neighborhood(tables, relations, scopeFocus) : { tables: [], relations: [] };
      canvas.setSchema(part.tables, part.relations, allPositions);
      if (scopeFocus) canvas.select(scopeFocus);
    }
    renderScopeBar();
  }

  function renderScopeBar(): void {
    const bar = scopeBar;
    const data = result;
    if (!bar || !data) return;
    bar.hidden = false;
    const total = data.schema.tables.length;
    const toggle = el("button", "btn btn-small");
    toggle.type = "button";
    toggle.dataset.action = "er-scope-toggle";
    toggle.addEventListener("click", () => {
      showAll = !showAll;
      applyScope();
    });
    bind(bar, (node) => {
      const shown = showAll
        ? total
        : scopeFocus
          ? neighborhood(data.schema.tables, data.schema.relations, scopeFocus).tables.length
          : 0;
      node.replaceChildren(
        el(
          "span",
          undefined,
          showAll
            ? t("erDiagram.scope.all", { total: formatNumber(total) })
            : t("erDiagram.scope.partial", {
                shown: formatNumber(shown),
                total: formatNumber(total),
                table: scopeFocus ?? "—",
              }),
        ),
        toggle,
      );
      toggle.textContent = showAll ? t("erDiagram.scope.back") : t("erDiagram.scope.showAll");
    });
  }

  function showSummary(): void {
    if (!summary) return;
    const data = result;
    bind(summary, (node) => {
      if (!data) {
        node.textContent = "";
        return;
      }
      const counts = t("erDiagram.summary", {
        tables: formatNumber(data.schema.tables.length),
        relations: formatNumber(data.schema.relations.length),
      });
      node.textContent = `${counts} · ${t("erDiagram.readAt", { time: formatDateTime(data.read_at) })}`;
    });
  }

  async function refresh(): Promise<SchemaResult | null> {
    const id = currentId;
    const item = record(id);
    if (id === null || !item || busy || !canvas) return null;
    let typed: string | null = null;
    if (!deps.isOpen(id)) {
      typed = await askPassword(item);
      if (typed === null) return null;
    }
    busy = true;
    if (refreshButton) refreshButton.disabled = true;
    if (status) status.hidden = true;
    try {
      const res = await client.call("schema.read", typed === null ? { id } : { id, password: typed });
      if (currentId !== id || !canvas) return null;
      if (!res.ok) {
        if (status) renderError(status, res.error);
        return null;
      }
      const saved = await client.call("er.get_positions", { id });
      if (currentId !== id || !canvas) return null;
      result = res.result;
      password = typed;
      usage = null;
      allPositions = saved.ok ? (saved.result.positions as Positions) : {};
      scopeFocus = null;
      showAll = false;
      applyScope();
      sidebar?.setSchema(res.result.schema.tables, res.result.schema.relations);
      selectTable(null);
      if (hint) {
        hint.hidden = res.result.schema.tables.length > 0;
        hint.textContent = res.result.schema.tables.length ? "" : t("erDiagram.empty");
        hint.dataset.state = "empty";
      }
      if (status && res.result.schema.truncated) {
        status.className = "rules-warning";
        status.hidden = false;
        status.textContent = t("erDiagram.truncated", { count: formatNumber(res.result.schema.tables.length) });
      }
      showSummary();
      return res.result;
    } finally {
      busy = false;
      if (refreshButton) refreshButton.disabled = false;
    }
  }

  /** Uso, peso e qualidade dos índices: lido uma vez por leitura do esquema. */
  function loadUsage(): Promise<TablesIndexesResult | null> {
    const id = currentId;
    if (id === null) return Promise.resolve(null);
    usage ??= client
      .call("inventory.tables_indexes", password === null ? { id } : { id, password })
      .then((res) => (res.ok ? res.result : null));
    return usage;
  }

  function selectTable(key: string | null, options: { focus?: boolean } = {}): void {
    if (key !== null && options.focus && scoped() && key !== scopeFocus) {
      scopeFocus = key;
      applyScope();
    }
    canvas?.select(key);
    if (key !== null && options.focus) canvas?.focus(key);
    sidebar?.setSelected(key);
    const table = key === null ? undefined : result?.schema.tables.find((tb) => `${tb.schema}.${tb.name}` === key);
    if (table && result && inspector) {
      inspector.show(table, result.schema.relations);
      layout.setPanelContent(inspector.root);
      layout.setPanelOpen(true);
    } else {
      inspector?.clear();
      layout.setPanelContent(null);
    }
  }

  const screen: ErDiagramScreen = {
    inspector: () => inspector,
    selectTable,
    canvas: () => canvas,
    result: () => result,
    flush,
    refresh,
    show(connectionId) {
      void flush();
      canvas?.destroy();
      canvas = null;
      sidebar = null;
      inspector = null;
      result = null;
      password = null;
      usage = null;
      layout.setPanelContent(null);
      const records = deps.connections();
      const header = el(
        "header",
        "conn-detail-header",
        el("span", "conn-detail-icon", icon(Network)),
        bindText(el("h2"), "erDiagram.title"),
      );
      if (!records.length) {
        layout.main.replaceChildren(
          el("section", "card diag-card", header, bindText(el("p", "muted"), "erDiagram.noConnections")),
        );
        return;
      }
      const select = el("select", "field-input");
      select.name = "connection";
      for (const item of records) {
        const option = el("option", undefined, `${item.name} (${ENGINE_LABELS[item.engine]})`);
        option.value = String(item.id);
        select.append(option);
      }
      const wanted = connectionId ?? currentId;
      if (wanted !== null && records.some((r) => r.id === wanted)) select.value = String(wanted);
      currentId = Number(select.value);

      refreshButton = el("button", "btn btn-primary btn-small", icon(RefreshCw), bindText(el("span"), "erDiagram.refresh"));
      refreshButton.type = "button";
      refreshButton.dataset.action = "er-refresh";
      refreshButton.addEventListener("click", () => void refresh());
      const resetButton = el("button", "btn btn-small", icon(RotateCcw), bindText(el("span"), "erDiagram.resetLayout"));
      resetButton.type = "button";
      resetButton.dataset.action = "er-reset-layout";
      bindAttr(resetButton, "title", "erDiagram.resetLayoutHint");
      summary = el("span", "muted er-summary");
      status = el("div", "conn-status");
      status.hidden = true;
      hint = bindText(el("p", "muted er-hint"), "erDiagram.pickConnection");
      scopeBar = el("div", "rules-warning er-scope");
      scopeBar.hidden = true;

      const created = createErCanvas({
        onSelect: (key) => selectTable(key),
        onMove: (positions) => {
          allPositions = { ...allPositions, ...positions };
          if (currentId !== null) scheduleSave(currentId, allPositions);
        },
      });
      canvas = created;
      const side = createErSidebar({
        onSelect: (key) => selectTable(key, { focus: true }),
        onFilter: (matches) => created.setMatches(matches),
      });
      sidebar = side;
      inspector = createErInspector({
        onSelectTable: (key) => selectTable(key, { focus: true }),
        loadUsage,
        openIndexes: (schema, table) => {
          if (currentId !== null) deps.openIndexes?.(currentId, schema, table);
        },
      });
      resetButton.addEventListener("click", () => {
        const positions = created.resetLayout();
        allPositions = positions;
        if (currentId !== null) scheduleSave(currentId, positions);
      });

      const picker = el("label", "field er-picker", bindText(el("span", "field-label"), "erDiagram.connection"), select);
      const toolbar = el("div", "er-toolbar", header, picker, refreshButton, resetButton, summary);
      layout.main.replaceChildren(el("section", "er-screen", toolbar, status, scopeBar, hint, el("div", "er-body", side.root, created.root)));
      layout.setActiveNav("er-diagram");

      const open = (id: number): void => {
        void flush();
        currentId = id;
        result = null;
        password = null;
        usage = null;
        scopeFocus = null;
        showAll = false;
        allPositions = {};
        if (scopeBar) scopeBar.hidden = true;
        selectTable(null);
        created.setSchema([], []);
        side.setSchema([], []);
        showSummary();
        if (status) status.hidden = true;
        if (hint) {
          hint.hidden = false;
          hint.textContent = t("erDiagram.pickConnection");
          hint.dataset.state = "pick";
        }
        // conexão ligada: lê sem perguntar nada
        if (deps.isOpen(id)) void refresh();
      };
      select.addEventListener("change", () => open(Number(select.value)));
      open(currentId);
    },
  };
  return screen;
}
