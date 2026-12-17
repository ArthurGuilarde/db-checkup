import { Activity, Columns2, Database, History, Maximize2, Minimize2, Network, PanelLeft, PanelRight, Plus, Settings, SquareTerminal, Stethoscope, X } from "lucide";
import type { IconNode } from "lucide";
import { bind, bindAttr, bindText, t, type Language, type MessageKey } from "../i18n";
import { createActiveConnection, type ActiveConnection } from "./active-connection";
import { el } from "./dom";
import { icon } from "./icons";
import { createLanguageSwitch } from "./language";
import { loadPref, savePref } from "./prefs";
import { fillTemplate, techName } from "./tech";

/** Abaixo desta largura (px) o layout fica estreito: menu em ícones e Inspeção sobreposta. */
export const NARROW_PX = 1100;

export interface Layout {
  root: HTMLElement;
  sidebar: HTMLElement;
  /** Botão "Criar conexão", do bloco de cima da barra lateral. */
  connectionsNav: HTMLButtonElement;
  main: HTMLElement;
  panel: HTMLElement;
  setPanelOpen(open: boolean): void;
  isPanelOpen(): boolean;
  /** Menu lateral recolhido para uma barra só com ícones. */
  setSidebarCollapsed(collapsed: boolean): void;
  isSidebarCollapsed(): boolean;
  /** Modo tela cheia (conteúdo ocupa todo o espaço) ou janela (largura limitada). */
  setFullWidth(full: boolean): void;
  isFullWidth(): boolean;
  /** Põe o conteúdo de uma tela no painel de inspeção; null volta à mensagem padrão. */
  setPanelContent(content: HTMLElement | null): void;
  setVersion(version: string): void;
  /** Marca o item da navegação como atual, para quando o app troca de tela sozinho. */
  setActiveNav(id: string): void;
  /** Item da navegação marcado como atual. */
  getActiveNav(): string;
  /** Conexão ativa global: o banco de todas as telas. */
  active: ActiveConnection;
}

export interface LayoutOptions {
  onLanguageSelect?: (language: Language) => void;
}

interface NavEntry {
  id: string;
  label: MessageKey;
  icon: IconNode;
}

function iconButton(node: IconNode): HTMLButtonElement {
  const button = el("button", "icon-button", icon(node));
  button.type = "button";
  return button;
}

