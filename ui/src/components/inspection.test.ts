import { afterEach, describe, expect, it, vi } from "vitest";
import { setLanguage } from "../i18n";
import { finding } from "../test/fixtures";
import { expectOnlyLanguageTexts } from "../test/helpers";
import { formatSql, renderInspection } from "./inspection";
import { rowSelection } from "./row-select";

afterEach(() => {
  setLanguage("pt");
  document.body.replaceChildren();
});

function grid(keys: string[]): HTMLTableElement {
  const table = document.createElement("table");
  table.innerHTML = `<tbody>${keys.map((k) => `<tr data-key="${k}"><td>${k}<button>x</button></td></tr>`).join("")}</tbody>`;
  document.body.append(table);
  return table;
}

describe("seleção de linha", () => {
  it("clique seleciona, setas movem e Esc limpa", () => {
    const seen: (string | null)[] = [];
    const selection = rowSelection((tr) => tr.dataset.key, (key) => seen.push(key));
    const table = grid(["a", "b", "c"]);
    selection.attach(table);
    table.querySelector<HTMLElement>('tr[data-key="b"] td')?.click();
    expect(selection.selected()).toBe("b");
    expect(table.querySelector(".row-selected")?.getAttribute("data-key")).toBe("b");
    table.dispatchEvent(new KeyboardEvent("keydown", { key: "ArrowDown", bubbles: true }));
    expect(selection.selected()).toBe("c");
    table.dispatchEvent(new KeyboardEvent("keydown", { key: "ArrowDown", bubbles: true }));
    expect(selection.selected()).toBe("c"); // não passa do fim
    table.dispatchEvent(new KeyboardEvent("keydown", { key: "ArrowUp", bubbles: true }));
    table.dispatchEvent(new KeyboardEvent("keydown", { key: "ArrowUp", bubbles: true }));
    expect(selection.selected()).toBe("a");
    table.dispatchEvent(new KeyboardEvent("keydown", { key: "Escape", bubbles: true }));
    expect(selection.selected()).toBeNull();
    expect(table.querySelector(".row-selected")).toBeNull();
    expect(seen).toEqual(["b", "c", "c", "b", "a", null]);
  });

  it("clique num botão da linha não seleciona", () => {
    const selection = rowSelection((tr) => tr.dataset.key, () => undefined);
    const table = grid(["a"]);
    selection.attach(table);
    table.querySelector<HTMLElement>("button")?.click();
    expect(selection.selected()).toBeNull();
  });

  it("na nova leitura remarca a linha e atualiza a Inspeção; se a linha sumiu, limpa", () => {
    const onSelect = vi.fn();
    const selection = rowSelection((tr) => tr.dataset.key, onSelect);
    selection.attach(grid(["a", "b"]));
    selection.select("b");
    document.body.replaceChildren();
    const again = grid(["a", "b"]);
    selection.attach(again);
    expect(again.querySelector(".row-selected")?.getAttribute("data-key")).toBe("b");
    expect(onSelect).toHaveBeenLastCalledWith("b", again.querySelector('tr[data-key="b"]'));
    document.body.replaceChildren();
    selection.attach(grid(["a"]));
    expect(selection.selected()).toBeNull();
    expect(onSelect).toHaveBeenLastCalledWith(null, null);
  });
});

describe("conteúdo da Inspeção", () => {
  it("formata a consulta de uma linha só e respeita a que já tem linhas", () => {
    expect(formatSql("SELECT a FROM t WHERE x = 1 ORDER BY a")).toBe("SELECT a\nFROM t\nWHERE x = 1\nORDER BY a");
    expect(formatSql("SELECT 1\n  FROM t")).toBe("SELECT 1\n  FROM t");
  });

  it("mostra detalhes, a consulta com rótulo, só os achados do item e as ações", () => {
    const action = document.createElement("button");
    action.textContent = "Encerrar";
    const root = renderInspection(() => ({
      kind: "session",
      title: "Sessão 7",
      fields: [{ label: "Usuário", value: "rpa" }],
      query: { label: "Última consulta (já terminou)", sql: "UPDATE t SET a = 1 WHERE b = 2" },
      findings: [finding({ title: "Transação longa" })],
      actions: action,
    }));
    document.body.append(root);
    expect(root.dataset.kind).toBe("session");
    expect(root.querySelector(".inspection-title")?.textContent).toBe("Sessão 7");
    expect(root.querySelector("dd")?.textContent).toBe("rpa");
    expect(root.querySelector(".inspection-heading")?.textContent).toBe("Última consulta (já terminou)");
    expect(root.querySelector(".sql-block-text")?.textContent).toBe("UPDATE t\nSET a = 1\nWHERE b = 2");
    expect(root.querySelectorAll(".inspection-findings .finding")).toHaveLength(1);
    expect(root.querySelector(".inspection-actions button")?.textContent).toBe("Encerrar");
  });

  it("sem achados diz isso e troca de idioma sem misturar textos", () => {
    const root = renderInspection(() => ({ kind: "table", title: "public.orders", fields: [], findings: [] }));
    document.body.append(root);
    expect(root.querySelector(".inspection-none")?.textContent).toBe("Nenhum problema encontrado neste item.");
    setLanguage("en");
    expect(root.querySelector(".inspection-none")?.textContent).toBe("No problem found for this item.");
    expectOnlyLanguageTexts(root);
  });

  it("Item que nunca tem achados (Acessos) não mostra a seção Achados (0)", () => {
    const root = renderInspection(() => ({ kind: "access-user", title: "ana", fields: [{ label: "Estado", value: "Ativo" }], findings: [], hideFindings: true }));
    expect(root.querySelector(".inspection-none")).toBeNull();
    expect(root.querySelectorAll(".inspection-heading")).toHaveLength(0);
    expect(root.querySelector(".inspection-fields dt")?.textContent).toBe("Estado");
  });
});
