import "./styles/theme.css";
import "./styles/layout.css";
import "./styles/toast.css";
import "./styles/background.css";
import "./styles/language.css";
import "./styles/connections.css";
import "./styles/diagnostics.css";
import "./styles/access-matrix.css";
import "./styles/grid.css";
import "./styles/tracking.css";
import "./styles/inspection.css";
import "./styles/sql-editor.css";
import "./styles/er-diagram.css";
import "./styles/table-editor.css";
import "./styles/compare.css";
import "./styles/settings.css";
import "./styles/privileges.css";
import "./styles/rhythm.css";
import { ClientErrorCode, type BridgeClient, type BridgeError } from "./bridge/client";
import { chooseLanguage } from "./components/language";
import { createLayout, type Layout } from "./components/layout";
import { watchConnectionLost } from "./components/live";
import { configureTableExport } from "./components/table-export";
import { showToast } from "./components/toast";
import { createCompareScreen, type CompareScreen } from "./screens/compare";
import { createConnectionsScreen, type ConnectionsScreen } from "./screens/connections";
import { createDiagnosticsScreen, type DiagnosticsDeps, type DiagnosticsScreen } from "./screens/diagnostics";
import { createErDiagramScreen, type ErDiagramScreen } from "./screens/er-diagram";
import { createActionsScreen, type ActionsScreen } from "./screens/actions";
import { createSettingsScreen, type SettingsScreen } from "./screens/settings";
import { createSqlEditorScreen, type SqlEditorScreen } from "./screens/sql-editor";
import { isLanguage, setLanguage, systemLanguage, t, type Language } from "./i18n";

export const APP_NAME = "DB-Checkup";

/** Mostra um erro da ponte ao usuário, sem derrubar a interface. */
export function notifyBridgeError(error: BridgeError): void {
  if (error.code === ClientErrorCode.unavailable) {
    showToast(t("bridge.unavailable"), { kind: "warning" });
    return;
  }
  showToast(error.message, { kind: "error", durationMs: 8000 });
}

/** Troca o idioma na hora e salva a escolha no Python. */
export async function changeLanguage(client: BridgeClient, language: Language): Promise<void> {
  setLanguage(language);
  const res = await client.call("settings.set_language", { language });
  if (!res.ok) {
    showToast(t("language.saveFailed", { message: res.error.message }), { kind: "error" });
  }
}

/** Monta a interface dentro do elemento raiz. */
export function renderApp(root: HTMLElement, client?: BridgeClient): Layout {
  const layout = createLayout({
    onLanguageSelect: (language) => {
      if (client) void changeLanguage(client, language);
      else setLanguage(language);
    },
  });
  root.replaceChildren(layout.root);
  return layout;
}

/** Busca dados iniciais no Python pela ponte. */
export async function loadAppInfo(layout: Layout, client: BridgeClient): Promise<void> {
  const res = await client.call("app.info");
  if (res.ok) {
    layout.setVersion(res.result.version);
  } else {
    notifyBridgeError(res.error);
  }
}

/**
 * Aplica o idioma salvo. No primeiro uso (nada salvo), pede a escolha ao usuário.
 * Sem ponte (interface aberta fora do app), usa o idioma do sistema.
 */
export async function initLanguage(
  client: BridgeClient,
  ask: (preselected: Language) => Promise<Language> = chooseLanguage,
): Promise<Language> {
  const res = await client.call("settings.get");
  if (!res.ok) {
    const fallback = systemLanguage();
    setLanguage(fallback);
    if (res.error.code !== ClientErrorCode.unavailable) notifyBridgeError(res.error);
    return fallback;
  }
  if (isLanguage(res.result.language)) {
    setLanguage(res.result.language);
    return res.result.language;
  }
  const suggested = systemLanguage();
  setLanguage(suggested);
  const chosen = await ask(suggested);
  await changeLanguage(client, chosen);
  return chosen;
}

/** Monta a tela de conexões, a primeira depois do idioma. */
export async function startConnections(
  layout: Layout,
  client: BridgeClient,
  onOpened?: (id: number) => void,
): Promise<ConnectionsScreen> {
  const screen = createConnectionsScreen(layout, client, onOpened ? { onOpened } : {});
  // "Criar conexão" abre o formulário; o destaque do topo leva à tela de Conexões
  layout.connectionsNav.addEventListener("click", () => screen.showForm());
  layout.sidebar.addEventListener("open-connections", () => screen.showWelcome());
  await screen.refresh();
  screen.showWelcome();
  return screen;
}

