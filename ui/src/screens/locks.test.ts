import type { InspectionItem } from "../components/inspection";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import type { DiagnosticsResult, Finding } from "../bridge/commands";
import { setLanguage } from "../i18n";
import { diagnosticsResult, finding } from "../test/fixtures";
import { expectOnlyLanguageTexts, fakeClient, type Handler } from "../test/helpers";
import { buildLockTree, createLocksView } from "./locks";

function lockFinding(blocking: string, blockedPid: string, wait: number, change: Partial<Finding> = {}): Finding {
  return finding({
    rule_id: "postgresql.locks.blocked_sessions",
    area: "locks",
    severity: wait >= 60 ? "critical" : "warning",
    object: `${blocking} → ${blockedPid} · public.orders`,
    technical_term: "pg_blocking_pids()",
    title: "Sessão bloqueada esperando outra",
    values: {
      blocked_pid: blockedPid,
      blocked_user: "app",
      blocked_app: `waiter-${blockedPid}`,
      blocked_query: `UPDATE orders SET status = 'paid' WHERE id = ${blockedPid}`,
      wait_seconds: String(wait),
      lock_mode: "ShareLock",
      lock_kind: "transactionid",
      locked_object: "public.orders",
      blocking_pid: blocking,
      blocking_user: "app",
      blocking_app: `blocker-${blocking}`,
      blocking_query: "UPDATE orders SET status = 'shipped' WHERE id = 1",
      blocking_state: "idle in transaction",
      blocking_seconds: "95",
    },
    templates: {
      pt: { title: "Sessão bloqueada esperando outra", explanation: "A sessão {blocked_pid} espera {blocking_pid}.", suggestion: "Veja {blocking_pid}." },
      en: { title: "Session blocked waiting for another", explanation: "Session {blocked_pid} waits for {blocking_pid}.", suggestion: "Check {blocking_pid}." },
    },
    ...change,
  });
}

function locksResult(findings: Finding[], change: Partial<DiagnosticsResult> = {}): DiagnosticsResult {
  return diagnosticsResult({ area: "locks", findings, rules_run: 1, ...change });
}

const record = diagnosticsResult().connection;

function setup(handlers: Record<string, Handler>, askPassword = vi.fn()) {
  const { client, calls } = fakeClient(handlers);
  const view = createLocksView(client, {
    connectionId: () => 1,
    connection: () => record,
    askPassword,
    now: () => new Date("2026-12-15T10:30:00Z"),
  });
  document.body.append(view.root);
  return { view, calls, askPassword };
}

afterEach(() => {
  setLanguage("pt");
  document.body.replaceChildren();
  vi.useRealTimers();
});

describe("cadeia de bloqueio", () => {
  it("bloqueadora no topo, bloqueadas embaixo, em cadeia", () => {
    // 100 bloqueia 200 e 300; 200 bloqueia 400
    const tree = buildLockTree([lockFinding("100", "200", 30), lockFinding("100", "300", 70), lockFinding("200", "400", 5)]);
    expect(tree).toHaveLength(1);
    const root = tree[0];
    expect(root?.session.pid).toBe("100");
    expect(root?.finding).toBeNull();
    expect(root?.children.map((c) => c.session.pid)).toEqual(["300", "200"]); // maior espera primeiro
    expect(root?.children[1]?.children.map((c) => c.session.pid)).toEqual(["400"]);
  });

  it("duas cadeias separadas, a de maior espera primeiro; ciclo não trava", () => {
    const tree = buildLockTree([lockFinding("1", "2", 5), lockFinding("7", "8", 50)]);
    expect(tree.map((n) => n.session.pid)).toEqual(["7", "1"]);
    const cycle = buildLockTree([lockFinding("1", "2", 5), lockFinding("2", "1", 9)]);
    expect(cycle).toHaveLength(1);
    expect(cycle[0]?.children).toHaveLength(1);
  });
});

