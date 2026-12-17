import { afterEach, describe, expect, it, vi } from "vitest";
import type { ConnectionRecord, ReportResult } from "../bridge/commands";
import { setLanguage } from "../i18n";
import { diagnosticsResult } from "../test/fixtures";
import { fakeClient, type Handler } from "../test/helpers";
import { createReportExport, printInFrame } from "./report-export";

afterEach(() => {
  setLanguage("pt");
  document.body.replaceChildren();
});

const tick = () => new Promise((resolve) => setTimeout(resolve, 0));
const record: ConnectionRecord = diagnosticsResult().connection;
const report: ReportResult = {
  filename: "dbcheckup-overview-x.md",
  markdown: "# Relatório\n",
  html: "<!DOCTYPE html><p>oi</p>",
  title: "Relatório",
  partial: false,
  cancelled: false,
};

function setup(handlers: Record<string, Handler> = {}, tab = "clients") {
  const { client, calls } = fakeClient({
    "report.build": () => ({ ok: true, result: report }),
    "report.save": () => ({ ok: true, result: { path: "C:\\x\\r.md", cancelled: false } }),
    ...handlers,
  });
  const print = vi.fn();
  const askPassword = vi.fn(() => Promise.resolve("segredo"));
  const exp = createReportExport(client, {
    connectionId: () => 1,
    connection: () => record,
    tab: () => tab,
    askPassword,
    printHtml: print,
  });
  document.body.append(exp.root);
  return { exp, calls, print, askPassword };
}

describe("exportar relatório da aba", () => {
  it("gera o relatório da aba aberta e grava pelo Salvar como", async () => {
    const { exp, calls } = setup();
    (exp.root.querySelector('[data-action="report-markdown"]') as HTMLElement).click();
    await tick();
    expect(calls.find(([c]) => c === "report.build")?.[1]).toEqual({ id: 1, tab: "clients" });
    expect(calls.find(([c]) => c === "report.save")?.[1]).toEqual({
      filename: "dbcheckup-overview-x.md",
      content: "# Relatório\n",
    });
    expect(document.body.textContent).toContain("C:\\x\\r.md");
  });

  it("cancelar o Salvar como não avisa que salvou", async () => {
    const { exp } = setup({ "report.save": () => ({ ok: true, result: { path: null, cancelled: true } }) });
    await exp.exportMarkdown();
    expect(document.body.textContent).not.toContain("Relatório salvo");
  });

  it("PDF imprime o HTML do relatório", async () => {
    const { exp, print } = setup();
    (exp.root.querySelector('[data-action="report-pdf"]') as HTMLElement).click();
    await tick();
    expect(print).toHaveBeenCalledWith(report.html);
  });

  it("pede a senha quando a conexão não está ligada e tenta de novo com ela", async () => {
    const build = vi
      .fn<Handler>()
      .mockReturnValueOnce({ ok: false, error: { code: "password_required", message: "senha" } })
      .mockReturnValueOnce({ ok: true, result: report });
    const { exp, calls, askPassword } = setup({ "report.build": build });
    await exp.exportMarkdown();
    expect(askPassword).toHaveBeenCalledOnce();
    expect(calls.filter(([c]) => c === "report.build")[1]?.[1]).toEqual({ id: 1, tab: "clients", password: "segredo" });
  });

  it("avisa quando parte da aba ficou sem leitura", async () => {
    const { exp } = setup({ "report.build": () => ({ ok: true, result: { ...report, partial: true } }) });
    await exp.exportMarkdown();
    expect(document.body.textContent).toContain("não pôde ser lida");
  });

  it("mostra o erro sem salvar nada", async () => {
    const { exp, calls } = setup({
      "report.build": () => ({ ok: false, error: { code: "connection_failed", message: "caiu" } }),
    });
    await exp.exportMarkdown();
    expect(calls.find(([c]) => c === "report.save")).toBeUndefined();
    expect(document.body.textContent).toContain("caiu");
  });

  it("printInFrame monta um iframe escondido com o HTML", () => {
    printInFrame("<p>x</p>");
    const frame = document.querySelector("iframe") as HTMLIFrameElement;
    expect(frame.srcdoc).toBe("<p>x</p>");
    expect(frame.getAttribute("aria-hidden")).toBe("true");
  });

  it("mostra o andamento com etapa e o aviso final traz o caminho e o tempo", async () => {
    const { exp } = setup({
      "progress.get": () => ({
        ok: true,
        result: {
          run_id: "x", total: 4, done: 2, percent: 50, rule_id: "r", title: { pt: "Regra", en: "Rule" },
          technical_term: null, elapsed_ms: 1200, finished: false, cancelled: false, stage: "read",
        },
      }),
      "report.build": async () => {
        await new Promise((resolve) => setTimeout(resolve, 400));
        return { ok: true, result: report };
      },
    });
    const pending = exp.exportMarkdown();
    await new Promise((resolve) => setTimeout(resolve, 100));
    expect(exp.root.querySelector(".progress-spinner")).not.toBeNull();
    expect(exp.root.textContent).toContain("Lendo o banco");
    await pending;
    expect(exp.root.querySelector(".progress-panel")).toBeNull();
    expect(document.body.textContent).toMatch(/C:\\x\\r\.md \(\d+\.\d s\)/);
  });

  it("cancelado na leitura não grava arquivo", async () => {
    const { exp, calls } = setup({
      "report.build": () => ({ ok: true, result: { ...report, markdown: "", cancelled: true } }),
    });
    await exp.exportMarkdown();
    expect(calls.some(([c]) => c === "report.save")).toBe(false);
    expect(document.body.textContent).toContain("nenhum arquivo foi gravado");
  });
});

describe("botões de exportar em janela estreita", () => {
  it("cada botão leva o nome na dica e no rótulo de acessibilidade, para ficar só o ícone quando falta espaço", () => {
    const { exp } = setup();
    for (const action of ["report-markdown", "report-pdf"]) {
      const button = exp.root.querySelector<HTMLElement>(`[data-action="${action}"]`);
      expect(button?.getAttribute("title")).toBe(button?.textContent);
      expect(button?.getAttribute("aria-label")).toBe(button?.textContent);
    }
  });
});