/** Tela de diagnóstico no item "Diagnósticos" da navegação. */
export function startDiagnostics(
  layout: Layout,
  client: BridgeClient,
  connections: ConnectionsScreen,
  deps: Partial<DiagnosticsDeps> = {},
): DiagnosticsScreen {
  const screen = createDiagnosticsScreen(layout, client, () => connections.records(), deps);
  layout.sidebar
    .querySelector('[data-nav="diagnostics"]')
    ?.addEventListener("click", () => screen.show());
  return screen;
}

/** Editor SQL no item "Editor SQL" da navegação. */
export function startSqlEditor(layout: Layout, client: BridgeClient, connections: ConnectionsScreen): SqlEditorScreen {
  const screen = createSqlEditorScreen(layout, client, {
    connections: () => connections.records(),
    isOpen: (id) => connections.isOpen(id),
    connect: async (id) => (await connections.open(id)) !== null,
  });
  layout.sidebar.querySelector('[data-nav="sql-editor"]')?.addEventListener("click", () => {
    screen.show();
  });
  return screen;
}

/** Diagrama ER no item "Diagrama ER" da navegação. */
export function startErDiagram(
  layout: Layout,
  client: BridgeClient,
  connections: ConnectionsScreen,
  diagnostics: DiagnosticsScreen,
  sqlEditor?: SqlEditorScreen,
): ErDiagramScreen {
  const screen = createErDiagramScreen(layout, client, {
    connect: async (id) => (await connections.open(id)) !== null,
    ...(sqlEditor ? { openSql: (id: number, sql: string) => void sqlEditor.append(id, sql) } : {}),
    connections: () => connections.records(),
    isOpen: (id) => connections.isOpen(id),
    // do painel da tabela para a tela de índices do Diagnóstico, já filtrada nela
    openIndexes: (id, schema, table) => {
      layout.setActiveNav("diagnostics");
      diagnostics.show(id, "tables-indexes");
      diagnostics.tablesIndexes()?.focusTable(schema, table);
    },
  });
  layout.sidebar.querySelector('[data-nav="er-diagram"]')?.addEventListener("click", () => {
    screen.show();
  });
  return screen;
}

/** Comparativa no item "Comparativa" da navegação. */
export function startCompare(layout: Layout, client: BridgeClient): CompareScreen {
  const screen = createCompareScreen(layout, client);
  layout.sidebar.querySelector('[data-nav="compare"]')?.addEventListener("click", () => {
    void screen.show();
  });
  return screen;
}

/** Histórico de ações no item "Histórico de ações" da navegação. */
export function startActions(layout: Layout, client: BridgeClient, connections: ConnectionsScreen): ActionsScreen {
  const screen = createActionsScreen(layout, client, () => connections.records());
  layout.sidebar.querySelector('[data-nav="actions"]')?.addEventListener("click", () => {
    void screen.show();
  });
  return screen;
}

/** Configurações no item "Configurações" da navegação. */
export function startSettings(layout: Layout, client: BridgeClient, connections: ConnectionsScreen): SettingsScreen {
  const screen = createSettingsScreen(layout, client, () => connections.records());
  layout.sidebar.querySelector('[data-nav="settings"]')?.addEventListener("click", () => {
    void screen.show();
  });
  return screen;
}

/** Inicia o app: interface, idioma, dados iniciais e conexões. */
export async function startApp(root: HTMLElement, bridgeClient: BridgeClient): Promise<Layout> {
  // toda resposta connection_lost desliga a conexão na interface
  const client = watchConnectionLost(bridgeClient);
  const layout = renderApp(root, client);
  // Toda grade exporta pelo mesmo cliente e cita a conexão ativa no arquivo
  configureTableExport({ client, activeConnection: () => layout.active.info()?.name ?? null });
  await initLanguage(client);
  await loadAppInfo(layout, client);
  let diagnostics: DiagnosticsScreen | null = null;
  // Conectar deu certo: vai direto ao diagnóstico com a conexão escolhida
  const connections = await startConnections(layout, client, (id) => {
    layout.setActiveNav("diagnostics");
    diagnostics?.show(id);
  });
  let settings: SettingsScreen | null = null;
  diagnostics = startDiagnostics(layout, client, connections, {
    // Configurar histórico (Clientes) abre Configurações na conexão e volta para Clientes ao salvar
    openSettings: (id) => {
      void settings?.show({
        connectionId: id,
        returnTo: () => {
          layout.setActiveNav("diagnostics");
          diagnostics?.show(id, "clients");
        },
      });
    },
  });
  const sqlEditor = startSqlEditor(layout, client, connections);
  startErDiagram(layout, client, connections, diagnostics, sqlEditor);
  startCompare(layout, client);
  startActions(layout, client, connections);
  settings = startSettings(layout, client, connections);
  return layout;
}