describe("tela de bloqueios", () => {
  it("mostra a cadeia com tempo, objeto, consultas e o achado de cada espera", async () => {
    const { view, calls } = setup({
      "diagnostics.run": () => ({ ok: true, result: locksResult([lockFinding("100", "200", 70)]) }),
    });
    await view.refresh();
    expect(calls).toEqual([["diagnostics.run", { id: 1, area: "locks" }]]);
    const root = view.root.querySelector('.lock-node-root[data-pid="100"]');
    expect(root?.querySelector(".lock-blocker")?.textContent).toContain("Bloqueadora");
    expect(root?.querySelector(".lock-blocker")?.textContent).toContain("estado idle in transaction, transação aberta há 95 s");
    const blocked = root?.querySelector('.lock-node-blocked[data-pid="200"]');
    expect(blocked?.querySelector(".lock-wait")?.textContent).toBe("espera há 70 s por public.orders (ShareLock)");
    expect(blocked?.querySelector(".lock-query")?.textContent).toContain("status = 'paid'");
    expect(blocked?.querySelector(".finding .finding-term")?.textContent).toContain("pg_blocking_pids()");
    expect(blocked?.querySelector(".severity-critical")).not.toBeNull();
    expect(view.root.querySelector(".lock-summary")?.textContent).toBe("Sessões esperando: 1 · cadeias de bloqueio: 1");
    expect(view.root.querySelector(".ti-read-at")?.textContent).toMatch(/^Última leitura: 15\/12\/2026/);
  });

  it("sem bloqueios diz isso claramente", async () => {
    const { view } = setup({ "diagnostics.run": () => ({ ok: true, result: locksResult([]) }) });
    await view.refresh();
    expect(view.root.querySelector(".lock-none")?.textContent).toBe(
      "Nenhum bloqueio agora: nenhuma sessão está esperando outra.",
    );
  });

  it("regra que não rodou (sem permissão) aparece explicada", async () => {
    const { view } = setup({
      "diagnostics.run": () => ({
        ok: true,
        result: locksResult([], {
          errors: [{ rule_id: "mysql.locks.row_lock_waits", title: "x", code: "permission_denied", message: "x", detail: "SELECT command denied" }],
        }),
      }),
    });
    await view.refresh();
    expect(view.root.querySelector(".diag-errors")?.textContent).toContain("não tem permissão");
    expect(view.root.querySelector(".lock-none")).toBeNull();
  });

  it("uma regra estourou o tempo, mas as outras rodaram: diz o que elas viram", async () => {
    const { view } = setup({
      "diagnostics.run": () => ({
        ok: true,
        result: locksResult([], {
          rules_run: 3,
          errors: [
            {
              rule_id: "mysql.locks.transactions_holding_locks",
              title: "Transação segurando locks",
              code: "timeout",
              message: "A consulta passou do tempo limite.",
              detail: "3024 Query execution was interrupted, maximum statement execution time exceeded",
            },
          ],
        }),
      }),
    });
    await view.refresh();
    expect(view.root.querySelector(".diag-errors")?.textContent).toContain("Transação segurando locks");
    expect(view.root.querySelector(".lock-partial")?.textContent).toBe(
      "As regras que rodaram não acharam bloqueio. O que está listado acima não foi verificado.",
    );
    // não promete "nenhum bloqueio": a regra que falhou pode esconder algum
    expect(view.root.querySelector(".lock-none")).toBeNull();
  });

  it("se nenhuma regra rodou, não diz que as outras não acharam nada", async () => {
    const { view } = setup({
      "diagnostics.run": () => ({
        ok: true,
        result: locksResult([], {
          rules_run: 1,
          errors: [{ rule_id: "mysql.locks.row_lock_waits", title: "x", code: "timeout", message: "x", detail: "3024" }],
        }),
      }),
    });
    await view.refresh();
    expect(view.root.querySelector(".lock-partial")).toBeNull();
  });

  describe("atualização automática", () => {
    beforeEach(() => {
      vi.useFakeTimers();
    });

    it("desligada por padrão; ligada, lê no intervalo escolhido; desligar para", async () => {
      const { view, calls } = setup({ "diagnostics.run": () => ({ ok: true, result: locksResult([]) }) });
      await view.refresh();
      const toggle = view.root.querySelector<HTMLInputElement>('input[name="auto-refresh"]');
      const interval = view.root.querySelector<HTMLSelectElement>('select[name="auto-interval"]');
      if (!toggle || !interval) throw new Error("sem controles");
      expect(toggle.checked).toBe(false);
      await vi.advanceTimersByTimeAsync(30_000);
      expect(calls).toHaveLength(1);
      interval.value = "10";
      toggle.checked = true;
      toggle.dispatchEvent(new Event("change"));
      await vi.advanceTimersByTimeAsync(10_000);
      expect(calls).toHaveLength(2);
      await vi.advanceTimersByTimeAsync(10_000);
      expect(calls).toHaveLength(3);
      toggle.checked = false;
      toggle.dispatchEvent(new Event("change"));
      await vi.advanceTimersByTimeAsync(60_000);
      expect(calls).toHaveLength(3);
    });

    it("Com a tela fora da janela segue lendo até parar", async () => {
      const { view, calls } = setup({ "diagnostics.run": () => ({ ok: true, result: locksResult([]) }) });
      view.setAuto(5);
      await vi.advanceTimersByTimeAsync(5_000);
      expect(calls).toHaveLength(1);
      view.root.remove();
      await vi.advanceTimersByTimeAsync(10_000);
      expect(calls).toHaveLength(3);
      view.stop();
      await vi.advanceTimersByTimeAsync(20_000);
      expect(calls).toHaveLength(3);
      expect(view.root.querySelector<HTMLInputElement>('input[name="auto-refresh"]')?.checked).toBe(false);
    });

    it("erro desliga a atualização automática", async () => {
      const { view, calls } = setup({
        "diagnostics.run": () => ({ ok: false, error: { code: "host_unreachable", message: "x" } }),
      });
      view.setAuto(5);
      await vi.advanceTimersByTimeAsync(5_000);
      expect(view.root.querySelector(".conn-status-error")).not.toBeNull();
      await vi.advanceTimersByTimeAsync(20_000);
      expect(calls).toHaveLength(1);
    });
  });

  it("senha pedida uma vez fica em memória para as próximas leituras", async () => {
    const askPassword = vi.fn().mockResolvedValue("digitada");
    const { view, calls } = setup(
      {
        "diagnostics.run": (p) =>
          (p as { password?: string }).password
            ? { ok: true, result: locksResult([]) }
            : { ok: false, error: { code: "password_required", message: "x" } },
      },
      askPassword,
    );
    await view.refresh();
    await view.refresh();
    expect(askPassword).toHaveBeenCalledOnce();
    expect(calls.at(-1)).toEqual(["diagnostics.run", { id: 1, area: "locks", password: "digitada" }]);
  });

  it("troca de idioma sem ler de novo e só mostra textos do idioma", async () => {
    const { view, calls } = setup({
      "diagnostics.run": () => ({ ok: true, result: locksResult([lockFinding("100", "200", 12)]) }),
    });
    await view.refresh();
    setLanguage("en");
    expect(view.root.querySelector(".lock-wait")?.textContent).toBe("waiting 12 s for public.orders (ShareLock)");
    expect(view.root.querySelector(".lock-blocker")?.textContent).toContain("Blocking");
    expect(view.root.querySelector(".ti-read-at")?.textContent).toMatch(/^Last read:/);
    expect(calls).toHaveLength(1);
    expectOnlyLanguageTexts(view.root);
  });
});

