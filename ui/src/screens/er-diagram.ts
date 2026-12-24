import { Network, RefreshCw, RotateCcw } from "lucide";
import type { BridgeClient } from "../bridge/client";
import type { ConnectionRecord, SchemaEdge, SchemaNamesResult, SchemaResult, SchemaTable, TablesIndexesResult } from "../bridge/commands";
import { createErCanvas, type ErCanvas, type Positions } from "../components/er-canvas";
import { el } from "../components/dom";
import { isLargeSchema, mostConnected, neighborhood } from "../components/er-scope";
import { clampDepth, lineage, LINEAGE_DIRECTIONS, MAX_LINEAGE_DEPTH, MIN_LINEAGE_DEPTH, type LineageDirection } from "../components/er-lineage";
import { createErInspector, type ErInspector } from "../components/er-inspector";
import { attachSideResizer } from "../components/side-resizer";
import { openTableEditor } from "../components/table-editor";
import { showToast } from "../components/toast";
import { createErSidebar, type ErSidebar } from "../components/er-sidebar";
import { createLoadingArea, errorMessage, type LoadingArea } from "../components/loading";
import { createTableTree, treeKey, type TableTree, type TableTreeNames } from "../components/table-tree";
import { icon } from "../components/icons";
import { createScreenCache } from "../components/screen-cache";
import type { Layout } from "../components/layout";
import { bind, bindAttr, bindText, t } from "../i18n";
import { askPasswordDialog, renderError } from "./connections";
import { formatDateTime, formatNumber } from "./tables-indexes";

/** Tempo limite da leitura do esquema (ms). */
const LOAD_TIMEOUT_MS = 120_000;

export interface ErDiagramDeps {
  connections: () => ConnectionRecord[];
  /** Conexão ligada nesta sessão do app: lê sem pedir a senha. */
  isOpen: (id: number) => boolean;
  askPassword?: (record: ConnectionRecord) => Promise<string | null>;
  /** Abre a tela de índices do Diagnóstico filtrada nesta tabela. */
  openIndexes?: (connectionId: number, schema: string, table: string) => void;
  /** Leva o SQL do editor de tabela ao Editor SQL da conexão. */
  openSql?: (connectionId: number, sql: string) => void;
  /** Liga a conexão que o editor de tabela precisa. */
  connect?: (connectionId: number) => Promise<boolean>;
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
  let tree: TableTree | null = null;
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
  // O diagrama abre em branco, com esta mensagem no canvas, até o usuário marcar e clicar em Atualizar
  let blank: HTMLElement | null = null;
  let loadingArea: LoadingArea | null = null;
  // Banco grande: o canvas mostra só a vizinhança de `scopeFocus`, até o usuário pedir todas
  let scopeFocus: string | null = null;
  let showAll = false;
  let scopeBar: HTMLElement | null = null;
  // A linhagem anda um salto por vez pelas FKs do banco (consulta leve), não só pelas marcadas,
  // e lê as colunas só das tabelas alcançadas; `linData` é o que ela desenha
  let linData: SchemaResult["schema"] | null = null;
  let edgeCache = new Map<string, SchemaEdge[]>();
  let linToken = 0;
  // Saltos sempre à vista: 0 = desligado; com 1..5, escolher uma tabela já mostra as ligadas
  let linDepth = 0;
  let linDirection: LineageDirection = "both";
  // a árvore já recebeu os nomes do banco: a marcação dela é a que vale no Atualizar
  let treeHasNames = false;
  // a leitura foi só das tabelas marcadas (há mais tabelas no banco)
  let markedOnly = false;
  let allPositions: Positions = {};
  // Linhagem: só a tabela de foco e as alcançadas por até `depth` saltos de FK
  let lin: { focus: string; depth: number; direction: LineageDirection } | null = null;
  let picked: string | null = null;
  let lineageBar: HTMLElement | null = null;