/** Layout base: barra superior, barra lateral, área central e painel de inspeção recolhível. */
export function createLayout(options: LayoutOptions = {}): Layout {
  const versionBadge = el("span", "version-badge");
  versionBadge.hidden = true;
  const brand = el(
    "div",
    "brand",
    el("span", "brand-mark", icon(Database)),
    bindText(el("span"), "appName"),
    versionBadge,
  );
  // o banco ativo fica sempre à vista, para ninguém rodar algo no banco errado
  const active = createActiveConnection();
  const activeChip = el("button", "active-chip");
  activeChip.type = "button";
  activeChip.dataset.action = "open-connections";
  const paintChip = (): void => {
    const info = active.info();
    activeChip.dataset.safe = info ? String(info.safeMode) : "none";
    if (!info) {
      activeChip.replaceChildren(el("span", "active-chip-label", t("active.none")));
      activeChip.title = t("active.noneHint");
      return;
    }
    const engine = info.engine === "postgresql" ? "PostgreSQL" : "MySQL";
    activeChip.replaceChildren(
      el("span", "active-chip-label", t("active.label")),
      el("span", `engine-badge engine-${info.engine}`, engine),
      el("strong", "active-chip-name", info.name),
      ...(info.version ? [el("span", "active-chip-version", info.version)] : []),
      ...(info.safeMode ? [] : [el("span", "active-chip-unsafe", t("active.safeOff"))]),
    );
    activeChip.title = t("active.hint", { name: info.name });
  };
  active.subscribe(paintChip);
  bind(activeChip, paintChip);
  paintChip();
  const sidebarToggle = iconButton(PanelLeft);
  sidebarToggle.dataset.action = "toggle-sidebar";
  sidebarToggle.setAttribute("aria-controls", "side-menu");
  const widthToggle = iconButton(Maximize2);
  widthToggle.dataset.action = "toggle-width";
  const panelToggle = iconButton(PanelRight);
  panelToggle.dataset.action = "toggle-panel";
  const languageSwitch = createLanguageSwitch((language) => options.onLanguageSelect?.(language));
  const topbar = el(
    "header",
    "topbar",
    el("div", "topbar-start", sidebarToggle, brand),
    activeChip,
    el("div", "topbar-actions", languageSwitch, widthToggle, panelToggle),
  );

  const navEntries: NavEntry[] = [
    { id: "connections", label: "nav.createConnection", icon: Plus },
    { id: "diagnostics", label: "nav.diagnostics", icon: Stethoscope },
    { id: "sql-editor", label: "nav.sqlEditor", icon: SquareTerminal },
    { id: "er-diagram", label: "nav.erDiagram", icon: Network },
    { id: "compare", label: "nav.compare", icon: Columns2 },
    { id: "actions", label: "nav.actions", icon: History },
    { id: "settings", label: "nav.settings", icon: Settings },
  ];
  const navButtons = navEntries.map((entry) => {
    const button = el("button", "nav-item", icon(entry.icon), bindText(el("span", "nav-label"), entry.label));
    button.type = "button";
    // recolhido, o rótulo some da tela: o nome acessível e a dica vêm destes atributos
    bindAttr(button, "aria-label", entry.label);
    bindAttr(button, "title", entry.label);
    button.dataset.nav = entry.id;
    return button;
  });
  let currentNav = "connections";
  const setActiveNav = (id: string): void => {
    currentNav = id;
    for (const button of navButtons) {
      if (button.dataset.nav === id) button.setAttribute("aria-current", "page");
      else button.removeAttribute("aria-current");
    }
  };
  setActiveNav("connections");
  // trocar de tela limpa o painel de inspeção: o que ele mostrava era da tela anterior
  const setPanelContent = (content: HTMLElement | null): void => {
    panelBody.replaceChildren(content ?? panelEmpty());
  };
  for (const button of navButtons) {
    button.addEventListener("click", () => {
      setActiveNav(button.dataset.nav ?? "");
      setPanelContent(null);
    });
  }
  // "Criar conexão": fica no bloco de cima; a tela de conexões o coloca junto da lista salva
  const connectionsNav = navButtons.find((button) => button.dataset.nav === "connections") as HTMLButtonElement;
  connectionsNav.classList.add("conn-new");
  const sidebar = el(
    "aside",
    "sidebar",
    el("nav", "sidebar-section", bindText(el("h2", "sidebar-title"), "nav.title"), ...navButtons.filter((button) => button.dataset.nav !== "connections")),
  );
  bindAttr(sidebar, "aria-label", "nav.title");
  sidebar.id = "side-menu";
  const isSidebarCollapsed = (): boolean => sidebar.classList.contains("sidebar-collapsed");
  const setSidebarCollapsed = (collapsed: boolean): void => {
    sidebar.classList.toggle("sidebar-collapsed", collapsed);
    sidebarToggle.setAttribute("aria-expanded", String(!collapsed));
    const label = t(collapsed ? "nav.expand" : "nav.collapse");
    sidebarToggle.setAttribute("aria-label", label);
    sidebarToggle.title = label;
  };
  bind(sidebarToggle, () => setSidebarCollapsed(isSidebarCollapsed()));
  sidebarToggle.addEventListener("click", () => {
    setSidebarCollapsed(!isSidebarCollapsed());
    savePref("sidebar", isSidebarCollapsed() ? "collapsed" : "expanded");
  });
  setSidebarCollapsed(loadPref("sidebar") === "collapsed");

  const welcome = el(
    "section",
    "empty-state",
    bindText(el("h2"), "welcome.title"),
    bind(el("p"), (p) => {
      // o nome técnico entra pelo marcador e nunca passa pela tradução
      p.replaceChildren(fillTemplate(t("welcome.body"), { example: techName("pg_stat_activity") }));
    }),
  );
  const main = el("main", "main", welcome);

  const panelClose = iconButton(X);
  panelClose.dataset.action = "close-panel";
  bindAttr(panelClose, "aria-label", "panel.hide");
  bindAttr(panelClose, "title", "panel.hide");
  const panelEmpty = (): HTMLElement => el("p", undefined, icon(Activity), " ", bindText(el("span"), "panel.empty"));
  const panelBody = el("div", "panel-body", panelEmpty());
  const panel = el("aside", "panel", el("div", "panel-header", bindText(el("span"), "panel.title"), panelClose), panelBody);
  bindAttr(panel, "aria-label", "panel.title");
  panel.id = "inspector-panel";
  panelToggle.setAttribute("aria-controls", panel.id);

  const isPanelOpen = (): boolean => panel.hidden === false;
  // o rótulo do botão depende do estado e do idioma
  bind(panelToggle, (button) => {
    const label = t(isPanelOpen() ? "panel.hide" : "panel.show");
    button.setAttribute("aria-label", label);
    button.title = label;
  });
  const setPanelOpen = (open: boolean): void => {
    panel.hidden = !open;
    panelToggle.setAttribute("aria-pressed", String(open));
    const label = t(open ? "panel.hide" : "panel.show");
    panelToggle.setAttribute("aria-label", label);
    panelToggle.title = label;
  };
  panelToggle.addEventListener("click", () => setPanelOpen(!isPanelOpen()));
  panelClose.addEventListener("click", () => setPanelOpen(false));
  setPanelOpen(true);

  activeChip.addEventListener("click", () => {
    setActiveNav("connections");
    sidebar.dispatchEvent(new CustomEvent("open-connections"));
  });
  const root = el("div", "layout", topbar, el("div", "workspace", sidebar, main, panel));

  // tela cheia aproveita a largura toda; janela mantém a largura limitada do conteúdo
  const isFullWidth = (): boolean => root.dataset.width !== "window";
  const setFullWidth = (full: boolean): void => {
    root.dataset.width = full ? "full" : "window";
    widthToggle.replaceChildren(icon(full ? Minimize2 : Maximize2));
    widthToggle.setAttribute("aria-pressed", String(full));
    const label = t(full ? "layout.windowMode" : "layout.fullMode");
    widthToggle.setAttribute("aria-label", label);
    widthToggle.title = label;
  };
  bind(widthToggle, () => setFullWidth(isFullWidth()));
  widthToggle.addEventListener("click", () => {
    setFullWidth(!isFullWidth());
    savePref("width", isFullWidth() ? "full" : "window");
  });
  setFullWidth(loadPref("width") !== "window");

  // abaixo de NARROW_PX o menu vira só ícones e a Inspeção abre como sobreposição, fechada
  // no início; ao alargar de novo, volta o que o usuário tinha escolhido
  if (typeof window.matchMedia === "function") {
    const query = window.matchMedia(`(max-width: ${NARROW_PX - 1}px)`);
    const apply = (narrow: boolean): void => {
      root.classList.toggle("layout-narrow", narrow);
      if (narrow) {
        setPanelOpen(false);
        setSidebarCollapsed(true);
      } else {
        setPanelOpen(true);
        setSidebarCollapsed(loadPref("sidebar") === "collapsed");
      }
    };
    query.addEventListener("change", (event) => apply(event.matches));
    if (query.matches) apply(true);
  }
  const setVersion = (version: string): void => {
    versionBadge.textContent = `v${version}`;
    versionBadge.hidden = false;
  };
  return {
    root,
    sidebar,
    connectionsNav,
    main,
    panel,
    setPanelOpen,
    isPanelOpen,
    setSidebarCollapsed,
    isSidebarCollapsed,
    setFullWidth,
    isFullWidth,
    setPanelContent,
    setVersion,
    setActiveNav,
    getActiveNav: () => currentNav,
    active,
  };
}
