import type { Finding, Severity } from "../bridge/commands";
import { bind, getLanguage, t } from "../i18n";
import { el } from "./dom";
import { createFinding, severityBadge, type FindingOptions } from "./finding";

/** Até este total a lista fica plana, sem grupos. */
export const FLAT_LIMIT = 20;
/** Achados mostrados por vez dentro de cada grupo. */
export const PAGE_SIZE = 20;

const RANK: Record<Severity, number> = { critical: 0, warning: 1, info: 2 };

function groupByRule(findings: Finding[]): Finding[][] {
  const groups = new Map<string, Finding[]>();
  for (const finding of findings) {
    const list = groups.get(finding.rule_id);
    if (list) list.push(finding);
    else groups.set(finding.rule_id, [finding]);
  }
  const worst = (group: Finding[]): number => Math.min(...group.map((f) => RANK[f.severity]));
  return [...groups.values()].sort((a, b) => worst(a) - worst(b) || b.length - a.length);
}

function pagedGroup(group: Finding[], options: FindingOptions): HTMLElement {
  const first = group[0];
  if (!first) return el("div");
  const worst = group.reduce((acc, f) => (RANK[f.severity] < RANK[acc] ? f.severity : acc), first.severity);
  const body = el("div", "diag-findings");
  const more = el("button", "btn finding-more");
  more.type = "button";
  more.dataset.action = "show-more-findings";
  let shown = 0;
  const paint = (): void => {
    const remaining = group.length - shown;
    more.hidden = remaining <= 0;
    more.textContent = t("finding.showMore", { count: String(remaining) });
  };
  bind(more, paint);
  const showNext = (): void => {
    for (const finding of group.slice(shown, shown + PAGE_SIZE)) body.append(createFinding(finding, options));
    shown = Math.min(group.length, shown + PAGE_SIZE);
    paint();
  };
  more.addEventListener("click", showNext);
  showNext();
  const header = el(
    "div",
    "finding-group-header",
    severityBadge(worst),
    bind(el("strong", "finding-group-title"), (node) => {
      node.textContent = first.templates[getLanguage()].title.replace(
        /\{\w+\}/g,
        "…",
      );
    }),
    bind(el("span", "finding-group-count"), (node) => {
      node.textContent = t("finding.groupCount", { count: String(group.length) });
    }),
  );
  return el("section", "finding-group", header, body, more);
}

/**
 * Lista de achados: plana quando são poucos; com muitos, agrupada por regra
 * (pior severidade primeiro) e paginada dentro de cada grupo.
 */
export function createFindingList(findings: Finding[], options: FindingOptions = {}): HTMLElement {
  if (findings.length <= FLAT_LIMIT) {
    return el("div", "diag-findings", ...findings.map((f) => createFinding(f, options)));
  }
  return el("div", "diag-findings", ...groupByRule(findings).map((group) => pagedGroup(group, options)));
}
