import { afterEach, describe, expect, it, vi } from "vitest";
import { setLanguage } from "../i18n";
import { schemaResult } from "../test/fixtures";
import { expectOnlyLanguageTexts } from "../test/helpers";
import { createErSidebar } from "./er-sidebar";

afterEach(() => {
  setLanguage("pt");
  document.body.replaceChildren();
});

const { tables, relations } = schemaResult().schema;

function setup(options = {}) {
  const sidebar = createErSidebar(options);
  document.body.append(sidebar.root);
  sidebar.setSchema(tables, relations);
  return sidebar;
}

const names = (root: ParentNode) => [...root.querySelectorAll(".er-side-item .er-side-name")].map((n) => n.textContent);

describe("barra lateral do diagrama", () => {
  it("lista todas as tabelas com o total", () => {
    const sidebar = setup();
    expect(names(sidebar.root)).toEqual(["customers", "orders", "order_items", "audit_log"]);
    expect(sidebar.root.querySelector(".er-side-count")?.textContent).toBe("4 de 4 tabelas");
  });

  it("a busca filtra a lista e destaca o termo", () => {
    const sidebar = setup();
    sidebar.setSearch("ORD");
    expect(names(sidebar.root)).toEqual(["orders", "order_items"]);
    const marks = [...sidebar.root.querySelectorAll(".er-side-name mark")].map((m) => m.textContent);
    expect(marks).toEqual(["ord", "ord"]);
    expect(sidebar.root.querySelector(".er-side-count")?.textContent).toBe("2 de 4 tabelas");
  });

  it("a busca digitada no campo funciona", () => {
    const sidebar = setup();
    const input = sidebar.root.querySelector("input") as HTMLInputElement;
    input.value = "audit";
    input.dispatchEvent(new Event("input"));
    expect(names(sidebar.root)).toEqual(["audit_log"]);
  });

  it("achar pela coluna mostra qual coluna casou", () => {
    const sidebar = setup();
    sidebar.setSearch("customer_id");
    expect(names(sidebar.root)).toEqual(["orders"]);
    expect(sidebar.root.querySelector(".er-side-columns")?.textContent).toBe("coluna: customer_id");
  });

  it("filtros em pílula", () => {
    const sidebar = setup();
    const click = (filter: string) => (sidebar.root.querySelector(`[data-filter="${filter}"]`) as HTMLElement).click();
    click("no_relations");
    expect(names(sidebar.root)).toEqual(["audit_log"]);
    click("with_fk");
    expect(names(sidebar.root)).toEqual(["orders", "order_items"]);
    click("all");
    expect(names(sidebar.root)).toHaveLength(4);
    const pressed = [...sidebar.root.querySelectorAll(".er-pill")].filter((p) => p.getAttribute("aria-pressed") === "true");
    expect(pressed.map((p) => (p as HTMLElement).dataset.filter)).toEqual(["all"]);
  });

  it("clicar numa tabela avisa quem escutou e marca a escolhida", () => {
    const onSelect = vi.fn();
    const sidebar = setup({ onSelect });
    (sidebar.root.querySelector('[data-key="public.orders"]') as HTMLElement).click();
    expect(onSelect).toHaveBeenCalledWith("public.orders");
    sidebar.setSelected("public.customers");
    expect(sidebar.root.querySelector('[aria-current="true"]')?.getAttribute("data-key")).toBe("public.customers");
    sidebar.setSelected(null);
    expect(sidebar.root.querySelector('[aria-current="true"]')).toBeNull();
  });

  it("avisa o canvas do que passa, ou null sem busca nem filtro", () => {
    const onFilter = vi.fn();
    const sidebar = setup({ onFilter });
    expect(onFilter).toHaveBeenLastCalledWith(null);
    sidebar.setSearch("orders");
    const matches = onFilter.mock.calls.at(-1)?.[0] as Map<string, string[]>;
    expect([...matches.keys()]).toEqual(["public.orders"]);
    sidebar.setSearch("");
    expect(onFilter).toHaveBeenLastCalledWith(null);
  });

  it("sem resultado, diz isso; troca de idioma sem perder a busca", () => {
    const sidebar = setup();
    sidebar.setSearch("zzz");
    expect(sidebar.root.querySelector(".er-side-none")?.textContent).toBe("Nenhuma tabela encontrada.");
    setLanguage("en");
    expect(sidebar.root.querySelector(".er-side-none")?.textContent).toBe("No table found.");
    expect(sidebar.root.querySelector(".er-side-count")?.textContent).toBe("0 of 4 tables");
    expect((sidebar.root.querySelector("input") as HTMLInputElement).placeholder).toBe("Search table or column");
  });

  it("usa só os textos do idioma escolhido", () => {
    const sidebar = setup();
    sidebar.setSearch("customer_id");
    expectOnlyLanguageTexts(sidebar.root);
  });
});
