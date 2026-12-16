import { Play, Stethoscope } from "lucide";
import type { BridgeClient } from "../bridge/client";
import type { ConnectionRecord, DiagnosticArea, DiagnosticsResult } from "../bridge/commands";
import { el } from "../components/dom";
import { createFinding } from "../components/finding";
import { setFindingExecutor } from "../components/finding-actions";
import { icon } from "../components/icons";
import type { Layout } from "../components/layout";
import { bind, bindText, t, type MessageKey } from "../i18n";
import { askPasswordDialog, ENGINE_LABELS, renderError, renderRules } from "./connections";
import { ruleErrorItem } from "./rule-errors";
import { createReportExport } from "../components/report-export";
import { createRulesPackagePanel } from "./rules-package";
import { createAccessLogView, type AccessLogView } from "./access-log";
import { createClientsView, type ClientsView } from "./clients";
import { createLocksView, type LocksView } from "./locks";
import { createTablesIndexesView, type TablesIndexesView } from "./tables-indexes";

/** Abas da tela de diagnóstico: visão geral (todas as regras) e as telas de cada área. */
export type DiagnosticsTab = "overview" | "tables-indexes" | "locks" | "clients" | "access-log";
export const TABS: DiagnosticsTab[] = ["overview", "tables-indexes", "locks", "clients", "access-log"];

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
];

