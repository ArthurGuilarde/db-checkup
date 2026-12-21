import { Play, Stethoscope } from "lucide";
import type { BridgeClient } from "../bridge/client";
import type { ConnectionRecord, DiagnosticArea, DiagnosticsResult } from "../bridge/commands";
import { inspectInLayout, type InspectionItem } from "../components/inspection";
import { mayReveal } from "../components/reveal";
import { el } from "../components/dom";
import { withProgress } from "../components/progress";
import { showToast } from "../components/toast";
import { createFindingList } from "../components/finding-list";
import { setFindingExecutor } from "../components/finding-actions";
import type { FindingOptions } from "../components/finding";
import { icon } from "../components/icons";
import type { Layout } from "../components/layout";
import { renderCounterContext } from "../components/counter-context";
import { bind, bindAttr, bindText, t, type MessageKey } from "../i18n";
import { setupTabs, type TabsHandle } from "../components/tabs";
import { createPrivilegeNotice } from "../components/privilege-notice";
import { blockReason, gateControl, onPrivilegesChange } from "../components/privileges";
import { askPasswordDialog, renderError, renderRules } from "./connections";
import { ruleErrorItem } from "./rule-errors";
import { createReportExport } from "../components/report-export";
import { createRulesPackagePanel } from "./rules-package";
import { createAccessLogView, type AccessLogView } from "./access-log";
import { createServerView } from "./server";
import { createUsersView } from "./users";
import { createAccessView } from "./access";
import { createQueriesView } from "./queries";
import { createAuditView } from "./audit";
import { createListenView } from "./listen";
import { createTrackingView } from "./tracking";
import { createClientsView, type ClientsView } from "./clients";
import { createLocksView, type LocksView } from "./locks";
import { createTablesIndexesView, type TablesIndexesView } from "./tables-indexes";
import { createScreenCache } from "../components/screen-cache";

/** Abas da tela de diagnóstico: visão geral (todas as regras) e as telas de cada área. */
export type DiagnosticsTab = "overview" | "tables-indexes" | "locks" | "clients" | "access-log" | "server" | "users" | "access" | "queries" | "audit" | "listen" | "tracking";
export const TABS: DiagnosticsTab[] = ["tables-indexes", "clients", "access-log", "locks", "server", "users", "access", "queries", "audit", "listen", "tracking", "overview"];

export const AREAS: DiagnosticArea[] = [
  "indexes",
  "tables",
  "locks",
  "clients",
  "logs",
  "queries",
  "config",
  "replication",
  "disk",
  "audit",
];

export interface DiagnosticsDeps {
  askPassword: (record: ConnectionRecord) => Promise<string | null>;
  /** Imprime o HTML do relatório (testes trocam; padrão: iframe + diálogo de impressão). */
  printReport?: (html: string) => void;
  /** Abre Configurações no histórico da conexão; volta para Clientes ao salvar. */
  openSettings?: (connectionId: number) => void;
}

export interface DiagnosticsScreen {
  show(connectionId?: number, tab?: DiagnosticsTab): void;
  /** Visão de índices e tabelas da última vez que a tela foi montada (para testes). */
  tablesIndexes(): TablesIndexesView | null;
  /** Visão de bloqueios da última vez que a tela foi montada. */
  locks(): LocksView | null;
  /** Visão de clientes conectados (para testes). */
  clients(): ClientsView | null;
  /** Visão de logs de acesso (para testes). */
  accessLog(): AccessLogView | null;
  run(connectionId: number, area: DiagnosticArea | null): Promise<DiagnosticsResult | null>;
}

