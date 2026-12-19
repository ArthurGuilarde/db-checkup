import { FileDown, Printer, RefreshCw, Save } from "lucide";
import type { BridgeClient } from "../bridge/client";
import type {
  AuditMissing,
  AuditQuestion,
  AuditQuestionState,
  AuditReadinessResult,
  ConnectionRecord,
} from "../bridge/commands";
import { createAuditRollout, type AuditRollout } from "../components/audit-rollout";
import { createAuditTrail, type AuditTrail } from "../components/audit-trail";
import { el } from "../components/dom";
import { icon } from "../components/icons";
import { createLoadingArea, runLoading } from "../components/loading";
import { printInFrame } from "../components/report-export";
import { showToast } from "../components/toast";
import { bind, bindText, t, type MessageKey } from "../i18n";
import { formatDateTime } from "./tables-indexes";

export const QUESTIONS: AuditQuestion[] = ["who", "when", "where", "what", "result"];
/** Quantas tabelas a lista de escolha desenha de uma vez (o filtro acha o resto). */
export const MAX_TABLE_ROWS = 300;

export interface AuditDeps {
  connectionId: () => number;
  connection: (id: number) => ConnectionRecord | undefined;
  askPassword: (record: ConnectionRecord) => Promise<string | null>;
  /** Imprime o HTML do relatório (padrão: iframe + diálogo de impressão, onde se salva o PDF). */
  printHtml?: (html: string) => void;
}

export interface AuditView {
  root: HTMLElement;
  refresh(): Promise<AuditReadinessResult | null>;
  reset(): void;
  result(): AuditReadinessResult | null;
  /** Implantação guiada. */
  rollout: AuditRollout;
  /** Consulta do rastro. */
  trail: AuditTrail;
  /** Mostra a prontidão (com a implantação) ou o rastro. */
  showSection(section: "readiness" | "trail"): void;
  exportMarkdown(): Promise<void>;
  exportPdf(): Promise<void>;
}

/** "schema.tabela" a partir dos nomes que a leitura leve do banco devolve. */
export function tableKeys(schemas: { name: string; tables: string[] }[]): string[] {
  return schemas.flatMap((s) => s.tables.map((name) => `${s.name}.${name}`));
}

function missingText(item: AuditMissing): string {
  if (item.kind === "mark_tables") return t("audit.markTablesHint");
  if (item.kind === "error") return t("audit.unread", { rule: item.title, message: item.suggestion });
  return item.title;
}

function questionCard(state: AuditQuestionState): HTMLElement {
  const status = bindText(el("span", `audit-status audit-status-${state.status}`), `audit.status.${state.status}` as MessageKey);
  const rules = el("span", "muted audit-rules");
  bind(rules, (node) => {
    node.textContent = t("audit.rulesOk", { ok: String(state.rules_ok), total: String(state.rules_total) });
  });
  const head = el("div", "audit-card-head", bindText(el("h3"), `audit.q.${state.question}` as MessageKey), status, rules);
  const hint = bindText(el("p", "muted audit-hint"), `audit.hint.${state.question}` as MessageKey);
  const parts: HTMLElement[] = [head, hint];
  if (state.missing.length === 0) {
    parts.push(bindText(el("p", "audit-nothing"), "audit.nothingMissing"));
  } else {
    parts.push(bindText(el("h4", "audit-missing-title"), "audit.missing"));
    parts.push(
      el(
        "ul",
        "audit-missing",
        ...state.missing.map((item) => {
          const li = el("li", undefined, el("strong", undefined, missingText(item)));
          if (item.kind === "finding" && item.object) li.append(" ", el("code", "audit-object", item.object));
          if (item.kind === "finding" && item.suggestion) li.append(el("div", "muted", item.suggestion));
          return li;
        }),
      ),
    );
  }
  const card = el("section", "card audit-card", ...parts);
  card.dataset.question = state.question;
  card.dataset.status = state.status;
  return card;
}

