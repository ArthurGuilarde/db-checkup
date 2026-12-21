import { afterEach, describe, expect, it, vi } from "vitest";
import type { ConnectionRecord } from "../bridge/commands";
import { createLayout } from "../components/layout";
import { setLanguage } from "../i18n";
import { clientSession, clientsResult, diagnosticsResult, exactRules, finding, tablesIndexesResult } from "../test/fixtures";
import { fakeClient, type Handler } from "../test/helpers";
import { createDiagnosticsScreen, renderResult } from "./diagnostics";

afterEach(() => setLanguage("pt"));

const record = diagnosticsResult().connection;

function setup(handlers: Record<string, Handler>, records: ConnectionRecord[] = [record], askPassword = vi.fn()) {
  const layout = createLayout();
  const { client, calls } = fakeClient(handlers);
  const screen = createDiagnosticsScreen(layout, client, () => records, { askPassword });
  return { layout, screen, calls, askPassword };
}

describe("tela de diagnóstico", () => {
  it("sem conexões pede para cadastrar", () => {
    const { layout, screen } = setup({}, []);
    screen.show();
    expect(layout.main.textContent).toContain("Cadastre uma conexão");
  });

  it("roda o diagnóstico da conexão e área escolhidas e mostra os achados", async () => {
    const { layout, screen, calls } = setup({
      "diagnostics.run": () => ({ ok: true, result: diagnosticsResult() }),
    });
    screen.show();
    const area = layout.main.querySelector<HTMLSelectElement>('select[name="area"]');
    if (area) area.value = "tables";
    layout.main.querySelector<HTMLButtonElement>('[data-action="run-diagnostics"]')?.click();
    await vi.waitFor(() => expect(layout.main.querySelector(".finding")).not.toBeNull());
    expect(calls.filter(([c]) => c === "diagnostics.run")).toEqual([["diagnostics.run", { id: 1, area: "tables" }]]);
    expect(layout.main.textContent).toContain("Achados: 1 · regras rodadas: 1");
    expect(layout.main.textContent).toContain("postgresql-17 · pacote de regras 0.1.0");
  });

  it("pede a senha quando não está no cofre", async () => {
    const askPassword = vi.fn().mockResolvedValue("digitada");
    const { screen, calls } = setup(
      {
        "diagnostics.run": (p) =>
          (p as { password?: string }).password
            ? { ok: true, result: diagnosticsResult() }
            : { ok: false, error: { code: "password_required", message: "x" } },
      },
      [record],
      askPassword,
    );
    const result = await screen.run(1, null);
    expect(result?.findings).toHaveLength(1);
    expect(calls.at(-1)).toEqual(["diagnostics.run", { id: 1, area: null, password: "digitada" }]);
  });

  it("erro de conexão aparece explicado", async () => {
    const { layout, screen } = setup({
      "diagnostics.run": () => ({ ok: false, error: { code: "auth_failed", message: "x", details: { detail: "FATAL" } } }),
    });
    screen.show();
    layout.main.querySelector<HTMLButtonElement>('[data-action="run-diagnostics"]')?.click();
    await vi.waitFor(() => expect(layout.main.querySelector(".conn-status-error")).not.toBeNull());
    expect(layout.main.textContent).toContain("Usuário ou senha incorretos");
  });
});