/** Resultado do diagnóstico: aviso do pacote, resumo, regras que falharam e achados. */
export function renderResult(result: DiagnosticsResult, findingOptions: FindingOptions = {}): HTMLElement {
  const summary = el("p", "diag-summary");
  bind(summary, (node) => {
    node.textContent = t("diagnostics.summary", {
      findings: String(result.findings.length),
      rules: String(result.rules_run),
      ms: String(result.duration_ms),
    });
  });
  const parts: HTMLElement[] = [
    ...(result.context ? [renderCounterContext(result.context, result.findings)] : []),
    el("p", "diag-rules", el("span", "muted", `${result.version.display} · `), renderRules(result.rules)),
    summary,
  ];
  if (result.errors.length) {
    parts.push(
      el(
        "section",
        "diag-errors",
        bindText(el("h3"), "diagnostics.errorsTitle"),
        el("ul", undefined, ...result.errors.map(ruleErrorItem)),
      ),
    );
  }
  if (result.findings.length) {
    parts.push(createFindingList(result.findings, findingOptions));
  } else if (!result.errors.length) {
    parts.push(bindText(el("p", "diag-empty"), result.rules_run ? "diagnostics.none" : "diagnostics.noRules"));
  }
  const root = el("div", "diag-result", ...parts);
  return root;
}

/** Tela montada de uma conexão, guardada em memória. */
interface DiagEntry {
  card: HTMLElement;
  tables: TablesIndexesView;
  locks: LocksView;
  clients: ClientsView;
  accessLog: AccessLogView;
  /** Mostra de novo, sem ler o banco; `tab` troca a aba aberta. */
  enter(tab?: DiagnosticsTab): void;
  /** Para as leituras periódicas desta conexão (conexão apagada). */
  stop(): void;
}

