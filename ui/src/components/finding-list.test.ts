import { describe, expect, it } from "vitest";
import type { Finding } from "../bridge/commands";
import { createFindingList, PAGE_SIZE } from "./finding-list";

function make(rule: string, n: number, severity: Finding["severity"] = "warning"): Finding[] {
  return Array.from({ length: n }, (_, i) => ({
    rule_id: rule,
    severity,
    area: "tables",
    object: `public.t${i}`,
    technical_term: "x",
    title: "titulo",
    explanation: "x",
    suggestion: "y",
    explanation_template: "x",
    suggestion_template: "y",
    suggested_sql: null,
    suggested_sql_kind: null,
    docs: [],
    values: {},
    templates: {
      pt: { title: "Tabela sem índice {object}", explanation: "x", suggestion: "y" },
      en: { title: "Table without index {object}", explanation: "x", suggestion: "y" },
    },
  }));
}

describe("createFindingList", () => {
  it("lista plana quando há poucos achados", () => {
    const root = createFindingList(make("a", 5));
    expect(root.querySelectorAll(".finding-group").length).toBe(0);
    expect(root.querySelectorAll(".finding-toggle").length).toBe(5);
  });

  it("agrupa por regra, pior severidade primeiro, e pagina", () => {
    const root = createFindingList([...make("a", 600), ...make("b", 30, "critical")]);
    const groups = root.querySelectorAll(".finding-group");
    expect(groups.length).toBe(2);
    expect(groups[0]?.querySelector(".severity-critical")).not.toBeNull();
    expect(groups[1]?.querySelectorAll(".finding-toggle").length).toBe(PAGE_SIZE);
    const more = groups[1]?.querySelector<HTMLButtonElement>("[data-action=show-more-findings]");
    expect(more?.textContent).toContain("580");
    more?.click();
    expect(groups[1]?.querySelectorAll(".finding-toggle").length).toBe(PAGE_SIZE * 2);
  });
});
