import { afterEach, describe, expect, it, vi } from "vitest";
import type { AuditQuestionState, AuditReadinessResult, AuditRolloutResult } from "../bridge/commands";
import { setLanguage } from "../i18n";
import { diagnosticsResult, exactRules, pg17 } from "../test/fixtures";
import { expectOnlyLanguageTexts, fakeClient, type Handler } from "../test/helpers";
import { createAuditView, tableKeys } from "./audit";

const record = diagnosticsResult().connection;

function question(change: Partial<AuditQuestionState> & Pick<AuditQuestionState, "question">): AuditQuestionState {
  return { status: "meets", rules_total: 1, rules_ok: 1, missing: [], ...change };
}

function readiness(change: Partial<AuditReadinessResult> = {}): AuditReadinessResult {
  return {
    connection: record,
    version: pg17,
    rules: exactRules,
    language: "pt",
    read_at: "2026-12-17T21:00:00+00:00",
    questions: [
      question({
        question: "who",
        status: "fails",
        rules_ok: 0,
        missing: [
          { rule_id: "postgresql.audit.shared_accounts", kind: "finding", object: "app", title: "Conta compartilhada", suggestion: "Crie uma conta por pessoa.", severity: "warning" },
        ],
      }),
      question({ question: "when" }),
      question({ question: "where" }),
      question({
        question: "what",
        status: "partial",
        rules_total: 2,
        rules_ok: 1,
        missing: [{ rule_id: "postgresql.audit.tables_without_trigger", kind: "mark_tables", object: "", title: "Tabela sem trigger", suggestion: "", severity: "info" }],
      }),
      question({ question: "result" }),
    ],
    critical_tables: ["public.pedidos"],
    rules_run: 5,
    errors: [],
    duration_ms: 12,
    ...change,
  };
}

const names = { connection: record, read_at: "x", names: { engine: "postgresql", database: "d", truncated: false, schemas: [{ name: "public", tables: ["pedidos", "log", "clientes"] }] } };

function setup(handlers: Record<string, Handler>, extra: { printHtml?: (html: string) => void } = {}) {
  const { client, calls } = fakeClient({
    "schema.names": () => ({ ok: true, result: names }),
    ...handlers,
  });
  const view = createAuditView(client, { connectionId: () => 1, connection: () => record, askPassword: vi.fn(), ...extra });
  document.body.append(view.root);
  return { view, calls };
}

afterEach(() => {
  setLanguage("pt");
  document.body.replaceChildren();
});

