import { describe, expect, it } from "vitest";
import { createSqlCode } from "./sql-code";
import { formatSql } from "./sql-format";

// o jsdom não implementa medição de texto, que o CodeMirror usa para desenhar a seleção
Range.prototype.getClientRects = () => [] as unknown as DOMRectList;
Range.prototype.getBoundingClientRect = () => new DOMRect();

describe("Formatar SQL", () => {
  it("Formata no dialeto do banco (PostgreSQL)", () => {
    const out = formatSql("select a::int, b from t where x ilike 'a%' and y = $1 order by 1", "postgresql");
    expect(out).toContain("SELECT");
    expect(out).toContain("a::int");
    expect(out).toContain("\nFROM");
  });

  it("Formata no dialeto do banco (MySQL)", () => {
    const out = formatSql("select `a`, b from `t` where x = 1 limit 5", "mysql");
    expect(out).toContain("`a`");
    expect(out).toContain("\nWHERE");
    expect(out).toMatch(/LIMIT\s+5/);
  });

  it("Sem seleção formata o script inteiro", () => {
    const code = createSqlCode({ doc: "select 1; select 2 from t", dialect: "mysql" });
    code.format();
    expect(code.getText()).toContain("SELECT\n  1;");
    expect(code.getText()).toContain("FROM");
  });

  it("Com seleção formata só a seleção", () => {
    const code = createSqlCode({ doc: "select 1;\nselect a from t", dialect: "postgresql" });
    const start = "select 1;\n".length;
    code.view.dispatch({ selection: { anchor: start, head: code.getText().length } });
    code.format();
    expect(code.getText().startsWith("select 1;\n")).toBe(true);
    expect(code.getText()).toContain("FROM");
  });

  it("Desfazer volta ao texto anterior em um passo", async () => {
    const { undo } = await import("@codemirror/commands");
    const original = "select a, b from t where a = 1";
    const code = createSqlCode({ doc: original, dialect: "postgresql" });
    code.format();
    expect(code.getText()).not.toBe(original);
    undo(code.view);
    expect(code.getText()).toBe(original);
  });

  it("Texto inválido ou vazio não altera nada", () => {
    expect(formatSql("   ", "mysql")).toBeNull();
    const code = createSqlCode({ doc: "", dialect: "mysql" });
    code.format();
    expect(code.getText()).toBe("");
  });
});

describe("Clicar na área do editor foca o editor", () => {
  it("(regressão) mousedown fora do texto foca e põe o cursor no fim", () => {
    const code = createSqlCode({ doc: "SELECT 1", dialect: "mysql" });
    document.body.append(code.root);
    code.root.dispatchEvent(new MouseEvent("mousedown", { bubbles: true, cancelable: true }));
    expect(code.view.state.selection.main.head).toBe(8);
    code.destroy();
  });
});
