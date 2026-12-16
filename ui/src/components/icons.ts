import { createElement, type IconNode } from "lucide";

/** Ícone SVG local (lucide), sem CDN. */
export function icon(node: IconNode): SVGElement {
  const svg = createElement(node);
  svg.classList.add("icon");
  svg.setAttribute("aria-hidden", "true");
  return svg;
}