describe("tela Auditoria > Prontidão", () => {
  it("Mostra as cinco perguntas com situação e o que falta em cada uma", async () => {
    const { view, calls } = setup({ "audit.readiness": () => ({ ok: true, result: readiness() }) });
    await view.refresh();
    expect(calls[0]).toEqual(["audit.readiness", { id: 1 }]);
    const cards = [...view.root.querySelectorAll<HTMLElement>(".audit-card")];
    expect(cards.map((c) => c.dataset.question)).toEqual(["who", "when", "where", "what", "result"]);
    expect(cards.map((c) => c.dataset.status)).toEqual(["fails", "meets", "meets", "partial", "meets"]);
    expect(cards[0]?.textContent).toContain("Não atende");
    expect(cards[0]?.textContent).toContain("Conta compartilhada");
    expect(cards[0]?.textContent).toContain("Crie uma conta por pessoa.");
    expect(cards[0]?.textContent).toContain("0 de 1 verificações ok");
    expect(cards[1]?.textContent).toContain("Nada falta nesta pergunta.");
    expect(cards[3]?.textContent).toContain("Parcial");
    expect(cards[3]?.textContent).toContain("Marque abaixo as tabelas críticas");
  });

  it("Lista as tabelas com as críticas marcadas e salva a escolha antes de reavaliar", async () => {
    let critical = ["public.pedidos"];
    const { view, calls } = setup({
      "audit.readiness": () => ({ ok: true, result: readiness({ critical_tables: critical }) }),
      "audit.set_critical": (p) => {
        critical = (p as { tables: string[] }).tables;
        return { ok: true, result: { id: 1, tables: critical } };
      },
    });
    await view.refresh();
    const boxes = [...view.root.querySelectorAll<HTMLInputElement>('input[name="audit-critical"]')];
    expect(boxes.map((b) => b.value)).toEqual(["public.pedidos", "public.log", "public.clientes"]);
    expect(boxes.map((b) => b.checked)).toEqual([true, false, false]);
    const log = boxes[1] as HTMLInputElement;
    log.checked = true;
    log.dispatchEvent(new Event("change"));
    view.root.querySelector<HTMLButtonElement>('[data-action="save-critical"]')?.click();
    await vi.waitFor(() => expect(calls.filter(([c]) => c === "audit.readiness")).toHaveLength(2));
    expect(calls.find(([c]) => c === "audit.set_critical")?.[1]).toEqual({ id: 1, tables: ["public.pedidos", "public.log"] });
    expect(view.result()?.critical_tables).toEqual(["public.pedidos", "public.log"]);
  });

  it("O filtro acha tabelas pelo nome", async () => {
    const { view } = setup({ "audit.readiness": () => ({ ok: true, result: readiness() }) });
    await view.refresh();
    const filter = view.root.querySelector('input[name="audit-filter"]') as HTMLInputElement;
    filter.value = "cli";
    filter.dispatchEvent(new Event("input"));
    expect([...view.root.querySelectorAll<HTMLInputElement>('input[name="audit-critical"]')].map((b) => b.value)).toEqual(["public.clientes"]);
  });

  it("Exporta .md pelo diálogo de salvar e imprime o PDF", async () => {
    const printed: string[] = [];
    const { view, calls } = setup(
      {
        "audit.readiness": () => ({ ok: true, result: readiness() }),
        "audit.report": () => ({ ok: true, result: { filename: "a.md", markdown: "# MD", html: "<html>PDF</html>", title: "t", partial: false, cancelled: false } }),
        "report.save": () => ({ ok: true, result: { path: "/tmp/a.md", cancelled: false } }),
      },
      { printHtml: (html) => printed.push(html) },
    );
    expect(view.root.querySelector<HTMLButtonElement>('[data-action="audit-export-md"]')?.disabled).toBe(true);
    await view.refresh();
    await view.exportMarkdown();
    expect(calls.find(([c]) => c === "report.save")?.[1]).toEqual({ filename: "a.md", content: "# MD" });
    await view.exportPdf();
    expect(printed).toEqual(["<html>PDF</html>"]);
  });

  it("pede a senha quando a conexão não está ligada e repete a leitura", async () => {
    let first = true;
    const askPassword = vi.fn().mockResolvedValue("segredo");
    const { client, calls } = fakeClient({
      "audit.readiness": () => {
        if (first) {
          first = false;
          return { ok: false, error: { code: "password_required", message: "senha", details: null } };
        }
        return { ok: true, result: readiness() };
      },
      "schema.names": () => ({ ok: true, result: names }),
    });
    const view = createAuditView(client, { connectionId: () => 1, connection: () => record, askPassword });
    document.body.append(view.root);
    await view.refresh();
    expect(askPassword).toHaveBeenCalledOnce();
    expect(calls.filter(([c]) => c === "audit.readiness").map(([, p]) => p)).toEqual([{ id: 1 }, { id: 1, password: "segredo" }]);
    expect(view.result()).not.toBeNull();
  });

  it("mostra o erro da leitura em linguagem simples, sem resultado", async () => {
    const { view } = setup({ "audit.readiness": () => ({ ok: false, error: { code: "query_failed", message: "sem permissão", details: null } }) });
    await view.refresh();
    expect(view.result()).toBeNull();
    expect(view.root.textContent).toContain("sem permissão");
  });

  it("fala só o idioma escolhido", async () => {
    const { view } = setup({ "audit.readiness": () => ({ ok: true, result: readiness() }) });
    await view.refresh();
    expectOnlyLanguageTexts(view.root);
  });

  it("tableKeys junta schema e tabela", () => {
    expect(tableKeys([{ name: "a", tables: ["x", "y"] }])).toEqual(["a.x", "a.y"]);
  });

  describe("Implantação guiada", () => {
    const plan = (change: Partial<AuditRolloutResult> = {}): AuditRolloutResult => ({
      connection: record,
      engine: "postgresql",
      safe_mode: false,
      tables: ["public.pedidos"],
      items: [
        { id: "trail_table", kind: "apply", title: "Criar a tabela de trilha", description: "d", statements: ["CREATE SCHEMA IF NOT EXISTS x"], steps: [], rule_ids: [], object: "" },
        { id: "trigger:public.pedidos", kind: "apply", title: "Criar o trigger", description: "d", statements: ["CREATE TRIGGER t"], steps: [], rule_ids: [], object: "" },
        { id: "manual:pgaudit", kind: "manual", title: "Instalar o pgaudit", description: "d", steps: ["Instale o pacote", "Reinicie"], statements: [], rule_ids: [], object: "" },
      ],
      ...change,
    });
    const run = { kind: "write", results: [{ sql: "x", columns: [], rows: [], row_count: 0, truncated: false, duration_ms: 1, error: null }], steps: [], duration_ms: 1, max_rows: 1, entry: null };

    async function ready(handlers: Record<string, Handler>) {
      const made = setup({ "audit.readiness": () => ({ ok: true, result: readiness() }), ...handlers });
      await made.view.refresh();
      return made;
    }
    const confirm = () => document.querySelector<HTMLButtonElement>('[data-action="confirm"]')?.click();

    it("Gera o plano e separa o que o app aplica do passo a passo", async () => {
      const { view, calls } = await ready({ "audit.rollout_plan": () => ({ ok: true, result: plan() }) });
      view.root.querySelector<HTMLButtonElement>('[data-action="rollout-generate"]')?.click();
      await vi.waitFor(() => expect(view.rollout.plan()).not.toBeNull());
      expect(calls.find(([c]) => c === "audit.rollout_plan")?.[1]).toMatchObject({ id: 1 });
      const items = [...view.root.querySelectorAll<HTMLElement>(".audit-rollout-item")];
      expect(items.map((i) => i.dataset.item)).toEqual(["trail_table", "trigger:public.pedidos", "manual:pgaudit"]);
      expect(items[0]?.querySelector('[data-action="rollout-apply"]')).not.toBeNull();
      expect(items[2]?.querySelector('[data-action="rollout-apply"]')).toBeNull();
      expect(items[2]?.querySelectorAll("li")).toHaveLength(2);
    });

    it("Aplica depois de confirmar, na ordem, como intervenção, e reavalia", async () => {
      const { view, calls } = await ready({
        "audit.rollout_plan": () => ({ ok: true, result: plan() }),
        "findings.run": () => ({ ok: true, result: run }),
      });
      await view.rollout.generate();
      view.root.querySelector<HTMLButtonElement>('[data-action="rollout-apply-all"]')?.click();
      await vi.waitFor(() => expect(document.querySelector('[data-action="confirm"]')).not.toBeNull());
      expect(calls.some(([c]) => c === "findings.run")).toBe(false);
      confirm();
      await vi.waitFor(() => expect(calls.filter(([c]) => c === "audit.readiness")).toHaveLength(2));
      const runs = calls.filter(([c]) => c === "findings.run").map(([, p]) => p);
      expect(runs).toEqual([
        { id: 1, statements: ["CREATE SCHEMA IF NOT EXISTS x"], rule_id: "audit.rollout:trail_table", confirmed: true },
        { id: 1, statements: ["CREATE TRIGGER t"], rule_id: "audit.rollout:trigger:public.pedidos", confirmed: true },
      ]);
    });

    it("(ADR-008): com o modo seguro ligado não aplica, só avisa", async () => {
      const { view, calls } = await ready({ "audit.rollout_plan": () => ({ ok: true, result: plan({ safe_mode: true }) }) });
      await view.rollout.generate();
      expect(view.root.querySelector<HTMLButtonElement>('[data-action="rollout-apply"]')?.disabled).toBe(true);
      expect(view.root.textContent).toContain("modo seguro está ligado");
      void view.rollout.apply(view.rollout.plan()?.items.slice(0, 1) ?? []);
      await vi.waitFor(() => expect(document.querySelector('[data-action="confirm"]')).not.toBeNull());
      confirm();
      expect(calls.some(([c]) => c === "findings.run")).toBe(false);
    });

    it("para no primeiro item que o banco recusa", async () => {
      const failing = { ...run, results: [{ ...run.results[0], error: { code: "x", message: "m", detail: "sem permissão" } }] };
      const { view, calls } = await ready({
        "audit.rollout_plan": () => ({ ok: true, result: plan() }),
        "findings.run": () => ({ ok: true, result: failing }),
      });
      await view.rollout.generate();
      const done = view.rollout.apply(view.rollout.plan()?.items.filter((i) => i.kind === "apply") ?? []);
      await vi.waitFor(() => expect(document.querySelector('[data-action="confirm"]')).not.toBeNull());
      confirm();
      expect(await done).toBe(0);
      expect(calls.filter(([c]) => c === "findings.run")).toHaveLength(1);
    });

    it("sem nada a implantar, diz isso; e fala só o idioma escolhido", async () => {
      const { view } = await ready({ "audit.rollout_plan": () => ({ ok: true, result: plan({ items: [] }) }) });
      await view.rollout.generate();
      expect(view.root.textContent).toContain("Não há nada a implantar");
      expectOnlyLanguageTexts(view.root);
    });
  });

  it("Alterna entre Prontidão e Rastro sem perder a leitura", async () => {
    const { view } = setup({ "audit.readiness": () => ({ ok: true, result: readiness() }) });
    await view.refresh();
    const readinessPanel = view.root.querySelector<HTMLElement>(".audit-readiness");
    expect(readinessPanel?.hidden).toBe(false);
    expect(view.trail.root.hidden).toBe(true);
    view.root.querySelector<HTMLButtonElement>('[data-section="trail"]')?.click();
    expect(readinessPanel?.hidden).toBe(true);
    expect(view.trail.root.hidden).toBe(false);
    view.root.querySelector<HTMLButtonElement>('[data-section="readiness"]')?.click();
    expect(readinessPanel?.hidden).toBe(false);
    expect(view.result()).not.toBeNull();
  });
});
