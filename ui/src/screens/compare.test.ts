import { afterEach, describe, expect, it, vi } from "vitest";
import type { CompareEntry, RulesCompare } from "../bridge/commands";
import { createLayout } from "../components/layout";
import { setLanguage } from "../i18n";
import { expectOnlyLanguageTexts, fakeClient } from "../test/helpers";
import { createCompareScreen, readable, sideLabel } from "./compare";

afterEach(() => {
  setLanguage("pt");
  document.body.replaceChildren();
});

const tick = () => new Promise((resolve) => setTimeout(resolve, 0));

function entry(engine: string, extra: Partial<CompareEntry> = {}): CompareEntry {
  return {
    rule_id: `${engine}.clients.idle_in_transaction`,
    title: { pt: "Sessão parada com transação aberta", en: "Idle session with an open transaction" },
    technical_term: engine === "mysql" ? "information_schema.INNODB_TRX" : "pg_stat_activity",
    sql: `SELECT 1 FROM ${engine}_demo`,
    suggestion: { pt: "Descubra por que a sessão {pid} não termina.", en: "Find out why session {pid} does not finish." },
    suggested_sql: `SELECT * FROM t WHERE pid = {pid};`,
    suggested_kind: "read",
    versions: { min: "8.0", max: null },
    ...extra,
  };
}

const compare: RulesCompare = {
  package_version: "0.5.0",
  sides: [
    { engine: "postgresql", target: "17" },
    { engine: "mysql", target: "8.4" },
  ],
  actions: [
    {
      id: "clients.idle_in_transaction",
      area: "clients",
      title: { pt: "Sessão parada com transação aberta", en: "Idle session with an open transaction" },
      sides: { "postgresql-17": entry("postgresql"), "mysql-8.4": entry("mysql") },
    },
    {
      id: "indexes.fk_without_index",
      area: "indexes",
      title: { pt: "Chave estrangeira sem índice", en: "Foreign key without index" },
      sides: { "postgresql-17": entry("postgresql", { suggested_sql: null }), "mysql-8.4": null },
    },
  ],
};

function setup(result: RulesCompare = compare, copy = vi.fn(() => Promise.resolve(true))) {
  const { client, calls } = fakeClient({ "rules.compare": () => ({ ok: true, result }) });
  const layout = createLayout();
  document.body.append(layout.root);
  const screen = createCompareScreen(layout, client, { copy });
  return { layout, screen, calls, copy };
}

describe("tela comparativa", () => {
  it("mostra a mesma ação nos dois lados, com consulta, comando e explicação do pacote", async () => {
    const { layout, screen } = setup();
    await screen.show();
    const sides = layout.main.querySelectorAll(".cmp-side");
    expect(sides).toHaveLength(2);
    expect(sides[0]?.textContent).toContain("PostgreSQL 17");
    expect(sides[1]?.textContent).toContain("MySQL 8.4");
    expect(sides[1]?.textContent).toContain("information_schema.INNODB_TRX");
    // O texto aparece formatado (uma cláusula por linha); o SQL original fica intacto no bloco
    const queries = Array.from(sides[1]?.querySelectorAll<HTMLElement>(".cmp-sql") ?? []).map((node) => node.dataset.sql);
    expect(queries).toContain("SELECT 1 FROM mysql_demo");
    // {pid} vira ‹pid› na explicação; o comando fica como está
    expect(sides[0]?.textContent).toContain("sessão ‹pid› não termina");
    expect(sides[0]?.textContent).toContain("WHERE pid = {pid}");
    expect(layout.main.textContent).toContain("Pacote de regras 0.5.0");
  });

  it("troca de ação e de lados, e avisa quando o pacote não cobre um lado", async () => {
    const { layout, screen } = setup();
    await screen.show();
    const action = layout.main.querySelector('select[name="action"]') as HTMLSelectElement;
    action.value = "indexes.fk_without_index";
    action.dispatchEvent(new Event("change"));
    const sides = layout.main.querySelectorAll(".cmp-side");
    expect(sides[1]?.textContent).toContain("não traz esta ação para MySQL 8.4");
    expect(sides[0]?.textContent).toContain("não traz um comando sugerido");
    const sideB = layout.main.querySelector('select[name="side-b"]') as HTMLSelectElement;
    sideB.value = "postgresql-17";
    sideB.dispatchEvent(new Event("change"));
    expect(layout.main.querySelectorAll(".cmp-side")[1]?.textContent).toContain("PostgreSQL 17");
  });

  it("copia o comando com um clique", async () => {
    const { layout, screen, copy } = setup();
    await screen.show();
    (layout.main.querySelector('[data-action="compare-copy"]') as HTMLElement).click();
    await tick();
    expect(copy).toHaveBeenCalledWith("SELECT * FROM t WHERE pid = {pid};");
  });

  it("sem pacote válido, explica", async () => {
    const { layout, screen } = setup({ package_version: null, sides: [], actions: [] });
    await screen.show();
    expect(layout.main.textContent).toContain("Nenhum pacote de regras válido");
  });

  it("segue o idioma", async () => {
    const { layout, screen } = setup();
    await screen.show();
    setLanguage("en");
    expect(layout.main.textContent).toContain("Find out why session ‹pid› does not finish.");
    expect(layout.main.textContent).toContain("Suggested command");
    expectOnlyLanguageTexts(layout.main);
  });

  it("helpers", () => {
    expect(readable("a {x} b {y:ident}")).toBe("a ‹x› b ‹y›");
    expect(sideLabel({ engine: "mysql", target: "8.4" })).toBe("MySQL 8.4");
  });
});

describe("conexão ativa global na comparativa", () => {
  it("o lado A é o do banco da conexão ativa e acompanha a troca", async () => {
    window.localStorage.clear();
    const { layout, screen } = setup();
    layout.active.describe([
      { id: 1, name: "PG", engine: "postgresql", server_version: "17.2", safe_mode: true } as never,
      { id: 2, name: "My", engine: "mysql", server_version: "8.4.1", safe_mode: true } as never,
    ]);
    layout.active.set(2);
    await screen.show();
    const sideA = (): HTMLSelectElement => layout.main.querySelector('select[name="side-a"]') as HTMLSelectElement;
    expect(sideA().value).toBe("mysql-8.4");
    layout.setActiveNav("compare");
    layout.active.set(1);
    await vi.waitFor(() => expect(sideA().value).toBe("postgresql-17"));
  });
  it("O seletor de ação mostra a área traduzida, nunca a chave crua", async () => {
    const { layout, screen } = setup({
      ...compare,
      actions: compare.actions.map((action) => ({ ...action, area: "audit" })),
    });
    await screen.show();
    const text = layout.main.querySelector<HTMLSelectElement>('select[name="action"]')?.textContent ?? "";
    expect(text).not.toContain("compare.areas");
    expect(text).toContain("Auditoria");
  });

  it("Cada lado tem as mesmas cinco seções, para alinhar as linhas entre os bancos", async () => {
    const { layout, screen } = setup();
    await screen.show();
    const counts = Array.from(layout.main.querySelectorAll(".cmp-side")).map((side) => side.querySelectorAll(".cmp-section").length);
    expect(counts).toEqual([5, 5]);
  });
});