describe("abas", () => {
  it("abre no Inventário, que lê sozinho na primeira vez; Achados é a última aba", async () => {
    const { layout, screen, calls } = setup({
      "inventory.tables_indexes": () => ({ ok: true, result: tablesIndexesResult() }),
    });
    screen.show();
    expect([...layout.main.querySelectorAll(".diag-tab")].map((b) => b.textContent)).toEqual([
      "Inventário",
      "Sessões",
      "Logs de acesso",
      "Bloqueios",
      "Servidor",
      "Usuários",
      "Acessos",
      "Consultas",
      "Auditoria",
      "Escuta",
      "Acompanhar",
      "Achados",
    ]);
    expect(layout.main.querySelector('[data-tab="tables-indexes"]')?.getAttribute("aria-selected")).toBe("true");
    await vi.waitFor(() => expect(layout.main.querySelector(".ti-table")).not.toBeNull());
    expect(layout.main.querySelector<HTMLElement>('[data-action="run-diagnostics"]')?.closest<HTMLElement>(".diag-panel")?.hidden).toBe(true);
    // voltar à aba não lê de novo
    layout.main.querySelector<HTMLElement>('[data-tab="overview"]')?.click();
    layout.main.querySelector<HTMLElement>('[data-tab="tables-indexes"]')?.click();
    expect(calls.filter(([c]) => c === "inventory.tables_indexes")).toHaveLength(1);
  });

  it("Exportar/imprimir ficam no cabeçalho e o pacote de regras só aparece em Achados", () => {
    const { layout, screen } = setup({
      "inventory.tables_indexes": () => ({ ok: true, result: tablesIndexesResult() }),
    });
    screen.show();
    const tabs = layout.main.querySelector(".diag-tabs");
    expect(tabs?.querySelector(".report-export")).toBeNull();
    expect(layout.main.querySelector(".conn-detail-header .report-export")).not.toBeNull();
    const rules = layout.main.querySelector<HTMLElement>(".rules-package");
    expect(rules?.hidden).toBe(true);
    layout.main.querySelector<HTMLElement>('[data-tab="overview"]')?.click();
    expect(rules?.hidden).toBe(false);
    layout.main.querySelector<HTMLElement>('[data-tab="clients"]')?.click();
    expect(rules?.hidden).toBe(true);
  });

  it("show(id, aba) abre direto na aba; trocar de conexão lê a nova", async () => {
    const second = { ...record, id: 2, name: "Conn 2" };
    const { layout, screen, calls } = setup(
      { "inventory.tables_indexes": () => ({ ok: true, result: tablesIndexesResult() }) },
      [record, second],
    );
    screen.show(2, "tables-indexes");
    await vi.waitFor(() => expect(calls).toContainEqual(["inventory.tables_indexes", { id: 2 }]));
    layout.setActiveNav("diagnostics");
    layout.active.set(1);
    await vi.waitFor(() => expect(calls).toContainEqual(["inventory.tables_indexes", { id: 1 }]));
  });
});

describe("aba de bloqueios", () => {
  it("Abre lendo os bloqueios; sair da aba mantém a atualização automática em segundo plano", async () => {
    const { layout, screen, calls } = setup({
      "diagnostics.run": () => ({ ok: true, result: diagnosticsResult({ area: "locks", findings: [] }) }),
    });
    screen.show(1, "locks");
    await vi.waitFor(() => expect(layout.main.querySelector(".lock-none")).not.toBeNull());
    expect(calls).toContainEqual(["diagnostics.run", { id: 1, area: "locks" }]);
    screen.locks()?.setAuto(5);
    expect(layout.main.querySelector<HTMLInputElement>('input[name="auto-refresh"]')?.checked).toBe(true);
    layout.main.querySelector<HTMLElement>('[data-tab="overview"]')?.click();
    expect(layout.main.querySelector<HTMLInputElement>('input[name="auto-refresh"]')?.checked).toBe(true);
    screen.locks()?.stop();
  });
});

describe("aba de logs de acesso", () => {
  it("abre lendo o log de acesso da conexão", async () => {
    const { layout, screen, calls } = setup({
      "logs.access": () => ({
        ok: false,
        error: { code: "permission_denied", message: "x", details: { detail: "42501" } },
      }),
    });
    screen.show(1, "access-log");
    await vi.waitFor(() => expect(calls).toContainEqual(["logs.access", { id: 1 }]));
    expect(screen.accessLog()).not.toBeNull();
    expect(layout.main.querySelector('[data-tab="access-log"]')?.getAttribute("aria-selected")).toBe("true");
  });

  it("relê o log ao voltar para a aba", async () => {
    const { layout, screen, calls } = setup({
      "logs.access": () => ({ ok: false, error: { code: "timeout", message: "x" } }),
      "diagnostics.run": () => ({ ok: true, result: diagnosticsResult() }),
    });
    screen.show(1, "access-log");
    const reads = () => calls.filter(([c]) => c === "logs.access").length;
    await vi.waitFor(() => expect(reads()).toBe(1));
    layout.main.querySelector<HTMLElement>('[data-tab="overview"]')?.click();
    layout.main.querySelector<HTMLElement>('[data-tab="access-log"]')?.click();
    await vi.waitFor(() => expect(reads()).toBe(2));
  });
});