export interface DiagnosticsDeps {
  askPassword: (record: ConnectionRecord) => Promise<string | null>;
  /** Imprime o HTML do relatório (testes trocam; padrão: iframe + diálogo de impressão). */
  printReport?: (html: string) => void;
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
export function renderResult(result: DiagnosticsResult): HTMLElement {
  const summary = el("p", "diag-summary");
  bind(summary, (node) => {
    node.textContent = t("diagnostics.summary", {
      findings: String(result.findings.length),
      rules: String(result.rules_run),
      ms: String(result.duration_ms),
    });
  });
  const parts: HTMLElement[] = [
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
    parts.push(el("div", "diag-findings", ...result.findings.map((finding) => createFinding(finding))));
  } else if (!result.errors.length) {
    parts.push(bindText(el("p", "diag-empty"), result.rules_run ? "diagnostics.none" : "diagnostics.noRules"));
  }
  const root = el("div", "diag-result", ...parts);
  return root;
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
  let lastTab: DiagnosticsTab = "overview";
  let tablesView: TablesIndexesView | null = null;
  let locksView: LocksView | null = null;
  let clientsView: ClientsView | null = null;
  let accessLogView: AccessLogView | null = null;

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
      tablesView = null;
      locksView?.stop();
      locksView = null;
      clientsView?.stop();
      clientsView = null;
      accessLogView = null;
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
      const select = el("select", "field-input");
      select.name = "connection";
      for (const record of records) {
        const option = el("option", undefined, `${record.name} (${ENGINE_LABELS[record.engine]})`);
        option.value = String(record.id);
        select.append(option);
      }
      const wanted = connectionId ?? lastConnection;
      if (wanted !== null && records.some((r) => r.id === wanted)) select.value = String(wanted);
      lastConnection = Number(select.value);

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
          const result = await run(Number(select.value), (area.value || null) as DiagnosticArea | null, status);
          runButton.disabled = false;
          bindText(runLabel, "diagnostics.run");
          if (result) output.replaceChildren(renderResult(result));
        })();
      });
      const field = (label: MessageKey, control: HTMLElement): HTMLElement =>
        el("label", "field", bindText(el("span", "field-label"), label), control);
      const overview = el(
        "div",
        "diag-panel",
        bindText(el("p", "muted"), "diagnostics.intro"),
        el("div", "diag-controls", field("diagnostics.area", area), runButton),
        status,
        output,
      );

      // Índices e tabelas
      const view = createTablesIndexesView(client, {
        connectionId: () => Number(select.value),
        connection: (id) => connections().find((r) => r.id === id),
        askPassword,
      });
      tablesView = view;

      // Bloqueios
      const locks = createLocksView(client, {
        connectionId: () => Number(select.value),
        connection: (id) => connections().find((r) => r.id === id),
        askPassword,
      });
      locksView = locks;

      // Clientes conectados
      const clientsTab = createClientsView(client, {
        connectionId: () => Number(select.value),
        connection: (id) => connections().find((r) => r.id === id),
        askPassword,
      });
      clientsView = clientsTab;

      // Logs de acesso
      const accessTab = createAccessLogView(client, {
        connectionId: () => Number(select.value),
        connection: (id) => connections().find((r) => r.id === id),
        askPassword,
      });
      accessLogView = accessTab;

      const panels: Record<DiagnosticsTab, HTMLElement> = {
        overview,
        "tables-indexes": el("div", "diag-panel", view.root),
        locks: el("div", "diag-panel", locks.root),
        clients: el("div", "diag-panel", clientsTab.root),
        "access-log": el("div", "diag-panel", accessTab.root),
      };
      const tabButtons = TABS.map((value) => {
        const button = bindText(el("button", "diag-tab"), `diagnostics.tabs.${value}` as MessageKey);
        button.type = "button";
        button.dataset.tab = value;
        button.setAttribute("role", "tab");
        button.addEventListener("click", () => selectTab(value));
        return button;
      });
      const selectTab = (value: DiagnosticsTab): void => {
        lastTab = value;
        for (const button of tabButtons) {
          button.setAttribute("aria-selected", String(button.dataset.tab === value));
        }
        for (const [key, panel] of Object.entries(panels)) panel.hidden = key !== value;
        // cada aba de área lê sozinha na primeira vez; bloqueios só se atualizam com a aba aberta
        if (value === "tables-indexes" && !view.result()) void view.refresh();
        // o log muda a cada acesso: relê sempre que a aba é aberta
        if (value === "access-log") void accessTab.refresh();
        if (value === "locks") {
          if (!locks.result()) void locks.refresh();
        } else {
          locks.stop();
        }
        // clientes: lê ao abrir e se atualiza sozinho só com a aba aberta
        if (value === "clients") {
          void clientsTab.refresh();
          clientsTab.start();
        } else {
          clientsTab.stop();
        }
      };
      select.addEventListener("change", () => {
        lastConnection = Number(select.value);
        output.replaceChildren();
        status.hidden = true;
        view.reset();
        locks.reset();
        clientsTab.reset();
        accessTab.reset();
        if (lastTab === "tables-indexes") void view.refresh();
        if (lastTab === "locks") void locks.refresh();
        if (lastTab === "access-log") void accessTab.refresh();
        if (lastTab === "clients") {
          void clientsTab.refresh();
          clientsTab.start();
        }
      });

      const reportExport = createReportExport(client, {
        connectionId: () => Number(select.value),
        connection: (id) => connections().find((r) => r.id === id),
        tab: () => lastTab,
        askPassword,
        ...(deps.printReport ? { printHtml: deps.printReport } : {}),
      });
      const tabs = el("div", "diag-tabs", ...tabButtons, reportExport.root);
      tabs.setAttribute("role", "tablist");
      layout.main.replaceChildren(
        el(
          "section",
          "card diag-card",
          header,
          el("div", "diag-connection", field("diagnostics.connection", select)),
          tabs,
          ...Object.values(panels),
          rulesPanel.root,
        ),
      );
      // Botão Executar dos achados: depois de alterar o banco, relê a aba aberta
      setFindingExecutor({
        client,
        connectionId: () => Number(select.value),
        connection: (id) => connections().find((r) => r.id === id),
        askPassword,
        onDone: () => {
          if (lastTab === "overview") runButton.click();
          if (lastTab === "tables-indexes") void view.refresh();
          if (lastTab === "locks") void locks.refresh();
          if (lastTab === "clients") void clientsTab.refresh();
          if (lastTab === "access-log") void accessTab.refresh();
        },
      });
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
    let res = await client.call("diagnostics.run", { id: connectionId, area });
    if (!res.ok && res.error.code === "password_required") {
      const record = connections().find((r) => r.id === connectionId);
      const password = record ? await askPassword(record) : null;
      if (password === null) return null;
      res = await client.call("diagnostics.run", { id: connectionId, area, password });
    }
    if (!res.ok) {
      if (status) renderError(status, res.error);
      return null;
    }
    return res.result;
  }

  return screen;
}
