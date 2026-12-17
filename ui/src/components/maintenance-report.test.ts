import { afterEach, describe, expect, it } from "vitest";
import type { MaintenanceReport } from "../bridge/commands";
import { setLanguage } from "../i18n";
import { expectOnlyLanguageTexts } from "../test/helpers";
import { maintenanceReport, whatItDoes } from "./maintenance-report";

function report(change: Partial<MaintenanceReport> = {}): MaintenanceReport {
  return {
    kind: "analyze",
    engine: "postgresql",
    schema: "public",
    table: "orders",
    available: true,
    changed: 2,
    changes: [
      { field: "last_analyze", before: null, after: "2026-12-16T10:00:00", changed: true },
      { field: "n_mod_since_analyze", before: 4000, after: 0, changed: true },
      { field: "n_live_tup", before: 2500, after: 2500, changed: false },
    ],
    ...change,
  };
}

afterEach(() => setLanguage("pt"));

describe("antes e depois da manutenção", () => {
  it("diz o que o comando faz e mostra antes e depois lado a lado", () => {
    const root = maintenanceReport(report());
    expect(root.querySelector(".maintenance-does")?.textContent).toBe(
      "ANALYZE atualiza as estatísticas que o planejador usa para escolher índices; não muda os dados.",
    );
    expect(root.querySelector(".maintenance-summary")?.textContent).toBe("2 item(ns) mudaram.");
    const first = root.querySelector('tr[data-field="last_analyze"]');
    expect(first?.getAttribute("data-changed")).toBe("true");
    expect(first?.querySelector(".maintenance-before")?.textContent).toBe("nunca / sem valor");
    expect(first?.querySelector(".maintenance-after")?.textContent).toContain("2026");
    const same = root.querySelector('tr[data-field="n_live_tup"]');
    expect(same?.getAttribute("data-changed")).toBe("false");
    expect(same?.textContent).toContain("igual");
  });

  it("quando nada mudou, diz isso e explica por quê", () => {
    const root = maintenanceReport(report({ changed: 0, changes: [{ field: "n_dead_tup", before: 0, after: 0, changed: false }] }));
    expect(root.querySelector(".maintenance-summary")?.textContent).toBe(
      "Nada mudou de forma visível. As estatísticas já estavam atualizadas, ou a diferença é pequena demais para aparecer aqui.",
    );
  });

  it("OPTIMIZE mostra tamanhos legíveis e o aviso de estimativa do MySQL", () => {
    const root = maintenanceReport(
      report({
        kind: "optimize",
        engine: "mysql",
        changed: 1,
        changes: [{ field: "size_bytes", before: 3145728, after: 1572864, changed: true }],
      }),
    );
    expect(root.querySelector(".maintenance-before")?.textContent).toBe("3.0 MB");
    expect(root.querySelector(".maintenance-after")?.textContent).toBe("1.5 MB");
    expect(root.querySelector(".maintenance-note")?.textContent).toContain("estimativas do InnoDB");
    expect(whatItDoes(report({ kind: "optimize", engine: "mysql" }))).toContain("OPTIMIZE TABLE recria a tabela");
  });

  it("sem estado da tabela avisa que não dá para comparar", () => {
    const root = maintenanceReport(report({ available: false, changes: [], changed: 0 }));
    expect(root.querySelector(".maintenance-note")?.textContent).toContain("Não foi possível ler o estado da tabela");
    expect(root.querySelector("table")).toBeNull();
  });

  it("em inglês só tem textos em inglês", () => {
    setLanguage("en");
    const root = maintenanceReport(report());
    document.body.replaceChildren(root);
    expect(root.querySelector(".maintenance-does")?.textContent).toContain("ANALYZE updates the statistics");
    expectOnlyLanguageTexts(document.body);
  });
});
