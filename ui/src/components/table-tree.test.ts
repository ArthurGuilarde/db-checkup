import { afterEach, describe, expect, it, vi } from "vitest";
import { setLanguage } from "../i18n";
import { expectOnlyLanguageTexts } from "../test/helpers";
import { createTableTree, type TableTreeNames } from "./table-tree";

afterEach(() => {
  setLanguage("pt");
  document.body.replaceChildren();
});

const NAMES: TableTreeNames = {
  database: "shop",
  schemas: [
    { name: "public", tables: ["customers", "orders", "order_items"] },
    { name: "sales", tables: ["invoices"] },
  ],
};

function setup(names: TableTreeNames | null = NAMES) {
  const onChange = vi.fn();
  const tree = createTableTree({ onChange });
  document.body.append(tree.root);
  tree.setNames(names);
  return { tree, onChange };
}

const open = (root: ParentNode, node: string) => (root.querySelector(`[data-node="${node}"]`) as HTMLElement).click();
const leaves = (root: ParentNode) => [...root.querySelectorAll<HTMLElement>(".table-tree-leaf .table-tree-name")].map((n) => n.textContent);
const box = (root: ParentNode, key: string) => root.querySelector(`input[data-key="${key}"]`) as HTMLInputElement;

describe("Árvore de seleção de tabelas", () => {
  it("mostra o banco e os schemas fechados; as tabelas só aparecem ao abrir (sob demanda)", () => {
    const { tree } = setup();
    expect(tree.root.querySelector(".table-tree-name")?.textContent).toBe("shop");
    expect(leaves(tree.root)).toEqual([]);
    open(tree.root, "s:public");
    expect(leaves(tree.root)).toEqual(["customers", "orders", "order_items"]);
    open(tree.root, "s:public");
    expect(leaves(tree.root)).toEqual([]);
  });

  it("no MySQL (sem banco raiz) os schemas já são o primeiro nível", () => {
    const { tree } = setup({ database: "", schemas: NAMES.schemas });
    expect(tree.root.querySelector('[data-node="db"]')).toBeNull();
    expect(tree.root.querySelector('[data-node="s:sales"]')).not.toBeNull();
  });

  it("banco sem tabelas e nomes ainda não lidos têm texto próprio", () => {
    const loading = setup(null);
    expect(loading.tree.root.textContent).toContain("Lendo os nomes");
    const empty = setup({ database: "x", schemas: [] });
    expect(empty.tree.root.textContent).toContain("não tem tabelas");
  });
});

