import { Columns2 } from "lucide";
import type { BridgeClient } from "../bridge/client";
import type { CompareAction, CompareEntry, RulesCompare } from "../bridge/commands";
import { el } from "../components/dom";
import { copyText } from "../components/finding";
import { formatSql } from "../components/sql-format";
import { createSqlBlock } from "../components/sql-block";
import { icon } from "../components/icons";
import type { Layout } from "../components/layout";
import { bind, bindText, getLanguage, t, type MessageKey } from "../i18n";
import { ENGINE_LABELS } from "./connections";

export interface CompareDeps {
  /** Copia o texto; devolve false se não deu (padrão: área de transferência). */
  copy?: (text: string) => Promise<boolean>;
}

export interface CompareScreen {
  show(): Promise<void>;
  data(): RulesCompare | null;
  /** Escolhe a ação e os dois lados (chaves `engine-versão`) sem passar pela lista. */
  choose(action: string, a?: string, b?: string): void;
}

/** Nome de um lado: "PostgreSQL 17". */
export function sideLabel(side: { engine: string; target: string }): string {
  const engine = (ENGINE_LABELS as Record<string, string>)[side.engine] ?? side.engine;
  return `${engine} ${side.target}`;
}

const sideKey = (side: { engine: string; target: string }): string => `${side.engine}-${side.target}`;

/** {coluna} e {coluna:ident} viram ‹coluna›, para o iniciante ver que é o valor do achado. */
export function readable(text: string): string {
  return text.replace(/\{(\w+)(?::ident)?\}/g, "‹$1›");
}

function entryVersions(entry: CompareEntry): string {
  return entry.versions.max
    ? t("compare.versions", { min: entry.versions.min, max: entry.versions.max })
    : t("compare.versionsOpen", { min: entry.versions.min });
}

function codeBlock(
  sql: string,
  engine: string,
  copy: (text: string) => Promise<boolean>,
): HTMLElement {
  // SQL em linhas por cláusula, sem quebra no meio da instrução; o Copiar leva o SQL original
  const dialect = engine === "mysql" ? "mysql" : "postgresql";
  return createSqlBlock({
    sql,
    expanded: true,
    display: (text) => formatSql(text, dialect) ?? text,
    copy,
    copyAction: "compare-copy",
    className: "cmp-sql",
  }).root;
}

function heading(key: MessageKey): HTMLElement {
  return bindText(el("h4", "cmp-heading"), key);
}

function section(...children: Node[]): HTMLElement {
  return el("div", "cmp-section", ...children);
}

function renderSide(
  label: string,
  side: { engine: string; target: string } | undefined,
  entry: CompareEntry | null,
  copy: (text: string) => Promise<boolean>,
): HTMLElement {
  const column = el("section", "card cmp-side");
  column.dataset.side = label;
  const engine = side?.engine ?? "";
  if (!entry) {
    column.append(section(el("h3", "cmp-side-title", label)), el("p", "muted cmp-missing", t("compare.notCovered", { side: label })));
    return column;
  }
  const language = getLanguage();
  column.append(
    section(el("h3", "cmp-side-title", label), el("p", "cmp-title", entry.title[language]), el("p", "muted cmp-versions", entryVersions(entry))),
    section(heading("compare.technicalTerm"), el("code", "tech", entry.technical_term)),
    section(heading("compare.suggestion"), el("p", "cmp-text", readable(entry.suggestion[language]))),
    section(
      heading("compare.command"),
      ...(entry.suggested_sql
        ? [codeBlock(entry.suggested_sql, engine, copy), el("p", "muted cmp-note", t("compare.placeholderNote"))]
        : [el("p", "muted", t("compare.noCommand"))]),
    ),
    section(heading("compare.query"), codeBlock(entry.sql, engine, copy)),
  );
  return column;
}

