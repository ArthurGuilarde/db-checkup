import type { RuleError } from "../bridge/commands";
import { el } from "../components/dom";
import { techName } from "../components/tech";
import { bind, t, type MessageKey } from "../i18n";

/** Códigos de falha de regra com texto próprio em `diagnostics.ruleError.*`. */
export const RULE_ERROR_CODES = [
  "timeout",
  "read_only",
  "permission_denied",
  "query_failed",
  "rule_columns_mismatch",
  "rule_criteria_failed",
  "rule_failed",
];

/** Regra que não rodou: título, id, explicação pelo código e detalhe técnico. */
export function ruleErrorItem(error: RuleError): HTMLElement {
  const message = el("p");
  bind(message, (node) => {
    node.textContent = RULE_ERROR_CODES.includes(error.code)
      ? t(`diagnostics.ruleError.${error.code}` as MessageKey)
      : error.message;
  });
  const item = el("li", "diag-error", el("strong", undefined, error.title), " ", techName(error.rule_id), message);
  if (error.detail) item.append(el("p", "conn-tech", techName(error.detail)));
  return item;
}
