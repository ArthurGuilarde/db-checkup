import type { CounterContext, Finding } from "../bridge/commands";
import { bind, t, type MessageKey } from "../i18n";
import { el } from "./dom";
import { techName } from "./tech";

/** Duração curta: "3 d 4 h", "5 h 10 min", "12 min" ou "30 s". */
export function formatSpan(seconds: number): string {
  const days = Math.floor(seconds / 86_400);
  const hours = Math.floor((seconds % 86_400) / 3_600);
  const minutes = Math.floor((seconds % 3_600) / 60);
  if (days >= 1) return t("diagnostics.context.span.days", { n: String(days), h: String(hours) });
  if (hours >= 1) return t("diagnostics.context.span.hours", { n: String(hours), m: String(minutes) });
  if (minutes >= 1) return t("diagnostics.context.span.minutes", { n: String(minutes) });
  return t("diagnostics.context.span.seconds", { n: String(seconds) });
}

/** Achados que dependem dos contadores (regras de `context.counter_rules`). */
export function counterFindings(context: CounterContext, findings: Finding[]): Finding[] {
  return findings.filter((f) => context.counter_rules.includes(f.rule_id));
}

/**
 * Contexto dos contadores, no topo do diagnóstico: uptime, idade dos contadores, recursos
 * ligados e, quando os contadores são mais novos que o limite, o aviso para os achados que dependem deles.
 */
export function renderCounterContext(context: CounterContext, findings: Finding[] = []): HTMLElement {
  const since = context.counters_since ? context.counters_since.slice(0, 10) : "";
  const line = (label: MessageKey, value: (node: HTMLElement) => void): HTMLElement => {
    const item = el("li");
    const text = el("span");
    bind(text, (node) => {
      node.textContent = `${t(label)}: `;
    });
    const content = el("span", "counter-context-value");
    bind(content, value);
    item.append(text, content);
    return item;
  };
  const items: HTMLElement[] = [
    line("diagnostics.context.uptime", (node) => {
      node.textContent = context.uptime_seconds === null ? t("diagnostics.context.counterNone") : formatSpan(context.uptime_seconds);
    }),
    line("diagnostics.context.counters", (node) => {
      if (context.counters_age_seconds === null) {
        node.textContent = t("diagnostics.context.counterNone");
        return;
      }
      const source = t(`diagnostics.context.source.${context.counters_source as "stats_reset"}` as MessageKey, { since });
      node.textContent = `${formatSpan(context.counters_age_seconds)} · ${source}`;
    }),
  ];
  for (const feature of context.features) {
    const item = el("li", `counter-feature counter-feature-${feature.state}`);
    item.append(techName(feature.id), " ");
    const state = el("span");
    bind(state, (node) => {
      const reason = feature.reason ? ` (${t(`diagnostics.context.reason.${feature.reason}` as MessageKey)})` : "";
      node.textContent = `${t(`diagnostics.context.state.${feature.state}` as MessageKey)}${reason}`;
    });
    item.append(state);
    items.push(item);
  }
  const children: HTMLElement[] = [el("h3", "counter-context-title"), el("ul", "counter-context-list", ...items)];
  bind(children[0] as HTMLElement, (node) => {
    node.textContent = t("diagnostics.context.title");
  });
  if (context.young) {
    const affected = counterFindings(context, findings).length;
    const warning = el("p", "counter-context-warning");
    warning.setAttribute("role", "status");
    bind(warning, (node) => {
      node.textContent = t(affected ? "diagnostics.context.young" : "diagnostics.context.youngNoFindings", {
        days: String(context.min_age_days),
        count: String(affected),
      });
    });
    children.push(warning);
  }
  return el("section", "counter-context", ...children);
}