describe("ações na sessão bloqueadora", () => {
  it("só quem bloqueia outras tem Cancelar consulta e Encerrar sessão", async () => {
    // 10 bloqueia 20, que bloqueia 30
    const { view } = setup({ "diagnostics.run": () => ({ ok: true, result: locksResult([lockFinding("10", "20", 30), lockFinding("20", "30", 5)]) }) });
    await view.refresh();
    const actionsOf = (pid: string) =>
      [...view.root.querySelectorAll<HTMLElement>(`li[data-pid="${pid}"] > .lock-actions button`)].map((b) => b.dataset.action);
    expect(actionsOf("10")).toEqual(["cancel-query", "terminate-session"]);
    expect(actionsOf("20")).toEqual(["cancel-query", "terminate-session"]);
    expect(actionsOf("30")).toEqual([]);
  });
});

function holderFinding(pid: string, rows: string, state: string, waiters = "0", severity: Finding["severity"] = "critical"): Finding {
  return finding({
    rule_id: "mysql.locks.transactions_holding_locks",
    area: "locks",
    severity,
    object: `${pid} · rpa · carga`,
    technical_term: "information_schema.INNODB_TRX",
    title: "Transação segurando locks",
    values: {
      holder_pid: pid,
      holder_user: "rpa",
      holder_app: "carga",
      holder_query: "UPDATE pedidos SET status = 'ok'\nWHERE lote = 7",
      holder_state: state,
      rows_locked: rows,
      tables_locked: "2",
      rows_modified: "10",
      xact_seconds: "7300",
      waiters,
    },
  });
}