  // O diagrama de cada conexão (desenho, seleção, linhagem, escopo) fica guardado enquanto o app está aberto
  interface ErSnapshot {
    root: HTMLElement;
    canvas: ErCanvas | null;
    sidebar: ErSidebar | null;
    tree: TableTree | null;
    inspector: ErInspector | null;
    password: string | null;
    usage: Promise<TablesIndexesResult | null> | null;
    result: SchemaResult;
    status: HTMLElement | null;
    summary: HTMLElement | null;
    refreshButton: HTMLButtonElement | null;
    hint: HTMLElement | null;
    blank: HTMLElement | null;
    loadingArea: LoadingArea | null;
    scopeFocus: string | null;
    showAll: boolean;
    scopeBar: HTMLElement | null;
    allPositions: Positions;
    lin: { focus: string; depth: number; direction: LineageDirection } | null;
    picked: string | null;
    lineageBar: HTMLElement | null;
    linData: SchemaResult["schema"] | null;
    edgeCache: Map<string, SchemaEdge[]>;
    linDepth: number;
    linDirection: LineageDirection;
    /** A tabela foi alterada com este diagrama guardado: redesenhar ao voltar. */
    stale?: boolean;
  }
  const cache = createScreenCache<ErSnapshot>();
  let screenRootEl: HTMLElement | null = null;

  /** Guarda o diagrama da conexão que está na tela (só se já foi lido) antes de sair dele. */
  function stash(): void {
    if (currentId === null || !screenRootEl || !result) return;
    cache.set(currentId, {
      root: screenRootEl,
      canvas, sidebar, tree, inspector, password, usage, result, status, summary, refreshButton, hint, blank,
      loadingArea, scopeFocus, showAll, scopeBar, allPositions, lin, picked, lineageBar,
      linData, edgeCache, linDepth, linDirection,
    });
  }

  function restore(snap: ErSnapshot): void {
    ({ canvas, sidebar, tree, inspector, password, usage, status, summary, refreshButton, hint, blank, loadingArea, scopeFocus, showAll, scopeBar, allPositions, lin, picked, lineageBar, linData, edgeCache, linDepth, linDirection } = snap);
    result = snap.result;
    screenRootEl = snap.root;
  }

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

  const graph = (): SchemaResult["schema"] | null => (lin ? linData : null) ?? result?.schema ?? null;

  const edgeKeys = (edge: SchemaEdge): [string, string] => [
    treeKey(edge.child_schema, edge.child_table),
    treeKey(edge.parent_schema, edge.parent_table),
  ];

  /**
   * Liga a linhagem a partir de `focus`. Anda salto a salto pelas FKs declaradas (só as pontas,
   * consulta leve e guardada por tabela) e depois lê colunas e relações só das tabelas alcançadas.
   * Sem a consulta de vizinhos (erro ou banco antigo), segue só pelas tabelas já lidas.
   */
  async function runLineage(focus: string): Promise<void> {
    const id = currentId;
    const item = record(id);
    const area = loadingArea;
    if (!result || id === null || !item || !area || linDepth < MIN_LINEAGE_DEPTH) return;
    const depth = linDepth;
    const direction = linDirection;
    lin = { focus, depth, direction };
    const token = ++linToken;
    const stale = (): boolean => token !== linToken || currentId !== id || !lin;
    const typed = { value: password };
    const reached = new Set<string>([focus]);
    let frontier = [focus];
    let fallback = false;
    area.start();
    try {
      for (let hop = 1; hop <= depth && frontier.length; hop += 1) {
        const step = hop;
        area.setStep(() => t("erDiagram.lineage.step", { hop: String(step) }));
        const need = frontier.filter((key) => !edgeCache.has(key));
        if (need.length) {
          const res = await callAsking(item, "schema.neighbors", { tables: need }, typed);
          if (stale()) return;
          if (res === null || !res.ok) {
            fallback = true;
            break;
          }
          for (const key of need) edgeCache.set(key, []);
          for (const edge of (res.result as { edges: SchemaEdge[] }).edges) {
            const [child, parent] = edgeKeys(edge);
            if (need.includes(child)) edgeCache.get(child)?.push(edge);
            if (parent !== child && need.includes(parent)) edgeCache.get(parent)?.push(edge);
          }
        }
        const next: string[] = [];
        for (const key of frontier) {
          for (const edge of edgeCache.get(key) ?? []) {
            const [child, parent] = edgeKeys(edge);
            const others: string[] = [];
            if (direction !== "referenced" && child === key) others.push(parent);
            if (direction !== "references" && parent === key) others.push(child);
            for (const other of others) {
              if (!reached.has(other)) {
                reached.add(other);
                next.push(other);
              }
            }
          }
        }
        frontier = next;
      }
      if (fallback) {
        linData = null;
      } else {
        const loaded = linData ?? result.schema;
        const have = new Set(loaded.tables.map((tb) => treeKey(tb.schema, tb.name)));
        if ([...reached].every((key) => have.has(key))) {
          linData = loaded;
        } else {
          area.setStep(() => t("erDiagram.loadStep.columns"));
          const res = (await callAsking(item, "schema.read", { tables: [...reached] }, typed)) as
            | { ok: true; result: SchemaResult }
            | { ok: false }
            | null;
          if (stale()) return;
          linData = res?.ok ? res.result.schema : null;
        }
      }
      if (typed.value !== null) password = typed.value;
      area.done();
      applyScope();
      if (picked !== null) selectTable(picked);
    } catch (error) {
      if (!stale()) area.fail(errorMessage(error));
    }
  }

