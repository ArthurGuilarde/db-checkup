/** Formatação de SQL: biblioteca empacotada no build, sem CDN (ADR-011). */
import { format } from "sql-formatter";
import type { Dialect } from "./sql-split";

/** Formata o SQL no dialeto da conexão; devolve null se o texto não puder ser formatado. */
export function formatSql(text: string, dialect: Dialect): string | null {
  if (!text.trim()) return null;
  try {
    return format(text, {
      language: dialect === "mysql" ? "mysql" : "postgresql",
      keywordCase: "upper",
      tabWidth: 2,
      linesBetweenQueries: 1,
    });
  } catch {
    return null;
  }
}