describe("resultado", () => {
  it("regra que falhou aparece com explicação e detalhe técnico, ao lado dos achados", () => {
    const node = renderResult(
      diagnosticsResult({
        errors: [
          {
            rule_id: "postgresql.locks.x",
            title: "Bloqueios",
            code: "permission_denied",
            message: "x",
            detail: "permission denied for pg_locks",
          },
        ],
      }),
    );
    expect(node.querySelector(".diag-errors")?.textContent).toContain("não tem permissão");
    expect(node.querySelector(".diag-errors")?.textContent).toContain("permission denied for pg_locks");
    expect(node.querySelectorAll(".finding")).toHaveLength(1);
  });

  it("sem achados diz que está tudo certo; sem regras, que nenhuma vale", () => {
    expect(renderResult(diagnosticsResult({ findings: [] })).textContent).toContain("Nenhum problema");
    expect(renderResult(diagnosticsResult({ findings: [], rules_run: 0 })).textContent).toContain(
      "Nenhuma regra",
    );
  });

  it("avisa quando as regras são de outra versão", () => {
    const node = renderResult(
      diagnosticsResult({ rules: { ...exactRules, status: "nearest", detected: "16" }, findings: [finding()] }),
    );
    expect(node.querySelector(".rules-warning")).not.toBeNull();
  });
});

describe("abas claras: achados × inventário", () => {
  const handlers = {
    "diagnostics.run": () => ({ ok: true, result: diagnosticsResult() }),
    "inventory.tables_indexes": () => ({ ok: true, result: tablesIndexesResult() }),
  };

  it("cada aba tem um subtítulo que diz o que mostra", async () => {
    const { layout, screen } = setup(handlers);
    screen.show();
    const panels = layout.main.querySelectorAll<HTMLElement>(".diag-panel");
    expect(panels[0]?.querySelector(".diag-scope")?.textContent).toContain("só aparecem os problemas");
    expect(panels[1]?.querySelector(".diag-scope")?.textContent).toContain("inventário completo");
  });

  it("do achado leva ao mesmo objeto no inventário", async () => {
    const { layout, screen } = setup(handlers);
    screen.show();
    layout.main.querySelector<HTMLButtonElement>('[data-action="run-diagnostics"]')?.click();
    await vi.waitFor(() => expect(layout.main.querySelector(".finding")).not.toBeNull());
    layout.main.querySelector<HTMLButtonElement>('[data-action="open-inventory"]')?.click();
    await vi.waitFor(() => expect(screen.tablesIndexes()?.result()).not.toBeNull());
    expect(layout.main.querySelector('[data-tab="tables-indexes"]')?.getAttribute("aria-selected")).toBe("true");
    expect(layout.main.querySelector(".ti-focus-label")?.textContent).toContain("public.audit_log");
  });

  it("do inventário leva de volta aos achados da mesma tabela", async () => {
    const { layout, screen } = setup(handlers);
    screen.show();
    layout.main.querySelector<HTMLButtonElement>('[data-action="run-diagnostics"]')?.click();
    await vi.waitFor(() => expect(layout.main.querySelector(".finding")).not.toBeNull());
    layout.main.querySelector<HTMLButtonElement>('[data-action="open-inventory"]')?.click();
    await vi.waitFor(() => expect(screen.tablesIndexes()?.result()).not.toBeNull());
    layout.main.querySelector<HTMLButtonElement>('[data-action="focus-findings"]')?.click();
    expect(layout.main.querySelector('[data-tab="overview"]')?.getAttribute("aria-selected")).toBe("true");
    const card = layout.main.querySelector(".diag-output .finding");
    expect(card?.classList.contains("finding-flash")).toBe(true);
    expect(card?.classList.contains("finding-open")).toBe(true);
  });
});

describe("conexão ativa global nas telas", () => {
  const second = { ...record, id: 2, name: "Outro banco" } as ConnectionRecord;
  const handlers = { "diagnostics.run": () => ({ ok: true, result: diagnosticsResult() }) };

  it("abre na conexão ativa global, não na primeira da lista", () => {
    window.localStorage.clear();
    const { layout, screen } = setup(handlers, [record, second]);
    layout.active.describe([record, second]);
    layout.active.set(2);
    screen.show();
    expect((layout.main.querySelector('[data-connection]') as HTMLElement).dataset.connection).toBe("2");
  });

  it("trocar a ativa pela barra lateral refaz a tela no banco novo", () => {
    window.localStorage.clear();
    const { layout, screen } = setup(handlers, [record, second]);
    layout.active.describe([record, second]);
    layout.setActiveNav("diagnostics");
    screen.show(1);
    expect(layout.active.id()).toBe(1);
    layout.active.set(2);
    expect((layout.main.querySelector('[data-connection]') as HTMLElement).dataset.connection).toBe("2");
  });

  it("a tela não tem menu de conexão: o banco é o da barra lateral", () => {
    window.localStorage.clear();
    const { layout, screen } = setup(handlers, [record, second]);
    layout.active.describe([record, second]);
    screen.show(1);
    expect(layout.main.querySelector('select[name="connection"]')).toBeNull();
  });

  it("fora da tela de Diagnóstico a troca não monta a tela por cima da atual", () => {
    window.localStorage.clear();
    const { layout, screen } = setup(handlers, [record, second]);
    layout.active.describe([record, second]);
    screen.show(1);
    layout.setActiveNav("settings");
    layout.main.replaceChildren(document.createElement("p"));
    layout.active.set(2);
    expect(layout.main.querySelector(".diag-card")).toBeNull();
  });
});

