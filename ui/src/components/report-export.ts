import { FileDown, Printer } from "lucide";
import type { BridgeClient } from "../bridge/client";
import type { ConnectionRecord, ReportResult } from "../bridge/commands";
import { el } from "./dom";
import { icon } from "./icons";
import { newRunId, showProgress, showStatus } from "./progress";
import { showToast } from "./toast";
import { bind, bindAttr, bindText, t } from "../i18n";

export interface ReportExportDeps {
  connectionId: () => number;
  connection: (id: number) => ConnectionRecord | undefined;
  /** Aba aberta: o relatório é só dela. */
  tab: () => string;
  askPassword: (record: ConnectionRecord) => Promise<string | null>;
  /** Imprime o HTML do relatório (padrão: iframe escondido + print, onde o usuário salva como PDF). */
  printHtml?: (html: string) => void;
}

export interface ReportExport {
  root: HTMLElement;
  /** Gera o relatório da aba aberta; null se faltou senha, houve erro ou o usuário desistiu. */
  build(): Promise<ReportResult | null>;
  exportMarkdown(): Promise<void>;
  exportPdf(): Promise<void>;
}

/** Imprime o relatório num iframe escondido: o diálogo de impressão do sistema salva como PDF. */
export function printInFrame(html: string, doc: Document = document): void {
  const frame = doc.createElement("iframe");
  frame.setAttribute("aria-hidden", "true");
  frame.style.cssText = "position:fixed;width:0;height:0;border:0;visibility:hidden";
  frame.addEventListener("load", () => {
    const view = frame.contentWindow;
    view?.focus();
    view?.print();
    setTimeout(() => frame.remove(), 60_000);
  });
  frame.srcdoc = html;
  doc.body.append(frame);
}

/** Botões "Exportar relatório (.md)" e "Imprimir / salvar PDF" da aba do Diagnóstico. */
export function createReportExport(client: BridgeClient, deps: ReportExportDeps): ReportExport {
  const print = deps.printHtml ?? ((html: string) => printInFrame(html));
  let busy = false;

  async function build(): Promise<ReportResult | null> {
    const id = deps.connectionId();
    // andamento por regra + etapa (ler, formatar); o cancelamento vale até a montagem
    const runId = newRunId();
    const handle = showProgress(client, progressHost, runId);
    let res;
    try {
      res = await client.call("report.build", { id, tab: deps.tab(), run_id: runId });
      if (!res.ok && res.error.code === "password_required") {
        const record = deps.connection(id);
        const password = record ? await deps.askPassword(record) : null;
        if (password === null) return null;
        res = await client.call("report.build", { id, tab: deps.tab(), password, run_id: runId });
      }
    } finally {
      handle.stop();
    }
    if (!res.ok) {
      showToast(t("report.failed", { message: res.error.message }), { kind: "error", durationMs: 8000 });
      return null;
    }
    if (res.result.cancelled) {
      showToast(t("report.cancelled"), { kind: "info", durationMs: 6000 });
      return null;
    }
    if (res.result.partial) showToast(t("report.partial"), { kind: "warning", durationMs: 8000 });
    return res.result;
  }

  async function guarded(work: () => Promise<void>): Promise<void> {
    if (busy) return;
    busy = true;
    markBusy(true);
    try {
      await work();
    } finally {
      busy = false;
      markBusy(false);
    }
  }

  async function exportMarkdown(): Promise<void> {
    await guarded(async () => {
      const started = performance.now();
      const report = await build();
      if (!report) return;
      const saving = showStatus(progressHost, "progress.stage.save");
      let res;
      try {
        res = await client.call("report.save", { filename: report.filename, content: report.markdown });
      } finally {
        saving.stop();
      }
      if (!res.ok) {
        showToast(t("report.failed", { message: res.error.message }), { kind: "error", durationMs: 8000 });
      } else if (res.result.path) {
        const time = ((performance.now() - started) / 1000).toFixed(1);
        showToast(t("report.savedIn", { path: res.result.path, time }), { kind: "success", durationMs: 8000 });
      }
    });
  }

  async function exportPdf(): Promise<void> {
    await guarded(async () => {
      const report = await build();
      if (!report) return;
      const printing = showStatus(progressHost, "progress.stage.print");
      try {
        print(report.html);
      } finally {
        setTimeout(() => printing.stop(), 1500);
      }
      showToast(t("report.printHint"), { kind: "info", durationMs: 6000 });
    });
  }

  const mdButton = el("button", "btn btn-small", icon(FileDown), bindText(el("span"), "report.markdown"));
  bindAttr(mdButton, "title", "report.markdown");
  bindAttr(mdButton, "aria-label", "report.markdown");
  mdButton.type = "button";
  mdButton.dataset.action = "report-markdown";
  mdButton.addEventListener("click", () => void exportMarkdown());
  const pdfButton = el("button", "btn btn-small", icon(Printer), bindText(el("span"), "report.pdf"));
  bindAttr(pdfButton, "title", "report.pdf");
  bindAttr(pdfButton, "aria-label", "report.pdf");
  pdfButton.type = "button";
  pdfButton.dataset.action = "report-pdf";
  pdfButton.addEventListener("click", () => void exportPdf());
  const progressHost = el("div", "report-progress");
  progressHost.hidden = true;
  const root = el("div", "report-export", mdButton, pdfButton, progressHost);
  bind(root, (node) => node.setAttribute("title", t("report.hint")));

  function markBusy(value: boolean): void {
    mdButton.disabled = value;
    pdfButton.disabled = value;
  }

  return { root, build, exportMarkdown, exportPdf };
}