describe("Marcar tabelas, schema inteiro e buscar", () => {
  it("marca tabelas uma a uma e avisa a mudança", () => {
    const { tree, onChange } = setup();
    open(tree.root, "s:public");
    box(tree.root, "public.orders").click();
    expect(onChange).toHaveBeenLastCalledWith(["public.orders"]);
    expect(tree.selected()).toEqual(["public.orders"]);
    expect(tree.root.querySelector(".table-tree-count")?.textContent).toBe("1 de 4 tabelas marcadas");
    const schemaBox = tree.root.querySelector('[data-node="s:public"]')?.parentElement?.querySelector("input") as HTMLInputElement;
    expect(schemaBox.indeterminate).toBe(true);
  });

  it("marcar o schema marca todas as suas tabelas; desmarcar tira todas", () => {
    const { tree, onChange } = setup();
    const schemaBox = () => tree.root.querySelector('[data-node="s:public"]')?.parentElement?.querySelector("input") as HTMLInputElement;
    schemaBox().click();
    expect(onChange).toHaveBeenLastCalledWith(["public.customers", "public.orders", "public.order_items"]);
    expect(schemaBox().checked).toBe(true);
    schemaBox().click();
    expect(onChange).toHaveBeenLastCalledWith([]);
  });

  it("marcar o banco marca tudo, e Limpar marcação zera", () => {
    const { tree, onChange } = setup();
    (tree.root.querySelector('[data-node="db"]')?.parentElement?.querySelector("input") as HTMLInputElement).click();
    expect(tree.selected()).toHaveLength(4);
    (tree.root.querySelector(".table-tree-clear") as HTMLElement).click();
    expect(onChange).toHaveBeenLastCalledWith([]);
  });

  it("a busca por nome abre os grupos e mostra só as tabelas que casam; marcar o schema marca só elas", () => {
    const { tree } = setup();
    tree.setSearch("ORDER");
    expect(leaves(tree.root)).toEqual(["orders", "order_items"]);
    expect(tree.root.querySelector('[data-node="s:sales"]')).toBeNull();
    (tree.root.querySelector('[data-node="s:public"]')?.parentElement?.querySelector("input") as HTMLInputElement).click();
    expect(tree.selected()).toEqual(["public.orders", "public.order_items"]);
    tree.setSearch("zzz");
    expect(tree.root.textContent).toContain("Nenhuma tabela encontrada");
  });

  it("buscar pelo nome do schema mostra o schema com todas as tabelas; marcar o schema marca todas", () => {
    const { tree } = setup();
    tree.setSearch("SALES");
    expect(leaves(tree.root)).toEqual(["invoices"]);
    expect(tree.root.querySelector('[data-node="s:public"]')).toBeNull();
    tree.setSearch("publ");
    expect(leaves(tree.root)).toEqual(["customers", "orders", "order_items"]);
    (tree.root.querySelector('[data-node="s:public"]')?.parentElement?.querySelector("input") as HTMLInputElement).click();
    expect(tree.selected()).toEqual(["public.customers", "public.orders", "public.order_items"]);
  });

  it("busca `schema.tabela` filtra as tabelas só daquele schema", () => {
    const { tree } = setup();
    tree.setSearch("public.order");
    expect(leaves(tree.root)).toEqual(["orders", "order_items"]);
    expect(tree.root.querySelector('[data-node="s:sales"]')).toBeNull();
  });

  it("setSelected restaura a marcação lembrada sem avisar, e guarda nomes que sumiram do banco", () => {
    const { tree, onChange } = setup();
    tree.setSelected(["sales.invoices", "public.gone"]);
    expect(onChange).not.toHaveBeenCalled();
    open(tree.root, "s:sales");
    expect(box(tree.root, "sales.invoices").checked).toBe(true);
    expect(tree.selected()).toEqual(["sales.invoices", "public.gone"]);
  });

  it("aviso quando o banco tem tabelas demais", () => {
    const { tree } = setup({ ...NAMES, truncated: true });
    expect(tree.root.textContent).toContain("só as primeiras 4");
  });
});

describe("Componente usável fora do ER", () => {
  it("funciona sozinho, sem tela nem diagrama, e traduz tudo", () => {
    const { tree } = setup();
    open(tree.root, "s:public");
    expectOnlyLanguageTexts(tree.root);
  });
});

describe("Caixa geral da árvore", () => {
  const all = (root: ParentNode) => root.querySelector('input[name="table-tree-all"]') as HTMLInputElement;

  it("marca e desmarca todas as tabelas de todos os schemas, e fica parcial com parte marcada", () => {
    const { tree, onChange } = setup();
    expect(all(tree.root).checked).toBe(false);
    all(tree.root).click();
    expect(tree.selected()).toEqual(["public.customers", "public.orders", "public.order_items", "sales.invoices"]);
    expect(onChange).toHaveBeenLastCalledWith(tree.selected());
    expect(all(tree.root).checked).toBe(true);
    open(tree.root, "s:sales");
    box(tree.root, "sales.invoices").click();
    expect(all(tree.root).indeterminate).toBe(true);
    all(tree.root).click();
    expect(tree.selected()).toHaveLength(4);
    all(tree.root).click();
    expect(tree.selected()).toEqual([]);
  });

  it("com busca, marca só o que a busca mostra", () => {
    const { tree } = setup();
    tree.setSearch("order");
    all(tree.root).click();
    expect(tree.selected()).toEqual(["public.orders", "public.order_items"]);
  });

  it("fica desligada enquanto os nomes não chegam", () => {
    const { tree } = setup(null);
    expect(all(tree.root).disabled).toBe(true);
  });
});
