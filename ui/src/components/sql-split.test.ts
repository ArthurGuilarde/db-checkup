import { describe, expect, it } from "vitest";
import { splitStatements, statementAt } from "./sql-split";

const texts = (sql: string, dialect: "postgresql" | "mysql" = "postgresql") => splitStatements(sql, dialect).map((s) => s.text);

describe("splitStatements", () => {
  it("separa por ; e ignora vazios", () => {
    expect(texts("SELECT 1;\n\nSELECT 2 ;;  ")).toEqual(["SELECT 1", "SELECT 2"]);
  });

  it("não corta dentro de aspas, comentários e $$ do PostgreSQL", () => {
    const sql = [
      "SELECT 'a;b', \"c;d\" -- comentário; com ponto e vírgula",
      "FROM t /* outro; */;",
      "CREATE FUNCTION f() RETURNS int AS $body$ SELECT 1; $body$ LANGUAGE sql;",
      "SELECT 'it''s; ok'",
    ].join("\n");
    expect(texts(sql)).toEqual([
      "SELECT 'a;b', \"c;d\" -- comentário; com ponto e vírgula\nFROM t /* outro; */",
      "CREATE FUNCTION f() RETURNS int AS $body$ SELECT 1; $body$ LANGUAGE sql",
      "SELECT 'it''s; ok'",
    ]);
  });

  it("MySQL: crase, # e barra invertida nas aspas", () => {
    expect(texts("SELECT `a;b` FROM t; # nota; aqui\nSELECT 'x\\';y'", "mysql")).toEqual(["SELECT `a;b` FROM t", "SELECT 'x\\';y'"]);
  });

  it("comentários antes do comando ficam fora dele", () => {
    const [first] = splitStatements("-- lista os pedidos\n/* x */ SELECT 1;");
    expect(first?.text).toBe("SELECT 1");
  });
});

describe("statementAt", () => {
  const sql = "SELECT 1;\nSELECT 2\n  FROM t;\n\nSELECT 3";
  it("acha o comando que contém o cursor", () => {
    expect(statementAt(sql, sql.indexOf("FROM"))?.text).toBe("SELECT 2\n  FROM t");
    expect(statementAt(sql, sql.indexOf("3"))?.text).toBe("SELECT 3");
  });
  it("logo depois do ; é o anterior; na linha em branco, o próximo", () => {
    expect(statementAt(sql, sql.indexOf(";") + 1)?.text).toBe("SELECT 1");
    expect(statementAt(sql, sql.indexOf("\n\n") + 1)?.text).toBe("SELECT 3");
  });
  it("no fim do texto é o último; texto vazio não tem comando", () => {
    expect(statementAt("SELECT 1;\n\n", 11)?.text).toBe("SELECT 1");
    expect(statementAt("   ", 1)).toBeNull();
  });
});