/** Tela comparativa: a mesma ação lado a lado em dois bancos ou versões, direto do pacote de regras. */
export function createCompareScreen(layout: Layout, client: BridgeClient, deps: CompareDeps = {}): CompareScreen {
  const copy = deps.copy ?? copyText;
  let data: RulesCompare | null = null;
  let actionId = "";
  let a = "";
  let b = "";
  let body: HTMLElement | null = null;
  let shownCard: HTMLElement | null = null;
  let controls: { action: HTMLSelectElement; a: HTMLSelectElement; b: HTMLSelectElement } | null = null;
  // trocar a conexão ativa pela barra lateral refaz a Comparativa com o lado do banco novo
  let seen = layout.active.id();
  layout.active.subscribe((id) => {
    if (id === seen) return;
    seen = id;
    if (id === null || layout.getActiveNav() !== "compare") return;
    a = "";
    b = "";
    shownCard = null;
    void screen.show();
  });

  function actionTitle(action: CompareAction): string {
    const key = `compare.areas.${action.area}` as MessageKey;
    const area = t(key);
    // área sem tradução: mostra o id da área em vez da chave crua
    return `${area === key ? action.area : area} · ${action.title[getLanguage()]}`;
  }

  function renderBody(): void {
    if (!body || !data) return;
    const action = data.actions.find((x) => x.id === actionId);
    const sides = data.sides;
    const labelOf = (key: string): string => {
      const side = sides.find((s) => sideKey(s) === key);
      return side ? sideLabel(side) : key;
    };
    body.replaceChildren(
      ...(action
        ? [
            el(
              "div",
              "cmp-grid",
              renderSide(labelOf(a), sides.find((x) => sideKey(x) === a), action.sides[a] ?? null, copy),
              renderSide(labelOf(b), sides.find((x) => sideKey(x) === b), action.sides[b] ?? null, copy),
            ),
          ]
        : []),
    );
  }

  function fillControls(): void {
    if (!controls || !data) return;
    const current = data;
    controls.action.replaceChildren(
      ...current.actions.map((action) => {
        const option = el("option", undefined, actionTitle(action));
        option.value = action.id;
        return option;
      }),
    );
    for (const select of [controls.a, controls.b]) {
      select.replaceChildren(
        ...current.sides.map((side) => {
          const option = el("option", undefined, sideLabel(side));
          option.value = sideKey(side);
          return option;
        }),
      );
    }
    controls.action.value = actionId;
    controls.a.value = a;
    controls.b.value = b;
  }

  function choose(action: string, sideA?: string, sideB?: string): void {
    actionId = action;
    if (sideA) a = sideA;
    if (sideB) b = sideB;
    if (controls) {
      controls.action.value = actionId;
      controls.a.value = a;
      controls.b.value = b;
    }
    renderBody();
  }

  function field(labelKey: MessageKey, name: string, select: HTMLSelectElement): HTMLElement {
    select.name = name;
    return el("label", "field", bindText(el("span", "field-label"), labelKey), select);
  }

  const screen: CompareScreen = {
    data: () => data,
    choose,
    async show() {
      layout.setActiveNav("compare");
      layout.setPanelContent(null);
      // Voltar à Comparativa mostra a escolha e a comparação como estavam
      if (shownCard) {
        layout.main.replaceChildren(shownCard);
        return;
      }
      const header = el(
        "header",
        "conn-detail-header",
        el("span", "conn-detail-icon", icon(Columns2)),
        bindText(el("h2"), "compare.title"),
      );
      const card = el("section", "card diag-card cmp-screen", header, bindText(el("p", "muted"), "compare.intro"));
      layout.main.replaceChildren(card);
      shownCard = card;
      const res = await client.call("rules.compare");
      if (!res.ok) {
        card.append(el("p", "conn-status conn-status-error", res.error.message));
        return;
      }
      data = res.result;
      if (!data.actions.length || data.sides.length < 1) {
        card.append(bindText(el("p", "muted"), "compare.unavailable"));
        return;
      }
      const first = data.sides[0];
      const second = data.sides[1] ?? first;
      if (!first || !second) return;
      // por padrão: o primeiro banco contra o segundo (PostgreSQL 17 e MySQL 8.4 no pacote do MVP)
      actionId = data.actions.find((x) => x.id === actionId)?.id ?? data.actions[0]?.id ?? "";
      // o lado A é o do banco da conexão ativa (mesmo motor), quando o pacote tem esse lado
      const mine = data.sides.find((side) => side.engine === layout.active.info()?.engine) ?? first;
      const other = data.sides.find((side) => sideKey(side) !== sideKey(mine)) ?? second;
      a = data.sides.some((s) => sideKey(s) === a) ? a : sideKey(mine);
      b = data.sides.some((s) => sideKey(s) === b) ? b : sideKey(other);
      controls = { action: el("select", "field-input"), a: el("select", "field-input"), b: el("select", "field-input") };
      fillControls();
      controls.action.addEventListener("change", () => choose(controls?.action.value ?? ""));
      controls.a.addEventListener("change", () => choose(actionId, controls?.a.value));
      controls.b.addEventListener("change", () => choose(actionId, undefined, controls?.b.value));
      body = el("div", "cmp-body");
      const version = el("p", "muted cmp-package");
      bind(version, (node) => {
        node.textContent = t("compare.package", { version: data?.package_version ?? "—" });
        // idioma trocado: refaz os textos que dependem dele
        if (controls && data) {
          const keep = { action: actionId, a, b };
          fillControls();
          actionId = keep.action;
          controls.action.value = actionId;
        }
        renderBody();
      });
      card.append(
        el(
          "div",
          "cmp-controls",
          field("compare.action", "action", controls.action),
          field("compare.sideA", "side-a", controls.a),
          field("compare.sideB", "side-b", controls.b),
        ),
        version,
        body,
      );
    },
  };
  return screen;
}
