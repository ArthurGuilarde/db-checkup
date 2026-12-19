import { describe, expect, it } from "vitest";
import type { SchemaRelation, SchemaTable } from "../bridge/commands";
import { clampDepth, lineage } from "./er-lineage";

const table = (name: string): SchemaTable => ({ schema: "public", name, columns: [], primary_key: [], indexes: [], ddl: "" });
const rel = (child: string, parent: string): SchemaRelation => ({
  name: `${child}_${parent}_fk`,
  child_schema: "public",
  child_table: child,
  child_columns: ["x"],
  parent_schema: "public",
  parent_table: parent,
  parent_columns: ["id"],
  child_many: true,
  parent_optional: false,
  on_delete: "NO ACTION",
  on_update: "NO ACTION",
});

// item -> order -> customer -> region ; item -> product ; ciclo: a -> b -> c -> a ; auto: emp -> emp
const TABLES = ["item", "order", "customer", "region", "product", "a", "b", "c", "emp", "lonely"].map(table);
const RELATIONS = [
  rel("item", "order"),
  rel("order", "customer"),
  rel("customer", "region"),
  rel("item", "product"),
  rel("a", "b"),
  rel("b", "c"),
  rel("c", "a"),
  rel("emp", "emp"),
];
const dist = (start: string, depth: number, direction: "references" | "referenced" | "both") =>
  Object.fromEntries(lineage(TABLES, RELATIONS, `public.${start}`, depth, direction).distances.entries());

describe("Linhagem por saltos de FK", () => {
  it("segue para quem a tabela referencia, com a distância de cada uma", () => {
    expect(dist("item", 1, "references")).toEqual({ "public.item": 0, "public.order": 1, "public.product": 1 });
    expect(dist("item", 3, "references")).toEqual({
      "public.item": 0,
      "public.order": 1,
      "public.product": 1,
      "public.customer": 2,
      "public.region": 3,
    });
  });

  it("segue para quem referencia a tabela", () => {
    expect(dist("region", 2, "referenced")).toEqual({ "public.region": 0, "public.customer": 1, "public.order": 2 });
    expect(dist("region", 1, "references")).toEqual({ "public.region": 0 });
  });

  it("nos dois sentidos junta os dois lados", () => {
    expect(dist("order", 1, "both")).toEqual({ "public.order": 0, "public.customer": 1, "public.item": 1 });
  });

  it("limita pelo N pedido", () => {
    expect(Object.keys(dist("item", 2, "references"))).not.toContain("public.region");
  });

  it("ciclos não repetem tabelas nem travam, e a menor distância vale", () => {
    expect(dist("a", 5, "references")).toEqual({ "public.a": 0, "public.b": 1, "public.c": 2 });
    expect(dist("a", 5, "both")).toEqual({ "public.a": 0, "public.b": 1, "public.c": 1 });
  });

  it("auto-relação e tabela sem relações ficam só com ela mesma", () => {
    expect(dist("emp", 3, "both")).toEqual({ "public.emp": 0 });
    expect(dist("lonely", 3, "both")).toEqual({ "public.lonely": 0 });
  });

  it("devolve só as tabelas alcançadas e as relações entre elas", () => {
    const result = lineage(TABLES, RELATIONS, "public.item", 1, "references");
    expect(result.tables.map((tb) => tb.name)).toEqual(["item", "order", "product"]);
    expect(result.relations.map((r) => r.name)).toEqual(["item_order_fk", "item_product_fk"]);
  });

  it("tabela desconhecida não alcança nada", () => {
    expect(lineage(TABLES, RELATIONS, "public.nope", 2, "both").tables).toEqual([]);
  });

  it("N fica entre 1 e 5", () => {
    expect([0, 3.4, 9, Number.NaN].map(clampDepth)).toEqual([1, 3, 5, 1]);
    expect(Object.keys(dist("item", 99, "references"))).toHaveLength(5);
  });
});
