import { describe, expect, it } from "vitest";
import type { SchemaTable } from "../bridge/commands";
import { schemaResult } from "../test/fixtures";
import { connectivity, highlightParts, matchTables } from "./er-filter";

const { tables, relations } = schemaResult().schema;

describe("connectivity", () => {
  it("diz quem tem chave estrangeira e quem é apontado", () => {
    const info = connectivity(relations);
    expect(info.get("public.orders")).toEqual({ withFk: true, referenced: true });
    expect(info.get("public.customers")).toEqual({ withFk: false, referenced: true });
    expect(info.get("public.order_items")).toEqual({ withFk: true, referenced: false });
    expect(info.has("public.audit_log")).toBe(false);
  });
});

describe("matchTables", () => {
  const keys = (m: Map<string, string[]>) => [...m.keys()];

  it("sem busca nem filtro, todas passam", () => {
    expect(keys(matchTables(tables, relations, "", "all"))).toHaveLength(4);
  });

  it("filtra pelo nome da tabela, sem maiúsculas nem acentos", () => {
    expect(keys(matchTables(tables, relations, "ORDER", "all"))).toEqual(["public.orders", "public.order_items"]);
    const accented = [{ ...tables[0] as SchemaTable, name: "Clientes" }];
    expect(keys(matchTables(accented, [], "clíente", "all"))).toEqual(["public.Clientes"]);
  });

  it("também acha pelo nome de uma coluna e devolve quais colunas casaram", () => {
    const m = matchTables(tables, relations, "customer", "all");
    expect(m.get("public.customers")).toEqual([]); // casou pelo nome
    expect(m.get("public.orders")).toEqual(["customer_id"]); // casou pela coluna
    expect(m.has("public.audit_log")).toBe(false);
  });

  it("filtros em pílula", () => {
    expect(keys(matchTables(tables, relations, "", "with_fk"))).toEqual(["public.orders", "public.order_items"]);
    expect(keys(matchTables(tables, relations, "", "referenced"))).toEqual(["public.customers", "public.orders"]);
    expect(keys(matchTables(tables, relations, "", "no_relations"))).toEqual(["public.audit_log"]);
  });

  it("busca e filtro valem juntos", () => {
    expect(keys(matchTables(tables, relations, "order", "referenced"))).toEqual(["public.orders"]);
  });
});

describe("highlightParts", () => {
  it("marca cada ocorrência do termo", () => {
    expect(highlightParts("order_items", "ORD")).toEqual([
      { text: "ord", hit: true },
      { text: "er_items", hit: false },
    ]);
    expect(highlightParts("a_b_a", "a")).toEqual([
      { text: "a", hit: true },
      { text: "_b_", hit: false },
      { text: "a", hit: true },
    ]);
  });

  it("sem termo ou sem ocorrência, devolve o texto inteiro", () => {
    expect(highlightParts("orders", "")).toEqual([{ text: "orders", hit: false }]);
    expect(highlightParts("orders", "xyz")).toEqual([{ text: "orders", hit: false }]);
  });
});
