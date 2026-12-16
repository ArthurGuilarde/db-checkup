import { OctagonAlert, TriangleAlert, BookOpen, Check, ChevronDown, Copy, Info, Play } from "lucide";
import type { IconNode } from "lucide";
import type { Finding, Severity } from "../bridge/commands";
import { bind, bindAttr, bindText, getLanguage, type MessageKey } from "../i18n";
import { el } from "./dom";
import { executeFinding, getFindingExecutor, hasPlaceholder } from "./finding-actions";
import { icon } from "./icons";
import { fillTemplate, techName } from "./tech";

const SEVERITY_ICON: Record<Severity, IconNode> = {
  critical: OctagonAlert,
  warning: TriangleAlert,
  info: Info,
};

/** Copia o texto para a área de transferência. Devolve false se o WebView não deixar. */
export async function copyText(text: string): Promise<boolean> {
  try {
    await navigator.clipboard.writeText(text);
    return true;
  } catch {
    // WebView sem permissão de clipboard: plano B com seleção de texto
    const area = el("textarea");
    area.value = text;
    area.style.position = "fixed";
    area.style.opacity = "0";
    document.body.append(area);
    area.select();
    const ok = typeof document.execCommand === "function" && document.execCommand("copy");
    area.remove();
    return ok;
  }
}

/** Texto do achado no idioma atual, com os valores da linha como nomes técnicos. */
function renderText(finding: Finding, field: "title" | "explanation" | "suggestion"): (node: HTMLElement) => void {
  return (node) => {
    const template = finding.templates[getLanguage()][field];
    const values = Object.fromEntries(Object.entries(finding.values).map(([k, v]) => [k, techName(v)]));
    node.replaceChildren(fillTemplate(template, values));
  };
}

export function severityBadge(severity: Severity): HTMLElement {
  const badge = el("span", `severity severity-${severity}`, icon(SEVERITY_ICON[severity]));
  badge.append(bindText(el("span"), `finding.severity.${severity}` as MessageKey));
  return badge;
}

export interface FindingOptions {
  /** Começa aberto (sugestão visível). */
  expanded?: boolean;
  copy?: (text: string) => Promise<boolean>;
}

/**
 * Componente único de achado: severidade, objeto, termo técnico em monoespaçada ao lado
 * da explicação simples; ao expandir, a sugestão, o comando para copiar e a documentação oficial.
 */
export function createFinding(finding: Finding, options: FindingOptions = {}): HTMLElement {
  const copy = options.copy ?? copyText;
  const toggle = el(
    "button",
    "finding-toggle",
    severityBadge(finding.severity),
    bind(el("span", "finding-title"), renderText(finding, "title")),
    techName(finding.object),
    el("span", "spacer"),
    el("span", "finding-chevron", icon(ChevronDown)),
  );
  toggle.type = "button";
  toggle.dataset.action = "toggle-finding";

  const summary = el(
    "div",
    "finding-summary",
    el(
      "div",
      "finding-term",
      bindText(el("span", "finding-label"), "finding.technicalTerm"),
      techName(finding.technical_term),
    ),
    el(
      "div",
      "finding-explanation",
      bindText(el("span", "finding-label"), "finding.explanation"),
      bind(el("p"), renderText(finding, "explanation")),
    ),
  );

  const details = el("div", "finding-details");
  details.append(
    bindText(el("span", "finding-label"), "finding.suggestion"),
    bind(el("p", "finding-suggestion"), renderText(finding, "suggestion")),
  );
  if (finding.suggested_sql) {
    const sql = finding.suggested_sql;
    const label = bindText(el("span"), "finding.copy");
    const copyButton = el("button", "btn finding-copy", icon(Copy), label);
    copyButton.type = "button";
    copyButton.dataset.action = "copy-sql";
    bindAttr(copyButton, "title", "finding.copy");
    copyButton.addEventListener("click", () => {
      void (async () => {
        const ok = await copy(sql);
        copyButton.dataset.copied = String(ok);
        copyButton.replaceChildren(
          icon(ok ? Check : Copy),
          bindText(el("span"), ok ? "finding.copied" : "finding.copyFailed"),
        );
      })();
    });
    const executor = getFindingExecutor();
    let runButton: HTMLButtonElement | null = null;
    if (executor && !hasPlaceholder(sql)) {
      runButton = el("button", "btn btn-primary finding-run", icon(Play), bindText(el("span"), "findingRun.button"));
      runButton.type = "button";
      runButton.dataset.action = "run-finding";
      bindAttr(runButton, "title", "findingRun.buttonHint");
      const button = runButton;
      button.addEventListener("click", () => {
        button.disabled = true;
        void executeFinding(finding, executor).finally(() => {
          button.disabled = false;
        });
      });
    }
    const kind = finding.suggested_sql_kind === "intervention" ? "finding.sqlIntervention" : "finding.sqlRead";
    details.append(
      el(
        "div",
        "finding-sql-header",
        bindText(el("span", `finding-label finding-kind-${finding.suggested_sql_kind ?? "read"}`), kind),
        el("span", "spacer"),
        ...(runButton ? [runButton] : []),
        copyButton,
      ),
      el("pre", "finding-sql", el("code", "tech", sql)),
    );
  }
  if (finding.docs.length) {
    details.append(
      bindText(el("span", "finding-label"), "finding.docs"),
      el(
        "ul",
        "finding-docs",
        ...finding.docs.map((doc) => {
          const link = el("a", undefined, icon(BookOpen), el("span", undefined, doc.title));
          link.href = doc.url;
          link.target = "_blank";
          link.rel = "noopener noreferrer";
          return el("li", undefined, link);
        }),
      ),
    );
  }

  const root = el("article", `finding finding-${finding.severity}`, toggle, summary, details);
  root.dataset.rule = finding.rule_id;
  const setExpanded = (open: boolean): void => {
    root.classList.toggle("finding-open", open);
    toggle.setAttribute("aria-expanded", String(open));
    details.hidden = !open;
  };
  setExpanded(options.expanded ?? false);
  toggle.addEventListener("click", () => setExpanded(!root.classList.contains("finding-open")));
  return root;
}