describe("transações segurando locks", () => {
  it("mostra a transação mesmo sem ninguém esperando, com linhas, tabelas e idade", async () => {
    const { view } = setup({
      "diagnostics.run": () => ({ ok: true, result: locksResult([holderFinding("77", "296000", "RUNNING")]) }),
    });
    await view.refresh();
    const section = view.root.querySelector(".lock-holders");
    expect(section?.querySelector("h3")?.textContent).toBe("Transações segurando locks");
    const row = section?.querySelector('tr[data-pid="77"]');
    expect(row?.textContent).toContain("296000");
    expect(row?.textContent).toContain("7300 s");
    expect(row?.querySelector(".severity-critical")).not.toBeNull();
    expect(view.root.querySelector(".lock-none")).toBeNull();
    expect(row?.querySelector('[data-action="terminate-session"]')).not.toBeNull();
    expect(row?.querySelector('[data-action="see-waiters"]')).toBeNull();
  });

  it("O selo de severidade e o número da sessão ficam juntos numa célula alinhada", async () => {
    const { view } = setup({
      "diagnostics.run": () => ({ ok: true, result: locksResult([holderFinding("77", "296000", "RUNNING")]) }),
    });
    await view.refresh();
    const cell = view.root.querySelector('tr[data-pid="77"] td');
    const group = cell?.querySelector(":scope > .cell-badge");
    expect(group?.querySelector(":scope > .severity-critical")).not.toBeNull();
    expect(group?.querySelector(":scope > .tech")?.textContent).toBe("77");
  });

  it("em ROLLING BACK não oferece encerrar a sessão", async () => {
    const { view } = setup({
      "diagnostics.run": () => ({ ok: true, result: locksResult([holderFinding("78", "1000", "ROLLING BACK")]) }),
    });
    await view.refresh();
    const row = view.root.querySelector('tr[data-pid="78"]');
    expect(row?.querySelector('[data-action="terminate-session"]')).toBeNull();
    expect(row?.textContent).toContain("ROLLING BACK");
    expect(row?.textContent).toContain("já está em andamento");
  });

  it("quando há espera, liga a linha à cadeia de quem bloqueia quem", async () => {
    const { view } = setup({
      "diagnostics.run": () => ({
        ok: true,
        result: locksResult([holderFinding("100", "5000", "RUNNING", "1", "warning"), lockFinding("100", "200", 30)]),
      }),
    });
    await view.refresh();
    const scroll = vi.fn();
    Element.prototype.scrollIntoView = scroll;
    view.root.querySelector<HTMLElement>('tr[data-pid="100"] [data-action="see-waiters"]')?.click();
    expect(scroll).toHaveBeenCalled();
    expect(view.root.querySelector('.lock-node-root[data-pid="100"]')).not.toBeNull();
  });
});

describe("clicar na linha abre a Inspeção", () => {
  it("a transação segurando locks abre com detalhes, achado e a ação de encerrar; ROLLING BACK sem ação", async () => {
    const inspect = vi.fn<(build: (() => InspectionItem) | null) => void>();
    const { client } = fakeClient({
      "diagnostics.run": () => ({
        ok: true,
        result: locksResult([holderFinding("77", "296000", "RUNNING"), holderFinding("78", "10", "ROLLING BACK")]),
      }),
    });
    const view = createLocksView(client, { connectionId: () => 1, connection: () => record, askPassword: vi.fn(), inspect });
    document.body.append(view.root);
    await view.refresh();
    view.root.querySelector<HTMLElement>('tr[data-pid="77"] td')?.click();
    const item = inspect.mock.calls.at(-1)?.[0]?.();
    expect(item?.kind).toBe("holder");
    expect(item?.query?.sql).toContain("UPDATE pedidos");
    expect(item?.findings).toHaveLength(1);
    expect(item?.actions).toBeInstanceOf(HTMLElement);
    view.root.querySelector<HTMLElement>('tr[data-pid="78"] td')?.click();
    expect(inspect.mock.calls.at(-1)?.[0]?.().actions).toBeNull();
    document.body.replaceChildren();
  });
});

