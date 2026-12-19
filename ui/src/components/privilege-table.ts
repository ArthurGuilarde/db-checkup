/**
 * Tabela "Permissões recomendadas": uma linha por categoria do motor, com o que ela
 * libera, os privilégios e o script GRANT de exemplo (com Copiar). Depois de Testar, uma coluna
 * mostra se o usuário testado atende cada categoria (✓ atende, ✗ falta, ? não deu para verificar)
 * e destaca a atendida. Os nomes das categorias vêm do catálogo do Python, não dos textos da tela.
 */
import type { BridgeClient } from "../bridge/client";
import type { Engine, PrivilegeCatalog, PrivilegeCategory, PrivilegeReport } from "../bridge/commands";
import { bind, t } from "../i18n";
import { el } from "./dom";
import { loadCatalog, localized, missingText } from "./privileges";
import { createSqlBlock } from "./sql-block";

export interface PrivilegeTable {
  root: HTMLDetailsElement;
  /** Troca a tabela para o motor escolhido; o resultado do teste anterior some. */
  setEngine(engine: Engine): Promise<void>;
  /** Resultado do Testar: marca cada linha; null esconde a coluna de resultado. */
  setResult(report: PrivilegeReport | null): void;
}

export function createPrivilegeTable(client: BridgeClient, options: { open: boolean; engine: Engine }): PrivilegeTable {
  const summary = el("summary", "priv-summary");
  bind(summary, (node) => {
    node.textContent = t("privileges.title");
  });
  const intro = el("p", "priv-intro");
  const body = el("div", "priv-body");
  const root = el("details", "priv-details", summary, body) as HTMLDetailsElement;
  root.open = options.open;
  root.dataset.privileges = "table";
  let catalog: PrivilegeCatalog | null = null;
  let engine = options.engine;
  let report: PrivilegeReport | null = null;
  let token = 0;

  const adminLabel = (): string => t(engine === "postgresql" ? "privileges.adminPostgresql" : "privileges.adminMysql");

  /** O que falta só nesta categoria: tira o que já faltava na anterior (a lista é cumulativa). */
  const ownMissing = (index: number): string[] => {
    const all = catalog?.categories ?? [];
    const current = all[index];
    if (!report || !current) return [];
    const earlier = new Set(index > 0 ? (report.categories[all[index - 1]?.id ?? ""]?.missing ?? []) : []);
    return (report.categories[current.id]?.missing ?? []).filter((item) => !earlier.has(item));
  };

  const resultCell = (category: PrivilegeCategory, index: number): HTMLElement => {
    const status = report?.categories[category.id];
    const cell = el("td", "priv-result");
    cell.dataset.label = t("privileges.col.result");
    if (!status || !catalog) return cell;
    if (status.met === true) {
      cell.dataset.state = "met";
      cell.append(el("span", "priv-mark", "✓ "), t("privileges.met"));
    } else if (status.met === false) {
      cell.dataset.state = "missing";
      const own = ownMissing(index);
      cell.append(
        el("span", "priv-mark", "✗ "),
        own.length ? t("privileges.missing", { missing: missingText(catalog, own) }) : t("privileges.previousMissing"),
      );
    } else {
      cell.dataset.state = "unknown";
      cell.append(el("span", "priv-mark", "? "), t("privileges.unknown"));
    }
    return cell;
  };

  /** Célula com o nome da coluna ao lado: as linhas viram blocos, e o rótulo vem do `data-label`. */
  const cell = (column: "unlocks" | "privileges" | "script", content: Node | string, className?: string): HTMLElement => {
    const td = el("td", className, content);
    td.dataset.label = t(`privileges.col.${column}` as const);
    return td;
  };

  const paint = (): void => {
    if (!catalog) {
      body.replaceChildren(el("p", "muted", t("privileges.loading")));
      return;
    }
    const cat = catalog;
    const head = el(
      "tr",
      undefined,
      el("th", undefined, t("privileges.col.category")),
      el("th", undefined, t("privileges.col.unlocks")),
      el("th", undefined, t("privileges.col.privileges")),
      el("th", undefined, t("privileges.col.script")),
      ...(report ? [el("th", undefined, t("privileges.col.result"))] : []),
    );
    const rows = cat.categories.map((category, index) => {
      const row = el(
        "tr",
        undefined,
        el("th", "priv-name", localized(category.name)),
        cell("unlocks", localized(category.description)),
        cell("privileges", el("ul", "priv-list", ...category.privileges.map((p) => el("li", undefined, localized(p))))),
        cell("script", createSqlBlock({ sql: localized(category.grant_script), expanded: true, copyAction: "copy-grant" }).root, "priv-script"),
        ...(report ? [resultCell(category, index)] : []),
      );
      row.dataset.category = category.id;
      if (report && report.level === category.id) {
        row.dataset.level = "true";
        const badge = el("span", "priv-badge", t("privileges.levelBadge"));
        row.firstElementChild?.append(" ", badge);
      }
      return row;
    });
    const summaryLine = report
      ? el(
          "p",
          "priv-level",
          report.level
            ? t("privileges.levelIs", { category: localized(cat.categories.find((c) => c.id === report?.level)?.name ?? { pt: "", en: "" }) })
            : t("privileges.levelNone"),
        )
      : null;
    if (summaryLine) summaryLine.dataset.level = report?.level ?? "none";
    intro.textContent = t("privileges.intro", {
      category: localized(cat.categories[cat.categories.length - 1]?.name ?? { pt: "", en: "" }),
      what: adminLabel(),
    });
    const table = el("table", "priv-table", el("thead", undefined, head), el("tbody", undefined, ...rows));
    body.replaceChildren(intro, el("p", "muted priv-ladder", t("privileges.ladder")), ...(summaryLine ? [summaryLine] : []), el("div", "priv-scroll", table));
  };

  bind(root, paint);
  const setEngine = async (next: Engine): Promise<void> => {
    engine = next;
    report = null;
    const mine = ++token;
    catalog = null;
    paint();
    const loaded = await loadCatalog(client, next);
    if (mine !== token) return;
    catalog = loaded;
    if (!loaded) body.replaceChildren(el("p", "muted", t("privileges.loadFailed")));
    else paint();
  };
  paint();
  void setEngine(options.engine);
  return {
    root,
    setEngine,
    setResult(next) {
      report = next && catalog && next.engine === engine ? next : null;
      paint();
    },
  };
}