  /** Liga, muda ou desliga a linhagem conforme Saltos e Direção. */
  function syncLineage(): void {
    if (linDepth < MIN_LINEAGE_DEPTH) {
      linToken += 1;
      lin = null;
      if (result) sidebar?.setSchema(result.schema.tables, result.schema.relations);
      applyScope();
      renderLineageBar();
      if (picked !== null) selectTable(picked);
      return;
    }
    const only = result?.schema.tables.length === 1 ? result.schema.tables[0] : undefined;
    const focus = lin?.focus ?? picked ?? (only ? treeKey(only.schema, only.name) : null);
    renderLineageBar();
    if (focus !== null) void runLineage(focus);
  }

  /** Desenha tudo, ou só a vizinhança da tabela de foco quando o banco é grande. */
  function applyScope(): void {
    if (!canvas || !result) return;
    const { tables, relations } = result.schema;
    if (lin) {
      const base = graph() ?? result.schema;
      const found = lineage(base.tables, base.relations, lin.focus, lin.depth, lin.direction);
      canvas.setSchema(found.tables, found.relations, allPositions);
      sidebar?.setSchema(found.tables, found.relations);
      canvas.setBadges(new Map([...found.distances].map(([key, hops]) => [key, String(hops)])));
      canvas.select(lin.focus);
      if (scopeBar) scopeBar.hidden = true;
      renderLineageBar();
      return;
    }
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

  function renderLineageBar(): void {
    const bar = lineageBar;
    if (!bar) return;
    const start = bar.querySelector<HTMLElement>('[data-action="er-lineage-start"]');
    const back = bar.querySelector<HTMLElement>('[data-action="er-lineage-back"]');
    const legend = bar.querySelector<HTMLElement>(".er-lineage-legend");
    const summaryNode = bar.querySelector<HTMLElement>(".er-lineage-summary");
    const depthSelect = bar.querySelector<HTMLSelectElement>('[name="er-lineage-depth"]');
    const directionSelect = bar.querySelector<HTMLSelectElement>('[name="er-lineage-direction"]');
    if (!start || !back || !legend || !summaryNode || !depthSelect || !directionSelect) return;
    depthSelect.value = String(linDepth);
    directionSelect.value = linDirection;
    directionSelect.disabled = linDepth < MIN_LINEAGE_DEPTH;
    back.hidden = lin === null;
    legend.hidden = lin === null;
    // com a linhagem ligada, escolher outra tabela oferece partir dela
    const other = lin !== null && picked !== null && picked !== lin.focus ? picked : null;
    start.hidden = other === null;
    if (other !== null) bind(start, (node) => (node.textContent = t("erDiagram.lineage.start", { table: other })));
    if (lin && result) {
      const base = graph() ?? result.schema;
      const shown = lineage(base.tables, base.relations, lin.focus, lin.depth, lin.direction).tables.length;
      const focus = lin.focus;
      const depth = lin.depth;
      bind(summaryNode, (node) => {
        const text = t("erDiagram.lineage.summary", { shown: formatNumber(shown), table: focus, depth: String(depth) });
        node.textContent = shown <= 1 ? `${text} · ${t("erDiagram.lineage.noFk")}` : text;
      });
    } else {
      const off = linDepth < MIN_LINEAGE_DEPTH;
      bind(summaryNode, (node) => (node.textContent = t(off ? "erDiagram.lineage.offHint" : "erDiagram.lineage.pickHint")));
    }
  }

  function buildLineageBar(): HTMLElement {
    const start = el("button", "btn btn-small");
    start.type = "button";
    start.dataset.action = "er-lineage-start";
    start.hidden = true;
    start.addEventListener("click", () => {
      if (!picked || linDepth < MIN_LINEAGE_DEPTH) return;
      void runLineage(picked);
    });
    const depthSelect = el("select", "field-input");
    depthSelect.name = "er-lineage-depth";
    const off = new Option("", "0");
    bind(off, (node) => (node.textContent = t("erDiagram.lineage.off")));
    depthSelect.append(off);
    for (let n = MIN_LINEAGE_DEPTH; n <= MAX_LINEAGE_DEPTH; n += 1) depthSelect.append(new Option(String(n), String(n)));
    const directionSelect = el("select", "field-input");
    directionSelect.name = "er-lineage-direction";
    for (const direction of LINEAGE_DIRECTIONS) {
      const option = new Option("", direction);
      bind(option, (node) => (node.textContent = t(`erDiagram.lineage.${direction}`)));
      directionSelect.append(option);
    }
    // Mudar Saltos ou Direção já redesenha, sem Atualizar
    const change = (): void => {
      const depth = Number(depthSelect.value);
      linDepth = depth >= MIN_LINEAGE_DEPTH ? clampDepth(depth) : 0;
      linDirection = directionSelect.value as LineageDirection;
      syncLineage();
    };
    depthSelect.addEventListener("change", change);
    directionSelect.addEventListener("change", change);
    const back = bindText(el("button", "btn btn-small"), "erDiagram.lineage.back");
    back.type = "button";
    back.dataset.action = "er-lineage-back";
    back.hidden = true;
    back.addEventListener("click", () => {
      linDepth = 0;
      syncLineage();
    });
    const depthLabel = el("label", "er-lineage-field", bindText(el("span"), "erDiagram.lineage.depth"), depthSelect);
    const directionLabel = el("label", "er-lineage-field", bindText(el("span"), "erDiagram.lineage.direction"), directionSelect);
    const legend = bindText(el("span", "muted er-lineage-legend"), "erDiagram.lineage.legend");
    legend.hidden = true;
    const controls = el("div", "er-lineage-controls", depthLabel, directionLabel, el("span", "er-lineage-summary"), start, legend, back);
    return el("div", "er-lineage", controls);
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

  function showSummary(onlyMarked = false): void {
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
      const scope = onlyMarked ? ` · ${t("erDiagram.onlyMarked", { total: formatNumber(data.schema.total_tables) })}` : "";
      node.textContent = `${counts}${scope} · ${t("erDiagram.readAt", { time: formatDateTime(data.read_at) })}`;
    });
  }