describe("Grade única", () => {
  it("As transações que seguram locks usam a grade única", async () => {
    const { view } = setup({
      "diagnostics.run": () => ({ ok: true, result: locksResult([holderFinding("77", "296000", "RUNNING")]) }),
    });
    await view.refresh();
    expect(view.root.querySelector('[data-grid="lock-holders"] .dg-toolbar')).not.toBeNull();
    // ordenar, mover, redimensionar, escolher colunas e paginar: tudo do componente único
    expect(view.root.querySelector('[data-grid="lock-holders"] [data-action="choose-columns"]')).not.toBeNull();
    expect(view.root.querySelector('[data-grid="lock-holders"] [data-action="page-size"]')).not.toBeNull();
  });
});

describe("Copiar SQL", () => {
  it("A consulta de quem bloqueia tem Copiar e copia a consulta inteira", async () => {
    const writeText = vi.fn<(text: string) => Promise<void>>(async () => undefined);
    Object.defineProperty(navigator, "clipboard", { value: { writeText }, configurable: true });
    const { view } = setup({ "diagnostics.run": () => ({ ok: true, result: locksResult([lockFinding("100", "200", 30)]) }) });
    await view.refresh();
    const block = view.root.querySelector(".lock-query")?.closest(".sql-block");
    expect(block).not.toBeNull();
    block?.querySelector<HTMLButtonElement>('[data-action="copy-sql"]')?.click();
    await vi.waitFor(() => expect(writeText).toHaveBeenCalled());
    // o primeiro bloco é o da bloqueadora; o texto copiado é o da própria consulta, inteiro
    expect(block?.querySelector("pre")?.getAttribute("data-sql")).toBe(writeText.mock.calls[0]?.[0]);
  });
});

describe("Carregamento padrão", () => {
  it("Lê com o indicador da área (etapa, botão sem 'Lendo...') e termina limpo", async () => {
    let release!: () => void;
    const gate = new Promise<void>((resolve) => {
      release = resolve;
    });
    const { view } = setup({ "diagnostics.run": async () => {
      await gate;
      return { ok: true, result: locksResult([lockFinding("100", "200", 30)]) };
    } });
    const pending = view.refresh();
    const area = view.root.querySelector(".loading-area");
    expect(area?.getAttribute("data-state")).toBe("loading");
    expect(area?.querySelector(".loading-step")?.textContent).toBe("Lendo as transações e os bloqueios");
    expect(view.root.querySelector('[data-action="refresh-locks"]')?.textContent).toBe("Atualizar");
    release();
    await pending;
    expect(area?.getAttribute("data-state")).toBe("idle");
  });
});


describe("Linha da sessão sem traço solto", () => {
  it("Usuário ou programa vazios não deixam '· —' na cadeia", async () => {
    const { view } = setup({
      "diagnostics.run": () => ({
        ok: true,
        result: locksResult([
          lockFinding("100", "200", 70, {
            values: { ...lockFinding("100", "200", 70).values, blocking_app: "", blocked_user: "—" },
          }),
        ]),
      }),
    });
    await view.refresh();
    const blocker = view.root.querySelector('.lock-node-root[data-pid="100"] .lock-blocker')?.textContent ?? "";
    expect(blocker).toContain("sessão 100 · app · estado");
    expect(blocker).not.toContain("—");
    const blocked = view.root.querySelector('.lock-node-blocked[data-pid="200"] .lock-blocked')?.textContent ?? "";
    expect(blocked).toContain("sessão 200 · waiter-200");
    expect(blocked).not.toContain("—");
  });
});