/** Tela de diagnóstico: escolhe conexão e área, roda e mostra os achados. */
export function createDiagnosticsScreen(
  layout: Layout,
  client: BridgeClient,
  connections: () => ConnectionRecord[],
  deps: Partial<DiagnosticsDeps> = {},
): DiagnosticsScreen {
  const askPassword = deps.askPassword ?? askPasswordDialog;
  let lastConnection: number | null = null;
  let lastTab: DiagnosticsTab = "tables-indexes";
  let tablesView: TablesIndexesView | null = null;
  let locksView: LocksView | null = null;
  let clientsView: ClientsView | null = null;
  let accessLogView: AccessLogView | null = null;
  // Cada conexão guarda a tela montada (abas, filtros, resultados) enquanto o app está aberto
  const cache = createScreenCache<DiagEntry>();

  // trocar a conexão ativa pela barra lateral refaz esta tela no banco novo
  let syncing = false;
  layout.active.subscribe((id) => {
    if (syncing || id === null || id === lastConnection || layout.getActiveNav() !== "diagnostics") return;
    screen.show(id, lastTab);
  });

  const screen: DiagnosticsScreen = {
    tablesIndexes: () => tablesView,
    locks: () => locksView,
    clients: () => clientsView,
    accessLog: () => accessLogView,
    show(connectionId, tab) {
      const records = connections();
      const header = el(
        "header",
        "conn-detail-header",
        el("span", "conn-detail-icon", icon(Stethoscope)),
        bindText(el("h2"), "diagnostics.title"),
      );
      const rulesPanel = createRulesPackagePanel(client);
      void rulesPanel.refresh();
      // Sai da tela montada: o estado fica guardado e as leituras periódicas seguem
      tablesView = null;
      locksView = null;
      clientsView = null;
      accessLogView = null;
      cache.keepOnly(
        records.map((r) => r.id),
        (dropped) => dropped.stop(),
      );
      if (!records.length) {
        layout.main.replaceChildren(
          el(
            "section",
            "card diag-card",
            header,
            bindText(el("p", "muted"), "diagnostics.noConnections"),
            rulesPanel.root,
          ),
        );
        return;
      }
      // A conexão ativa global (escolhida na barra lateral) é a desta tela
      const wanted = connectionId ?? layout.active.id() ?? lastConnection;
      lastConnection = wanted !== null && records.some((r) => r.id === wanted) ? wanted : (records[0]?.id ?? 0);
      syncing = true;
      layout.active.set(lastConnection);
      syncing = false;
      const connId = lastConnection;
      const selected = (): number => connId;
      const cached = cache.get(connId);
      if (cached) {
        // Volta à tela como estava, sem ler de novo
        tablesView = cached.tables;
        locksView = cached.locks;
        clientsView = cached.clients;
        accessLogView = cached.accessLog;
        layout.main.replaceChildren(cached.card);
        cached.enter(tab);
        return;
      }

      // a Inspeção só muda por ação do usuário na aba visível. Abas escondidas (Sessões e
      // Bloqueios se atualizam sozinhas em segundo plano) não trocam o que o painel mostra, e uma
      // atualização automática só refaz a Inspeção que a própria aba pôs lá e que segue no painel.
      let entryTab: DiagnosticsTab = lastTab;
      let cardRoot: HTMLElement | null = null;
      let shown: { tab: DiagnosticsTab; node: HTMLElement } | null = null;
      const inspectFrom =
        (tab: DiagnosticsTab) =>
        (build: (() => InspectionItem) | null): void => {
          if (tab !== entryTab || !cardRoot || !layout.main.contains(cardRoot)) return;
          const automatic = !mayReveal();
          if (automatic && !(shown?.tab === tab && layout.panel.contains(shown.node))) return;
          const node = inspectInLayout(layout, build);
          shown = node ? { tab, node } : null;
        };

      // Visão geral: escolhe a área e roda as regras
      const area = el("select", "field-input");
      area.name = "area";
      const all = bindText(el("option"), "diagnostics.allAreas");
      all.value = "";
      area.append(all);
      for (const value of AREAS) {
        const option = bindText(el("option"), `diagnostics.areas.${value}` as MessageKey);
        option.value = value;
        area.append(option);
      }
      const status = el("div", "conn-status");
      status.hidden = true;
      const output = el("div", "diag-output");
      const runLabel = bindText(el("span"), "diagnostics.run");
      const runButton = el("button", "btn btn-primary", icon(Play), runLabel);
      runButton.type = "button";
      runButton.dataset.action = "run-diagnostics";
      runButton.addEventListener("click", () => {
        void (async () => {
          runButton.disabled = true;
          bindText(runLabel, "diagnostics.running");
          status.hidden = true;
          output.replaceChildren();
          const result = await run(selected(), (area.value || null) as DiagnosticArea | null, status);
          runButton.disabled = false;
          bindText(runLabel, "diagnostics.run");
          if (result) {
            output.replaceChildren(
              renderResult(result, {
                // do achado para o mesmo objeto no inventário
                openInventory: (target) => {
                  selectTab("tables-indexes");
                  view.focusTable(target.schema, target.table);
                },
              }),
            );
          }
        })();
      });
      const field = (label: MessageKey, control: HTMLElement): HTMLElement =>
        el("label", "field", bindText(el("span", "field-label"), label), control);
      // cada aba diz o que mostra e leva à outra
      const scopeNote = (text: MessageKey, linkLabel: MessageKey, target: DiagnosticsTab): HTMLElement => {
        const link = el("button", "btn btn-small diag-scope-link", bindText(el("span"), linkLabel));
        link.type = "button";
        link.dataset.action = `go-${target}`;
        link.addEventListener("click", () => selectTab(target));
        return el("p", "diag-scope", bindText(el("span"), text), link);
      };
      const overview = el(
        "div",
        "diag-panel",
        scopeNote("diagnostics.overviewScope", "diagnostics.goInventory", "tables-indexes"),
        bindText(el("p", "muted"), "diagnostics.intro"),
        el("div", "diag-controls", field("diagnostics.area", area), runButton),
        status,
        output,
      );

      // Índices e tabelas
      const view = createTablesIndexesView(client, {
        connectionId: () => selected(),
        connection: (id) => connections().find((r) => r.id === id),
        askPassword,
        inspect: inspectFrom("tables-indexes"),
        // do inventário para os achados do mesmo objeto na Visão geral
        openFindings: (schema, table) => {
          selectTab("overview");
          const node = [...output.querySelectorAll<HTMLElement>(".finding")].find(
            (n) => n.dataset.schema === schema && n.dataset.table === table,
          );
          if (!node) {
            showToast(t("diagnostics.noFindingsForTable", { table: `${schema}.${table}` }), { kind: "info" });
            return;
          }
          if (!node.classList.contains("finding-open")) node.querySelector<HTMLElement>(".finding-toggle")?.click();
          node.classList.add("finding-flash");
          if (typeof node.scrollIntoView === "function") node.scrollIntoView({ block: "center" });
        },
      });
      tablesView = view;

      // Bloqueios
      const locks = createLocksView(client, {
        connectionId: () => selected(),
        connection: (id) => connections().find((r) => r.id === id),
        askPassword,
        inspect: inspectFrom("locks"),
        background: layout.background,
      });
      locksView = locks;

      // Clientes conectados
      const clientsTab = createClientsView(client, {
        connectionId: () => selected(),
        connection: (id) => connections().find((r) => r.id === id),
        askPassword,
        inspect: inspectFrom("clients"),
        ...(deps.openSettings ? { openSettings: deps.openSettings } : {}),
        background: layout.background,
        openTracking: (trackingId) => openTracking(trackingId),
      });
      clientsView = clientsTab;

      // Logs de acesso
      const accessTab = createAccessLogView(client, {
        connectionId: () => selected(),
        connection: (id) => connections().find((r) => r.id === id),
        askPassword,
        inspect: inspectFrom("access-log"),
      });
      accessLogView = accessTab;

      // Servidor: limites, uso e pico de conexões
      const serverTab = createServerView(client, {
        connectionId: () => selected(),
        connection: (id) => connections().find((r) => r.id === id),
        askPassword,
      });

      // Usuários: atividade das contas e conexões derrubadas
      const usersTab = createUsersView(client, {
        connectionId: () => selected(),
        connection: (id) => connections().find((r) => r.id === id),
        askPassword,
        inspect: inspectFrom("users"),
        // leva para Sessões com o histórico deste usuário aberto
        openHistory: (user) => {
          selectTab("clients");
          void clientsTab.openUserHistory(user);
        },
      });

      // Acessos: usuários, grupos e as ações pelo fluxo de intervenção
      const accessPanel = createAccessView(client, {
        connectionId: () => selected(),
        connection: (id) => connections().find((r) => r.id === id),
        askPassword,
        inspect: inspectFrom("access"),
        // leva para Sessões com o histórico deste usuário aberto
        openHistory: (user) => {
          selectTab("clients");
          void clientsTab.openUserHistory(user);
        },
      });

      // Consultas mais pesadas: top N geral ou por tabela
      const queriesTab = createQueriesView(client, {
        connectionId: () => selected(),
        connection: (id) => connections().find((r) => r.id === id),
        askPassword,
        inspect: inspectFrom("queries"),
        openTracking: (trackingId) => openTracking(trackingId),
      });

      // Acompanhar consulta: versões de uma consulta marcada e o gráfico de cada execução
      const trackingTab = createTrackingView(client, {
        connectionId: () => selected(),
        connection: (id) => connections().find((r) => r.id === id),
        askPassword,
        openQueries: (table) => {
          selectTab("queries");
          if (table !== null) void queriesTab.focusTable(table);
        },
      });
      /** Depois de criar um acompanhamento: abre a aba Acompanhar nele. */
      const openTracking = (trackingId: number): void => {
        selectTab("tracking");
        void trackingTab.select(trackingId);
      };

      // Auditoria: prontidão das cinco perguntas
      const auditTab = createAuditView(client, {
        connectionId: () => selected(),
        connection: (id) => connections().find((r) => r.id === id),
        askPassword,
        ...(deps.printReport ? { printHtml: deps.printReport } : {}),
      });

      // Escuta de um conjunto de tabelas
      const listenTab = createListenView(client, {
        connectionId: () => selected(),
        connection: (id) => connections().find((r) => r.id === id),
        askPassword,
        ...(deps.printReport ? { printHtml: deps.printReport } : {}),
      });

      const panels: Record<DiagnosticsTab, HTMLElement> = {
        overview,
        "tables-indexes": el(
          "div",
          "diag-panel",
          scopeNote("diagnostics.inventoryScope", "diagnostics.goOverview", "overview"),
          view.root,
        ),
        locks: el("div", "diag-panel", locks.root),
        clients: el("div", "diag-panel", clientsTab.root),
        "access-log": el("div", "diag-panel", accessTab.root),
        server: el("div", "diag-panel", serverTab.root),
        users: el("div", "diag-panel", usersTab.root),
        access: el("div", "diag-panel", accessPanel.root),
        queries: el("div", "diag-panel", queriesTab.root),
        audit: el("div", "diag-panel", auditTab.root),
        listen: el("div", "diag-panel", listenTab.root),
        tracking: el("div", "diag-panel", trackingTab.root),
      };
      const tabButtons = TABS.map((value) => {
        const button = bindText(el("button", "diag-tab"), `diagnostics.tabs.${value}` as MessageKey);
        button.type = "button";
        button.dataset.tab = value;
        button.setAttribute("role", "tab");
        button.addEventListener("click", () => selectTab(value));
        return button;
      });
      // Aba que o usuário do banco não pode usar fica opaca, com o motivo, e não abre
      for (const button of tabButtons) {
        const value = button.dataset.tab as DiagnosticsTab;
        gateControl(button, selected, (id) => blockReason(id, value));
        // aviso de recurso parcial no topo da aba
        panels[value].prepend(createPrivilegeNotice(selected, value));
      }
      const blocked = (value: DiagnosticsTab): boolean => blockReason(selected(), value) !== null;
      /** A aba pedida, ou a primeira liberada quando ela está bloqueada (aba salva, última aba). */
      const available = (value: DiagnosticsTab): DiagnosticsTab =>
        blocked(value) ? (TABS.find((candidate) => !blocked(candidate)) ?? value) : value;
      let tabsKeys: TabsHandle | null = null;
      // Abas já abertas nesta tela: ao voltar a ela não lêem de novo
      const opened = new Set<DiagnosticsTab>();
      const selectTab = (requested: DiagnosticsTab, revisit = false): void => {
        const value = available(requested);
        lastTab = value;
        entryTab = value;
        const again = revisit && opened.has(value);
        opened.add(value);
        for (const button of tabButtons) {
          button.setAttribute("aria-selected", String(button.dataset.tab === value));
        }
        tabsKeys?.sync();
        for (const [key, panel] of Object.entries(panels)) panel.hidden = key !== value;
        // cada aba de área lê sozinha na primeira vez; bloqueios só se atualizam com a aba aberta
        if (value === "tables-indexes" && !view.result()) void view.refresh();
        // O log muda a cada acesso: relê sempre que a aba é aberta
        if (value === "access-log" && !again) void accessTab.refresh();
        // limites e conexões também mudam: relê ao abrir a aba
        if (value === "server" && !again) void serverTab.refresh();
        if (value === "users" && !again) void usersTab.refresh();
        if (value === "access" && !again) void accessPanel.refresh();
        if (value === "queries" && !queriesTab.result()) void queriesTab.refresh();
        if (value === "audit" && !auditTab.result()) void auditTab.refresh();
        // a escuta grava sozinha: relê os conjuntos ao abrir a aba
        if (value === "listen" && !again) void listenTab.refresh();
        // as execuções chegam sozinhas junto da amostragem: relê ao abrir a aba
        if (value === "tracking" && !again) void trackingTab.refresh();
        // o relatório por aba ainda não cobre as consultas pesadas
        reportExport.root.hidden = value === "queries" || value === "audit" || value === "listen" || value === "tracking" || value === "access";
        // O pacote de regras é assunto dos achados: nas outras abas só atrapalha
        rulesPanel.root.hidden = value !== "overview";
        if (value === "locks") {
          if (!locks.result()) void locks.refresh();
        }
        // clientes: lê ao abrir e se atualiza sozinho só com a aba aberta
        if (value === "clients") {
          if (!again || !clientsTab.result()) void clientsTab.refresh();
          clientsTab.start();
        }
      };
      const reportExport = createReportExport(client, {
        connectionId: () => selected(),
        connection: (id) => connections().find((r) => r.id === id),
        tab: () => entryTab,
        askPassword,
        ...(deps.printReport ? { printHtml: deps.printReport } : {}),
      });
      // Exportar e imprimir ficam no cabeçalho, ao lado do título, e não numa linha solta
      header.append(reportExport.root);
      const tabs = el("div", "diag-tabs", ...tabButtons);
      bindAttr(tabs, "aria-label", "diagnostics.tabsLabel");
      tabsKeys = setupTabs(tabs);
      for (const button of tabButtons) tabsKeys.linkPanel(button, panels[button.dataset.tab as DiagnosticsTab]);
      const card = el("section", "card diag-card", header, tabs, ...Object.values(panels), rulesPanel.root);
      card.dataset.connection = String(selected());
      cardRoot = card;
      layout.main.replaceChildren(card);
      // Botão Executar dos achados: depois de alterar o banco, relê a aba aberta
      const installExecutor = (): void => setFindingExecutor({
        client,
        connectionId: () => selected(),
        connection: (id) => connections().find((r) => r.id === id),
        askPassword,
        onDone: () => {
          if (entryTab === "overview") runButton.click();
          if (entryTab === "tables-indexes") void view.refresh();
          if (entryTab === "locks") void locks.refresh();
          if (entryTab === "clients") void clientsTab.refresh();
          if (entryTab === "access-log") void accessTab.refresh();
          if (entryTab === "server") void serverTab.refresh();
          if (entryTab === "users") void usersTab.refresh();
          if (entryTab === "access") void accessPanel.refresh();
          if (entryTab === "queries") void queriesTab.refresh();
          if (entryTab === "audit") void auditTab.refresh();
          if (entryTab === "listen") void listenTab.refresh();
          if (entryTab === "tracking") void trackingTab.refresh();
        },
      });
      installExecutor();
      // o relatório chegou depois de a tela abrir: se a aba aberta está bloqueada, vai para a primeira livre
      onPrivilegesChange(() => {
        if (layout.main.contains(card) && blocked(entryTab)) selectTab(entryTab, true);
      });
      const entry: DiagEntry = {
        card,
        tables: view,
        locks,
        clients: clientsTab,
        accessLog: accessTab,
        enter(next) {
          installExecutor();
          layout.setPanelContent(null);
          selectTab(next ?? entryTab, true);
        },
        stop() {
          locks.stop();
          clientsTab.stop();
        },
      };
      cache.set(connId, entry);
      selectTab(tab ?? lastTab);
    },
    run: (connectionId, area) => run(connectionId, area),
  };

  async function run(
    connectionId: number,
    area: DiagnosticArea | null,
    status?: HTMLElement,
  ): Promise<DiagnosticsResult | null> {
    lastConnection = connectionId;
    const call = (params: { password?: string }): ReturnType<typeof client.call<"diagnostics.run">> =>
      status
        ? withProgress(client, status, (run_id) => client.call("diagnostics.run", { id: connectionId, area, run_id, ...params }))
        : client.call("diagnostics.run", { id: connectionId, area, ...params });
    let res = await call({});
    if (!res.ok && res.error.code === "password_required") {
      const record = connections().find((r) => r.id === connectionId);
      const password = record ? await askPassword(record) : null;
      if (password === null) return null;
      res = await call({ password });
    }
    if (res.ok && res.result.cancelled) showToast(t("progress.cancelledNote"), { kind: "warning" });
    if (!res.ok) {
      if (status) renderError(status, res.error);
      return null;
    }
    return res.result;
  }

  return screen;
}