  /** Chamada que pede a senha só se Python não achar nenhuma; a digitada vale para as próximas. */
  async function callAsking<K extends "schema.names" | "schema.read" | "schema.neighbors">(
    item: ConnectionRecord,
    command: K,
    extra: Record<string, unknown>,
    typedRef: { value: string | null },
  ): Promise<Awaited<ReturnType<BridgeClient["call"]>> | null> {
    const params = (): Record<string, unknown> => ({ id: item.id, ...extra, ...(typedRef.value === null ? {} : { password: typedRef.value }) });
    let res = await client.call(command, params() as never);
    if (!res.ok && res.error.code === "password_required") {
      typedRef.value = await askPassword(item);
      if (typedRef.value === null) return null;
      res = await client.call(command, params() as never);
    }
    return res;
  }

  /** o que a árvore marcou, só as tabelas que ainda existem no banco; vazio lê tudo. */
  function chosenTables(saved: string[], names: TableTreeNames | null): string[] {
    if (!names) return saved;
    const exists = new Set(names.schemas.flatMap((sc) => sc.tables.map((tb) => treeKey(sc.name, tb))));
    return saved.filter((key) => exists.has(key));
  }

  function showOmitted(data: SchemaResult): void {
    if (!status) return;
    const { omitted, total_tables: total } = data.schema;
    if (!data.schema.truncated || !omitted) return;
    status.className = "rules-warning";
    status.hidden = false;
    status.textContent = t("erDiagram.truncated", {
      count: formatNumber(data.schema.tables.length),
      omitted: formatNumber(omitted),
      total: formatNumber(total),
    });
  }

