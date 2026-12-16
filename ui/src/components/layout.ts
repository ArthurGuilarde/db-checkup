import { Activity, Columns2, Database, Network, PanelRight, SquareTerminal, Stethoscope, X } from "lucide";
import type { IconNode } from "lucide";
import { bind, bindAttr, bindText, t, type Language, type MessageKey } from "../i18n";
import { el } from "./dom";
import { icon } from "./icons";
import { createLanguageSwitch } from "./language";
import { fillTemplate, techName } from "./tech";

export interface Layout {
  root: HTMLElement;
  sidebar: HTMLElement;
  main: HTMLElement;
  panel: HTMLElement;
  setPanelOpen(open: boolean): void;
  isPanelOpen(): boolean;
  /** Põe o conteúdo de uma tela no painel de inspeção; null volta à mensagem padrão. */
  setPanelContent(content: HTMLElement | null): void;
  setVersion(version: string): void;
  /** Marca o item da navegação como atual, para quando o app troca de tela sozinho. */
  setActiveNav(id: string): void;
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
  const panelToggle = iconButton(PanelRight);
  panelToggle.dataset.action = "toggle-panel";
  const languageSwitch = createLanguageSwitch((language) => options.onLanguageSelect?.(language));
  const topbar = el(
    "header",
    "topbar",
    brand,
    el("div", "topbar-actions", languageSwitch, panelToggle),
  );

  const navEntries: NavEntry[] = [
    { id: "connections", label: "nav.connections", icon: Database },
    { id: "diagnostics", label: "nav.diagnostics", icon: Stethoscope },
    { id: "sql-editor", label: "nav.sqlEditor", icon: SquareTerminal },
    { id: "er-diagram", label: "nav.erDiagram", icon: Network },
    { id: "compare", label: "nav.compare", icon: Columns2 },
  ];
  const navButtons = navEntries.map((entry) => {
    const button = el("button", "nav-item", icon(entry.icon), bindText(el("span"), entry.label));
    button.type = "button";
    button.dataset.nav = entry.id;
    return button;
  });
  const setActiveNav = (id: string): void => {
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
  const sidebar = el(
    "aside",
    "sidebar",
    el("nav", "sidebar-section", bindText(el("h2", "sidebar-title"), "nav.title"), ...navButtons),
  );
  bindAttr(sidebar, "aria-label", "nav.title");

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

  const root = el("div", "layout", topbar, el("div", "workspace", sidebar, main, panel));
  const setVersion = (version: string): void => {
    versionBadge.textContent = `v${version}`;
    versionBadge.hidden = false;
  };
  return { root, sidebar, main, panel, setPanelOpen, isPanelOpen, setPanelContent, setVersion, setActiveNav };
}
