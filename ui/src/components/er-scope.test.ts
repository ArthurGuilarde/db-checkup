import { describe, expect, it } from "vitest";
import { bigSchema, schemaResult } from "../test/fixtures";
import { isLargeSchema, LARGE_SCHEMA_TABLES, mostConnected, neighborhood } from "./er-scope";

describe("escopo do diagrama com bancos grandes", () => {
  it("só passa a ser grande depois do limite", () => {
    expect(isLargeSchema(LARGE_SCHEMA_TABLES)).toBe(false);
    expect(isLargeSchema(LARGE_SCHEMA_TABLES + 1)).toBe(true);
  });

  it("vizinhança traz a tabela, as ligadas a ela e só as relações entre elas", () => {
    const { tables, relations } = schemaResult().schema;
    const part = neighborhood(tables, relations, "public.orders");
    expect(part.tables.map((t) => t.name).sort()).toEqual(["customers", "order_items", "orders"]);
    expect(part.relations).toHaveLength(2);
    const leaf = neighborhood(tables, relations, "public.customers");
    expect(leaf.tables.map((t) => t.name).sort()).toEqual(["customers", "orders"]);
    expect(leaf.relations).toHaveLength(1);
  });

  it("dois saltos alcançam mais tabelas", () => {
    const { tables, relations } = schemaResult().schema;
    expect(neighborhood(tables, relations, "public.customers", 2).tables).toHaveLength(3);
  });

  it("a tabela mais ligada é o ponto de partida", () => {
    const { tables, relations } = bigSchema();
    expect(mostConnected(tables, relations)).toBe("public.t0");
    expect(mostConnected([], [])).toBeNull();
  });

  it("com 300 tabelas a vizinhança é pequena", () => {
    const { tables, relations } = bigSchema();
    const part = neighborhood(tables, relations, "public.t5");
    expect(part.tables.map((t) => t.name).sort()).toEqual(["t0", "t5"]);
    expect(neighborhood(tables, relations, "public.t0").tables).toHaveLength(300);
  });
});