  /** canvas em branco com a mensagem de escolher na árvore (ou o diagrama, quando há o que mostrar). */
  function setBlank(on: boolean): void {
    if (blank) blank.hidden = !on;
    canvas?.root.toggleAttribute("data-blank", on);
    if (sidebar) sidebar.root.hidden = on;
  }

  /** ao abrir, lê só os nomes para a árvore e a marcação lembrada; o esquema espera o Atualizar. */
  async function loadNames(): Promise<void> {
    const id = currentId;
    const item = record(id);
    const target = tree;
    if (id === null || !item || !target) return;
    const typed = { value: password };
    const [namesRes, savedSel] = await Promise.all([
      callAsking(item, "schema.names", {}, typed),
      client.call("er.get_selection", { id }),
    ]);
    if (currentId !== id || tree !== target || result !== null) return;
    if (typed.value !== null) password = typed.value;
    target.setSelected(savedSel.ok ? savedSel.result.tables : []);
    if (namesRes?.ok) {
      target.setNames((namesRes.result as SchemaNamesResult).names);
      treeHasNames = true;
    }
    else if (namesRes && !namesRes.ok && status) renderError(status, namesRes.error as never);
  }

  async function refresh(): Promise<SchemaResult | null> {
    const id = currentId;
    const item = record(id);
    const area = loadingArea;
    if (id === null || !item || busy || !canvas || !area) return null;
    busy = true;
    if (refreshButton) refreshButton.disabled = true;
    if (status) status.hidden = true;
    const typed = { value: password };
    area.start();
    area.setStep(() => t("erDiagram.loadStep.tables"));
    const mine = area.generation();
    const stale = (): boolean => currentId !== id || !canvas || loadingArea !== area || area.generation() !== mine;
    try {
      // etapa 1 (tabelas): só os nomes, para a árvore e para saber o que existe; a marcação é lembrada
      const [namesRes, savedSel] = await Promise.all([
        callAsking(item, "schema.names", {}, typed),
        client.call("er.get_selection", { id }),
      ]);
      if (stale()) return null;
      if (namesRes === null) {
        area.done();
        return null;
      }
      const names = namesRes.ok ? (namesRes.result as SchemaNamesResult).names : null;
      // Vale o que está marcado na árvore agora; antes da árvore ter nomes, a marcação lembrada
      const treeReady = tree !== null && treeHasNames;
      const marked = treeReady && tree ? tree.selected() : savedSel.ok ? savedSel.result.tables : [];
      if (tree) {
        tree.setSelected(marked);
        if (names) {
          tree.setNames(names);
          treeHasNames = true;
        }
      }
      const chosen = chosenTables(marked, names);
      if (!chosen.length) {
        // Nada marcado não lê o banco inteiro: o diagrama fica em branco, pedindo a escolha
        result = null;
        lin = null;
        linData = null;
        password = typed.value;
        canvas.setSchema([], []);
        sidebar?.setSchema([], []);
        selectTable(null);
        setBlank(true);
        showSummary();
        area.done();
        return null;
      }
      // etapa 2 (colunas e FKs): o banco responde de uma vez, só das tabelas marcadas
      area.setStep(() => t("erDiagram.loadStep.columns"));
      const res = (await callAsking(item, "schema.read", chosen.length ? { tables: chosen } : {}, typed)) as
        | { ok: true; result: SchemaResult }
        | { ok: false; error: { code: string; message: string; details?: unknown } }
        | null;
      if (stale()) return null;
      if (res === null) {
        area.done();
        return null;
      }
      if (!res.ok) {
        area.done();
        if (status) renderError(status, res.error as never);
        return null;
      }
      const saved = await client.call("er.get_positions", { id });
      if (stale()) return null;
      // etapa 3: desenhar as tabelas e as relações
      area.setStep(() => t("erDiagram.loadStep.draw"));
      result = res.result;
      password = typed.value;
      usage = null;
      allPositions = saved.ok ? (saved.result.positions as Positions) : {};
      scopeFocus = null;
      showAll = false;
      // Atualizar mantém Saltos e Direção e refaz a linhagem da mesma tabela, com FKs relidas
      const keepFocus = lin?.focus ?? null;
      lin = null;
      linToken += 1;
      linData = null;
      edgeCache = new Map();
      markedOnly = chosen.length > 0 && chosen.length < (names?.schemas.reduce((sum, sc) => sum + sc.tables.length, 0) ?? Infinity);
      applyScope();
      sidebar?.setSchema(res.result.schema.tables, res.result.schema.relations);
      setBlank(false);
      selectTable(null);
      if (hint) {
        hint.hidden = res.result.schema.tables.length > 0;
        hint.textContent = res.result.schema.tables.length ? "" : t("erDiagram.empty");
        hint.dataset.state = "empty";
      }
      showOmitted(res.result);
      showSummary(markedOnly);
      area.done();
      renderLineageBar();
      if (linDepth >= MIN_LINEAGE_DEPTH) {
        const only = res.result.schema.tables.length === 1 ? res.result.schema.tables[0] : undefined;
        const focus = keepFocus ?? (only ? treeKey(only.schema, only.name) : null);
        if (focus !== null) void runLineage(focus);
      }
      return res.result;
    } catch (error) {
      if (!stale()) area.fail(errorMessage(error));
      return null;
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

  /** depois de alterar, relê só esta tabela e redesenha sem mexer em posição, zoom e seleção. */
  async function reloadTable(id: number, schema: string, name: string): Promise<void> {
    const item = record(id);
    const snap = currentId === id ? null : cache.get(id);
    const before = snap ? snap.result : currentId === id ? result : null;
    if (!item || !before) return;
    const typed = { value: snap ? snap.password : password };
    const key = treeKey(schema, name);
    const res = await callAsking(item, "schema.read", { tables: [key] }, typed);
    const read = res?.ok
      ? (res.result as SchemaResult).schema.tables.find((tb) => tb.schema === schema && tb.name === name)
      : undefined;
    if (!read) {
      showToast(t("erTable.reloadFailed"), { kind: "warning" });
      return;
    }
    // lida sozinha, a tabela vem sem as chaves que ligam às outras: vale a marca que já estava na tela
    const old = before.schema.tables.find((tb) => tb.schema === schema && tb.name === name);
    const foreign = new Set(old?.columns.filter((c) => c.is_foreign).map((c) => c.name));
    const fresh: SchemaTable = { ...read, columns: read.columns.map((c) => ({ ...c, is_foreign: c.is_foreign || foreign.has(c.name) })) };
    const swap = (tables: SchemaTable[]): SchemaTable[] => tables.map((tb) => (tb.schema === schema && tb.name === name ? fresh : tb));
    // a conexão na tela pode ter mudado enquanto lia
    const stored = currentId === id ? null : cache.get(id);
    if (stored) {
      stored.result = { ...stored.result, schema: { ...stored.result.schema, tables: swap(stored.result.schema.tables) } };
      if (stored.linData) stored.linData = { ...stored.linData, tables: swap(stored.linData.tables) };
      stored.usage = null;
      stored.stale = true;
      return;
    }
    if (currentId !== id || !result) return;
    result = { ...result, schema: { ...result.schema, tables: swap(result.schema.tables) } };
    if (linData) linData = { ...linData, tables: swap(linData.tables) };
    usage = null;
    redraw();
  }

  function redraw(): void {
    if (!canvas || !result) return;
    const view = canvas.view();
    allPositions = { ...allPositions, ...canvas.positions() };
    applyScope();
    if (!lin) sidebar?.setSchema(result.schema.tables, result.schema.relations);
    canvas.setView(view);
    canvas.select(picked);
    sidebar?.setSelected(picked);
    const data = graph();
    const table = data?.tables.find((tb) => treeKey(tb.schema, tb.name) === picked);
    if (table && data) inspector?.show(table, data.relations);
  }

  function editTable(table: SchemaTable, start: { column?: string; newIndex?: boolean }): void {
    const id = currentId;
    const item = record(id);
    if (id === null || !item) return;
    const connect = deps.connect;
    openTableEditor(client, {
      connection: item,
      schema: table.schema,
      table: table.name,
      ...start,
      ...(deps.openSql ? { openSql: (sql: string) => deps.openSql?.(id, sql) } : {}),
      ...(connect ? { connect: () => connect(id) } : {}),
      onChanged: () => void reloadTable(id, table.schema, table.name),
    });
  }

  function selectTable(key: string | null, options: { focus?: boolean } = {}): void {
    picked = key;
    renderLineageBar();
    // Com Saltos ligado e sem linhagem ainda, escolher a tabela já mostra as ligadas a ela
    if (key !== null && !lin && linDepth >= MIN_LINEAGE_DEPTH && result) {
      void runLineage(key);
    }
    if (key !== null && options.focus && scoped() && key !== scopeFocus) {
      scopeFocus = key;
      applyScope();
    }
    canvas?.select(key);
    if (key !== null && options.focus) canvas?.focus(key);
    sidebar?.setSelected(key);
    // Na linhagem, as tabelas e relações vêm do que ela leu (inclusive as não marcadas)
    const data = graph();
    const table = key === null ? undefined : data?.tables.find((tb) => `${tb.schema}.${tb.name}` === key);
    if (table && data && inspector) {
      inspector.show(table, data.relations);
      layout.setPanelContent(inspector.root);
      layout.setPanelOpen(true);
    } else {
      inspector?.clear();
      layout.setPanelContent(null);
    }
  }

  // trocar a conexão ativa pela barra lateral refaz o diagrama no banco novo
  let syncing = false;
  layout.active.subscribe((id) => {
    if (syncing || id === null || id === currentId || layout.getActiveNav() !== "er-diagram") return;
    screen.show(id);
  });

  const screen: ErDiagramScreen = {
    inspector: () => inspector,
    selectTable,
    canvas: () => canvas,
    result: () => result,
    flush,
    refresh,
    show(connectionId) {
      void flush();
      stash();
      const records0 = deps.connections();
      cache.keepOnly(records0.map((r) => r.id));
      const want = connectionId ?? layout.active.id() ?? currentId;
      const snap = want !== null ? cache.get(want) : undefined;
      if (snap && records0.some((r) => r.id === want)) {
        // volta ao diagrama como estava, sem ler o banco
        currentId = want;
        cache.delete(want as number);
        restore(snap);
        syncing = true;
        layout.active.set(want as number);
        syncing = false;
        layout.main.replaceChildren(snap.root);
        layout.setActiveNav("er-diagram");
        layout.setPanelContent(null);
        if (snap.stale) redraw();
        if (picked !== null) selectTable(picked);
        return;
      }
      if (canvas && currentId !== null && !cache.has(currentId)) canvas.destroy();
      canvas = null;
      sidebar = null;
      tree = null;
      inspector = null;
      result = null;
      password = null;
      usage = null;
      lin = null;
      picked = null;
      linData = null;
      edgeCache = new Map();
      linToken += 1;
      linDepth = 0;
      linDirection = "both";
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
      // a conexão ativa global (escolhida na barra lateral) é a desta tela
      const wanted = connectionId ?? layout.active.id() ?? currentId;
      currentId = wanted !== null && records.some((r) => r.id === wanted) ? wanted : (records[0]?.id ?? 0);
      syncing = true;
      layout.active.set(currentId);
      syncing = false;

      refreshButton = el("button", "btn btn-primary", icon(RefreshCw), bindText(el("span"), "erDiagram.refresh"));
      refreshButton.type = "button";
      refreshButton.dataset.action = "er-refresh";
      refreshButton.addEventListener("click", () => void refresh());
      const resetButton = el("button", "btn", icon(RotateCcw), bindText(el("span"), "erDiagram.resetLayout"));
      resetButton.type = "button";
      resetButton.dataset.action = "er-reset-layout";
      bindAttr(resetButton, "title", "erDiagram.resetLayoutHint");
      summary = el("span", "muted er-summary");
      status = el("div", "conn-status");
      status.hidden = true;
      hint = bindText(el("p", "muted er-hint"), "erDiagram.pickConnection");
      scopeBar = el("div", "rules-warning er-scope");
      scopeBar.hidden = true;
      lineageBar = buildLineageBar();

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
      tree = createTableTree({
        onChange: (tables) => {
          if (currentId !== null) void client.call("er.save_selection", { id: currentId, tables });
        },
      });
      // A árvore fica sempre à vista; a lista das tabelas do diagrama só aparece depois da leitura
      const picker = el("section", "er-tree-box", bindText(el("h3", "er-tree-title"), "tableTree.title"), tree.root);
      treeHasNames = false;
      inspector = createErInspector({
        onSelectTable: (key) => selectTable(key, { focus: true }),
        loadUsage,
        onEditTable: (table, column) => editTable(table, column === undefined ? {} : { column }),
        onCreateIndex: (table) => editTable(table, { newIndex: true }),
        // a amostra é da conexão deste diagrama, não da que estiver na tela depois
        loadSample: (schema, table) => client.call("schema.sample", { id: currentId ?? 0, schema, table }),
        openIndexes: (schema, table) => {
          if (currentId !== null) deps.openIndexes?.(currentId, schema, table);
        },
      });
      resetButton.addEventListener("click", () => {
        const positions = created.resetLayout();
        allPositions = positions;
        if (currentId !== null) scheduleSave(currentId, positions);
      });

      loadingArea?.destroy();
      const area = createLoadingArea({ timeoutMs: LOAD_TIMEOUT_MS, onRetry: () => void refresh() });
      area.root.classList.add("er-loading");
      area.content.classList.add("er-loading-content");
      loadingArea = area;
      blank = bindText(el("p", "er-blank"), "erDiagram.start");
      created.root.append(blank);
      const sideColumn = el("div", "er-side-column", picker, side.root);
      attachSideResizer(sideColumn, "er-side-width"); // nomes longos cabem alargando a coluna
      area.content.append(sideColumn, created.root);
      const toolbar = el("div", "er-toolbar", header, summary, resetButton, refreshButton);
      const screenRoot = el("section", "er-screen", toolbar, status, scopeBar, lineageBar, hint, el("div", "er-body", area.root));
      screenRoot.dataset.connection = String(currentId);
      layout.main.replaceChildren(screenRoot);
      screenRootEl = screenRoot;
      layout.setActiveNav("er-diagram");

      const open = (id: number): void => {
        void flush();
        currentId = id;
        result = null;
        password = null;
        usage = null;
        scopeFocus = null;
        showAll = false;
        lin = null;
        allPositions = {};
        if (scopeBar) scopeBar.hidden = true;
        selectTable(null);
        tree?.setNames(null);
        tree?.setSelected([]);
        created.setSchema([], []);
        side.setSchema([], []);
        showSummary();
        if (status) status.hidden = true;
        if (hint) {
          hint.hidden = true;
          hint.textContent = "";
        }
        setBlank(true);
        // Abre em branco; só os nomes da árvore são lidos (sem perguntar a senha se houver no cofre)
        void loadNames();
      };
      open(currentId);
    },
  };
  return screen;
}
