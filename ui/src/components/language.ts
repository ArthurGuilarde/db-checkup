import { Languages } from "lucide";
import { en } from "../i18n/en";
import { pt } from "../i18n/pt";
import {
  bindAttr,
  getLanguage,
  LANGUAGE_NAMES,
  LANGUAGES,
  onLanguageChange,
  type Language,
} from "../i18n";
import { el } from "./dom";
import { openModal } from "./modal";
import { icon } from "./icons";

/** Botões PT | EN da barra superior. */
export function createLanguageSwitch(onSelect: (language: Language) => void): HTMLElement {
  const buttons = LANGUAGES.map((language) => {
    const button = el("button", "lang-option", language.toUpperCase());
    button.type = "button";
    button.dataset.language = language;
    button.title = LANGUAGE_NAMES[language];
    button.addEventListener("click", () => {
      if (language !== getLanguage()) onSelect(language);
    });
    return button;
  });
  const sync = (current: Language): void => {
    for (const button of buttons) {
      button.setAttribute("aria-pressed", String(button.dataset.language === current));
    }
  };
  sync(getLanguage());
  onLanguageChange(sync);
  const group = el("div", "lang-switch", icon(Languages), ...buttons);
  group.setAttribute("role", "group");
  bindAttr(group, "aria-label", "language.change");
  return group;
}

/**
 * Escolha de idioma do primeiro uso. O título aparece nos dois idiomas, porque o usuário
 * ainda não escolheu. Resolve com o idioma escolhido.
 */
export function chooseLanguage(preselected: Language, host: HTMLElement = document.body): Promise<Language> {
  return new Promise((resolve) => {
    const options = LANGUAGES.map((language) => {
      const button = el("button", "lang-choice", LANGUAGE_NAMES[language]);
      button.type = "button";
      button.dataset.language = language;
      button.addEventListener("click", () => {
        modal.close();
        resolve(language);
      });
      return button;
    });
    const heading = el("h2", undefined, `${pt.language.choose} · ${en.language.choose}`);
    const dialog = el(
      "div",
      "lang-dialog",
      heading,
      el("p", undefined, `${pt.language.chooseHint} · ${en.language.chooseHint}`),
      el("div", "lang-choices", ...options),
    );
    // Primeiro uso: só fecha escolhendo um idioma (nem Esc nem clique fora).
    const modal = openModal(dialog, { closedBy: "none", title: heading, host });
    const first = options.find((b) => b.dataset.language === preselected);
    if (first) first.autofocus = true;
    first?.focus();
  });
}
