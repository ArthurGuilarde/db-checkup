import { bindAttr } from "../i18n";
import { el } from "./dom";
import { loadPref, savePref } from "./prefs";

export const SIDE_DEFAULT_PX = 260;
export const SIDE_MIN_PX = 200;
const SIDE_REST_PX = 160; // sempre sobra isto para o diagrama

/** Limita a largura do painel lateral entre o mínimo e um máximo que deixe o diagrama à vista. */
export function clampSideWidth(width: number, totalWidth: number): number {
  const max = Math.max(SIDE_MIN_PX, totalWidth - SIDE_REST_PX);
  return Math.round(Math.min(max, Math.max(SIDE_MIN_PX, width)));
}

/**
 * Alça na borda direita de um painel lateral: arrastar muda a largura (var --side-width no painel), fica
 * lembrada em `prefKey` e o duplo clique volta ao padrão. Mesmo comportamento da Inspeção.
 */
export function attachSideResizer(column: HTMLElement, prefKey: string): HTMLElement {
  const resizer = el("div", "side-resizer");
  resizer.setAttribute("role", "separator");
  resizer.setAttribute("aria-orientation", "vertical");
  bindAttr(resizer, "title", "panel.resizeHint");
  bindAttr(resizer, "aria-label", "panel.resizeHint");
  column.append(resizer);
  const apply = (width: number | null): void => {
    if (width === null) column.style.removeProperty("--side-width");
    else column.style.setProperty("--side-width", `${width}px`);
  };
  const total = (): number => column.parentElement?.getBoundingClientRect().width || window.innerWidth;
  const saved = Number(loadPref(prefKey));
  if (saved > 0) apply(clampSideWidth(saved, total()));
  resizer.addEventListener("mousedown", (event) => {
    event.preventDefault();
    const startX = event.clientX;
    const startWidth = column.getBoundingClientRect().width || SIDE_DEFAULT_PX;
    let width = startWidth;
    const move = (e: MouseEvent): void => {
      width = clampSideWidth(startWidth + (e.clientX - startX), total());
      apply(width);
    };
    const up = (): void => {
      document.removeEventListener("mousemove", move);
      document.removeEventListener("mouseup", up);
      savePref(prefKey, String(width));
    };
    document.addEventListener("mousemove", move);
    document.addEventListener("mouseup", up);
  });
  resizer.addEventListener("dblclick", () => {
    apply(null);
    savePref(prefKey, "");
  });
  return resizer;
}