/** Aba Auditoria > Prontidão: as cinco perguntas, o que falta e o relatório. Só leitura. */
export function createAuditView(client: BridgeClient, deps: AuditDeps): AuditView {
  let current: AuditReadinessResult | null = null;
  let names: string[] = [];
  let draft = new Set<string>();
  let filter = "";
  let busy = false;
  const typed = new Map<number, string>();

  const refreshButton = el("button", "btn btn-primary", icon(RefreshCw), bindText(el("span"), "audit.refresh"));
  refreshButton.type = "button";
  refreshButton.dataset.action = "refresh-audit";
  refreshButton.addEventListener("click", () => void view.refresh());
  const mdButton = el("button", "btn", icon(FileDown), bindText(el("span"), "audit.exportMd"));
  mdButton.type = "button";
  mdButton.dataset.action = "audit-export-md";
  mdButton.addEventListener("click", () => void view.exportMarkdown());
  const pdfButton = el("button", "btn", icon(Printer), bindText(el("span"), "audit.exportPdf"));
  pdfButton.type = "button";
  pdfButton.dataset.action = "audit-export-pdf";
  pdfButton.addEventListener("click", () => void view.exportPdf());
  mdButton.disabled = true;
  pdfButton.disabled = true;
  const readAt = el("span", "ti-read-at muted");

  const loading = createLoadingArea({ timeoutMs: 120_000, onRetry: () => void view.refresh() });
  const cards = el("div", "audit-cards");
  const picker = el("section", "card audit-picker");
  picker.hidden = true;
  const rollout = createAuditRollout(client, {
    connectionId: deps.connectionId,
    connection: deps.connection,
    askPassword: deps.askPassword,
    password: () => typed.get(deps.connectionId()),
    onApplied: () => void view.refresh(),
  });
  loading.content.append(cards, picker, rollout.root);

  const trail = createAuditTrail(client, {
    connectionId: deps.connectionId,
    connection: deps.connection,
    askPassword: deps.askPassword,
    password: () => typed.get(deps.connectionId()),
    rememberPassword: (id, password) => typed.set(id, password),
  });
  const readinessBody = el(
    "div",
    "audit-readiness",
    el("div", "ti-header", refreshButton, mdButton, pdfButton, readAt),
    bindText(el("p", "muted lock-intro"), "audit.intro"),
    loading.root,
  );
  const sectionButtons = (["readiness", "trail"] as const).map((name) => {
    const button = el("button", "btn audit-section", bindText(el("span"), `audit.sections.${name}` as MessageKey));
    button.type = "button";
    button.dataset.section = name;
    button.addEventListener("click", () => view.showSection(name));
    return button;
  });
  trail.root.hidden = true;
  const root = el("div", "audit-view", el("div", "audit-sections", ...sectionButtons), readinessBody, trail.root);
  bind(root, () => {
    if (current) render();
  });

  function updateReadAt(): void {
    readAt.textContent = current ? t("audit.readAt", { at: formatDateTime(current.read_at) }) : "";
  }

  function renderPicker(): void {
    const title = bindText(el("h3"), "audit.criticalTitle");
    const intro = bindText(el("p", "muted"), "audit.criticalIntro");
    const search = el("input", "field-input audit-filter");
    search.type = "search";
    search.name = "audit-filter";
    search.value = filter;
    bind(search, (node) => {
      node.placeholder = t("audit.filterPlaceholder");
      node.setAttribute("aria-label", t("audit.filterPlaceholder"));
    });
    const list = el("div", "audit-tables");
    const count = el("span", "muted audit-count");
    const paint = (): void => {
      const needle = filter.trim().toLowerCase();
      const matches = names.filter((n) => n.toLowerCase().includes(needle));
      // as marcadas vêm primeiro: o que já é crítico fica à vista
      const ordered = [...matches.filter((n) => draft.has(n)), ...matches.filter((n) => !draft.has(n))];
      list.replaceChildren(
        ...ordered.slice(0, MAX_TABLE_ROWS).map((name) => {
          const box = el("input");
          box.type = "checkbox";
          box.name = "audit-critical";
          box.value = name;
          box.checked = draft.has(name);
          box.addEventListener("change", () => {
            if (box.checked) draft.add(name);
            else draft.delete(name);
            count.textContent = t("audit.markedCount", { count: String(draft.size) });
          });
          return el("label", "audit-table", box, el("code", undefined, name));
        }),
      );
      if (names.length === 0) list.append(bindText(el("p", "muted"), "audit.noTables"));
      else if (matches.length > MAX_TABLE_ROWS) list.append(el("p", "muted", t("audit.moreTables", { count: String(matches.length - MAX_TABLE_ROWS) })));
      count.textContent = t("audit.markedCount", { count: String(draft.size) });
    };
    search.addEventListener("input", () => {
      filter = search.value;
      paint();
    });
    const save = el("button", "btn btn-primary", icon(Save), bindText(el("span"), "audit.saveCritical"));
    save.type = "button";
    save.dataset.action = "save-critical";
    save.addEventListener("click", () => void saveCritical());
    paint();
    picker.replaceChildren(title, intro, el("div", "audit-picker-bar", search, count, save), list);
    picker.hidden = false;
  }

  function render(): void {
    updateReadAt();
    if (!current) {
      cards.replaceChildren();
      picker.hidden = true;
      rollout.setReadiness(null);
      return;
    }
    const summary = el("p", "diag-rules muted", `${current.version.display}`);
    cards.replaceChildren(summary, ...current.questions.map(questionCard));
    renderPicker();
  }

  function fail(message: string): never {
    throw new Error(message);
  }

  async function load(id: number, record: ConnectionRecord): Promise<AuditReadinessResult> {
    let password = typed.get(id);
    let res = await client.call("audit.readiness", password === undefined ? { id } : { id, password });
    if (!res.ok && res.error.code === "password_required") {
      const asked = await deps.askPassword(record);
      if (asked === null) return fail(t("audit.noPassword"));
      password = asked;
      typed.set(id, asked);
      res = await client.call("audit.readiness", { id, password: asked });
    }
    if (!res.ok) return fail(res.error.message);
    // a escolha das tabelas usa a leitura leve (só os nomes); sem ela a lista fica vazia
    const tables = await client.call("schema.names", password === undefined ? { id } : { id, password });
    names = tables.ok ? tableKeys(tables.result.names.schemas) : [];
    return res.result;
  }

  async function saveCritical(): Promise<void> {
    const id = deps.connectionId();
    const saved = await client.call("audit.set_critical", { id, tables: [...draft] });
    if (!saved.ok) {
      showToast(t("audit.saveFailed", { message: saved.error.message }), { kind: "error", durationMs: 8000 });
      return;
    }
    showToast(t("audit.saved", { count: String(saved.result.tables.length) }), { kind: "success" });
    await view.refresh();
  }

  async function currentReport(): Promise<{ filename: string; markdown: string; html: string } | null> {
    if (!current) return null;
    const res = await client.call("audit.report", { id: deps.connectionId(), result: current });
    if (!res.ok) {
      showToast(t("report.failed", { message: res.error.message }), { kind: "error", durationMs: 8000 });
      return null;
    }
    return res.result;
  }

  async function guarded(work: () => Promise<void>): Promise<void> {
    if (busy) return;
    busy = true;
    try {
      await work();
    } finally {
      busy = false;
    }
  }

  const view: AuditView = {
    root,
    async refresh() {
      const id = deps.connectionId();
      const record = deps.connection(id);
      if (!record) return null;
      refreshButton.disabled = true;
      try {
        const result = await runLoading(loading, () => load(id, record), t("audit.step"));
        if (!result || deps.connectionId() !== id) return null;
        current = result;
        draft = new Set(result.critical_tables);
        mdButton.disabled = false;
        pdfButton.disabled = false;
        render();
        rollout.setReadiness(result);
        return result;
      } finally {
        refreshButton.disabled = false;
      }
    },
    reset() {
      current = null;
      names = [];
      draft = new Set();
      filter = "";
      mdButton.disabled = true;
      pdfButton.disabled = true;
      trail.reset();
      render();
    },
    result: () => current,
    rollout,
    trail,
    showSection(section) {
      readinessBody.hidden = section !== "readiness";
      trail.root.hidden = section !== "trail";
      for (const button of sectionButtons) button.classList.toggle("btn-primary", button.dataset.section === section);
    },
    exportMarkdown: () =>
      guarded(async () => {
        const report = await currentReport();
        if (!report) return;
        const res = await client.call("report.save", { filename: report.filename, content: report.markdown });
        if (!res.ok) {
          showToast(t("report.failed", { message: res.error.message }), { kind: "error", durationMs: 8000 });
        } else if (res.result.path) {
          showToast(t("audit.reportSaved", { path: res.result.path }), { kind: "success", durationMs: 8000 });
        }
      }),
    exportPdf: () =>
      guarded(async () => {
        const report = await currentReport();
        if (!report) return;
        (deps.printHtml ?? ((html: string) => printInFrame(html)))(report.html);
        showToast(t("report.printHint"), { kind: "info", durationMs: 6000 });
      }),
  };
  view.showSection("readiness");
  return view;
}
