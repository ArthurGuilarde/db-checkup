import { afterEach, describe, expect, it } from "vitest";
import type { CounterContext } from "../bridge/commands";
import { setLanguage } from "../i18n";
import { finding } from "../test/fixtures";
import { counterFindings, formatSpan, renderCounterContext } from "./counter-context";

afterEach(() => setLanguage("pt"));

function context(change: Partial<CounterContext> = {}): CounterContext {
  return {
    engine: "postgresql",
    started_at: "2026-05-10T12:00:00+00:00",
    uptime_seconds: 30 * 86_400,
    counters_since: "2026-06-07T12:00:00+00:00",
    counters_age_seconds: 3 * 86_400,
    counters_source: "stats_reset",
    min_age_days: 7,
    young: true,
    features: [{ id: "pg_stat_statements", state: "on", reason: "" }],
    counter_rules: ["postgresql.indexes.unused"],
    ...change,
  };
}

describe("Contexto dos contadores", () => {
  it("Mostra uptime, idade dos contadores e pg_stat_statements", () => {
    const root = renderCounterContext(context());
    expect(root.textContent).toContain("No ar há: 30 d 0 h");
    expect(root.textContent).toContain("3 d 0 h · desde o último reset das estatísticas (2026-06-07)");
    expect(root.querySelector("code.tech")?.textContent).toBe("pg_stat_statements");
    expect(root.textContent).toContain("ligado");
  });

  it("MySQL mostra performance_schema e sys, com o motivo de estar desligado", () => {
    const root = renderCounterContext(
      context({
        engine: "mysql",
        counters_source: "server_start",
        young: false,
        features: [
          { id: "performance_schema", state: "off", reason: "disabled" },
          { id: "sys_schema", state: "on", reason: "" },
        ],
      }),
    );
    expect([...root.querySelectorAll("code.tech")].map((c) => c.textContent)).toEqual(["performance_schema", "sys_schema"]);
    expect(root.textContent).toContain("desligado (desligado na configuração do servidor)");
    expect(root.querySelector(".counter-context-warning")).toBeNull();
  });

  it("Contadores recentes avisam e contam os achados que dependem deles", () => {
    const findings = [finding({ rule_id: "postgresql.indexes.unused" }), finding({ rule_id: "postgresql.tables.no_primary_key" })];
    const ctx = context();
    expect(counterFindings(ctx, findings)).toHaveLength(1);
    const warning = renderCounterContext(ctx, findings).querySelector(".counter-context-warning");
    expect(warning?.textContent).toContain("menos de 7 dias");
    expect(warning?.textContent).toContain("(1)");
  });

  it("troca de idioma sem rodar de novo", () => {
    const root = renderCounterContext(context());
    setLanguage("en");
    expect(root.textContent).toContain("Up for: 30 d 0 h");
    expect(root.textContent).toContain("since the last statistics reset");
    expect(root.querySelector(".counter-context-warning")?.textContent).toContain("less than 7 days");
  });

  it("formata a duração", () => {
    expect(formatSpan(45)).toBe("45 s");
    expect(formatSpan(600)).toBe("10 min");
    expect(formatSpan(5 * 3600 + 600)).toBe("5 h 10 min");
  });
});