describe("a Inspeção só muda pela aba visível", () => {
  /** Sessões com a 4242 mais velha a cada leitura, como no servidor de verdade, e o Inventário. */
  function setupTabs() {
    let seconds = 3;
    const env = setup({
      "inventory.tables_indexes": () => ({ ok: true, result: tablesIndexesResult() }),
      "clients.list": () => {
        const result = clientsResult();
        result.clients.sessions[0] = clientSession({ query_seconds: seconds++ });
        return { ok: true, result };
      },
    });
    document.body.append(env.layout.root);
    env.screen.show(1, "clients");
    return env;
  }
  const tab = (layout: ReturnType<typeof createLayout>, value: string): void =>
    layout.main.querySelector<HTMLElement>(`[data-tab="${value}"]`)?.click();
  const clickSession = (layout: ReturnType<typeof createLayout>, pid: string): void =>
    layout.main.querySelector<HTMLElement>(`tr[data-pid="${pid}"] td:nth-child(2)`)?.click();
  const clickTable = (layout: ReturnType<typeof createLayout>): void =>
    layout.main.querySelector<HTMLElement>('.ti-table[data-kind="tables"] tbody tr td')?.click();

  afterEach(() => document.body.replaceChildren());

  it("a atualização de Sessões em segundo plano não troca a Inspeção aberta em outra aba", async () => {
    const { layout, screen } = setupTabs();
    await vi.waitFor(() => expect(layout.main.querySelector('tr[data-pid="4242"]')).not.toBeNull());
    clickSession(layout, "4242");
    expect(layout.panel.textContent).toContain("4242");
    tab(layout, "tables-indexes");
    await vi.waitFor(() => expect(layout.main.querySelector('.ti-table[data-kind="tables"] tbody tr')).not.toBeNull());
    clickTable(layout);
    const title = layout.panel.querySelector(".inspection-title")?.textContent ?? "";
    expect(title).toMatch(/^public\./);
    // Sessões segue lendo sozinha com a aba escondida
    await screen.clients()?.refresh({ auto: true });
    await screen.clients()?.refresh();
    expect(layout.panel.querySelector(".inspection-title")?.textContent).toBe(title);
    expect(layout.isPanelOpen()).toBe(true);
  });

  it("de volta a Sessões sem clicar, a leitura nova não põe a sessão antiga no lugar da Inspeção de outra aba", async () => {
    const { layout, screen } = setupTabs();
    await vi.waitFor(() => expect(layout.main.querySelector('tr[data-pid="4242"]')).not.toBeNull());
    clickSession(layout, "4242");
    tab(layout, "tables-indexes");
    await vi.waitFor(() => expect(layout.main.querySelector('.ti-table[data-kind="tables"] tbody tr')).not.toBeNull());
    clickTable(layout);
    const title = layout.panel.querySelector(".inspection-title")?.textContent ?? "";
    tab(layout, "clients");
    await screen.clients()?.refresh({ auto: true });
    expect(layout.panel.querySelector(".inspection-title")?.textContent).toBe(title);
    // o clique na aba visível troca, como sempre
    clickSession(layout, "4242");
    expect(layout.panel.textContent).toContain("4242");
  });

  it("a Inspeção da própria aba visível segue mostrando a leitura mais nova", async () => {
    const { layout, screen } = setupTabs();
    await vi.waitFor(() => expect(layout.main.querySelector('tr[data-pid="4242"]')).not.toBeNull());
    clickSession(layout, "4242");
    const before = layout.panel.querySelector(".inspection")?.textContent ?? "";
    layout.setPanelOpen(false);
    await screen.clients()?.refresh({ auto: true });
    const after = layout.panel.querySelector(".inspection")?.textContent ?? "";
    expect(after).toContain("4242");
    expect(after).not.toBe(before);
    expect(layout.isPanelOpen()).toBe(false);
  });
});
