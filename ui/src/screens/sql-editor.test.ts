import { afterEach, describe, expect, it, vi } from "vitest";
import type { BackgroundJob, ConnectionRecord, EditorRunResult, StatementResult } from "../bridge/commands";
import { createLayout } from "../components/layout";
import { setLanguage } from "../i18n";
import { expectOnlyLanguageTexts, fakeClient, type Handler } from "../test/helpers";
import { createSqlEditorScreen, renderRun } from "./sql-editor";

const tick = () => new Promise((resolve) => setTimeout(resolve, 0));

function must<T>(value: T | null | undefined): T {
  if (value === null || value === undefined) throw new Error("elemento esperado não encontrado");
  return value;
}

function record(id: number, over: Partial<ConnectionRecord> = {}): ConnectionRecord {
  return {
    id,
    name: `Conn ${id}`,
    engine: "postgresql",
    host: "localhost",
    port: 55432,
    username: "dbcheckup",
    database: "shop",
    safe_mode: true,
    server_version: null,
    version_checked_at: null,
    password_saved: true,
    created_at: "2026-12-14T00:00:00Z",
    updated_at: "2026-12-14T00:00:00Z",
    ...over,
  };
}

function statement(over: Partial<StatementResult> = {}): StatementResult {
  return { sql: "SELECT 1", columns: ["a"], rows: [[1]], row_count: 1, truncated: false, duration_ms: 3, error: null, ...over };
}

function run(results: StatementResult[]): EditorRunResult {
  return { results, duration_ms: 7, stopped: false, cancelled: false, read_only: true, max_rows: 500 };
}

function setup(opts: { open?: boolean; handlers?: Partial<Record<string, Handler>>; records?: ConnectionRecord[] } = {}) {
  let maxRows = 500;
  const texts = new Map<number, string>([[1, "SELECT 1;\nSELECT 2;"], [2, "SHOW TABLES"]]);
  let open = opts.open ?? true;
  const { client, calls } = fakeClient({
    "editor.get_text": (p) => ({ ok: true, result: { id: (p as { id: number }).id, text: texts.get((p as { id: number }).id) ?? "" } }),
    "editor.save_text": (p) => {
      const { id, text } = p as { id: number; text: string };
      texts.set(id, text);
      return { ok: true, result: { id, saved: true } };
    },
    "editor.settings": () => ({ ok: true, result: { max_rows: maxRows, choices: [100, 500, 1000] } }),
    "editor.set_settings": (p) => {
      maxRows = (p as { max_rows: number }).max_rows;
      return { ok: true, result: { max_rows: maxRows, choices: [100, 500, 1000] } };
    },
    "editor.run": (p) => {
      const { statements } = p as { statements: string[] };
      return { ok: true, result: run(statements.map((sql) => statement({ sql }))) };
    },
    ...opts.handlers,
  });
  const records = opts.records ?? [record(1), record(2, { engine: "mysql", name: "My" })];
  const layout = createLayout();
  document.body.replaceChildren(layout.root);
  const connect = vi.fn(() => {
    open = true;
    return Promise.resolve(true);
  });
  const screen = createSqlEditorScreen(layout, client, {
    connections: () => records,
    isOpen: () => open,
    connect,
    saveDelayMs: 5,
  });
  return { screen, layout, calls, texts, connect };
}

afterEach(() => {
  setLanguage("pt");
  document.body.replaceChildren();
});

describe("tela do editor SQL", () => {
  it("carrega o texto guardado da conexão e troca ao escolher outra", async () => {
    const { screen, layout } = setup();
    screen.show(1);
    await tick();
    expect(must(screen.code()).getText()).toBe("SELECT 1;\nSELECT 2;");
    layout.setActiveNav("sql-editor");
    layout.active.set(2);
    await tick();
    await tick();
    expect(must(screen.code()).getText()).toBe("SHOW TABLES");
    expect(must(screen.code()).root.dataset.dialect).toBe("mysql");
  });

  it("roda só o comando sob o cursor", async () => {
    const { screen, calls, layout } = setup();
    screen.show(1);
    await tick();
    const code = must(screen.code());
    code.view.dispatch({ selection: { anchor: 2 } });
    const result = await screen.run();
    expect(result?.results).toHaveLength(1);
    const sent = calls.find(([c]) => c === "editor.run");
    expect(sent?.[1]).toEqual({ id: 1, statements: ["SELECT 1"], max_rows: 500 });
    expect(layout.main.querySelectorAll(".sql-result-line")).toHaveLength(1);
    expect(layout.main.querySelector(".sql-grid")).not.toBeNull();
  });

  it("roda a seleção inteira separada em comandos", async () => {
    const { screen, calls } = setup();
    screen.show(1);
    await tick();
    const code = must(screen.code());
    code.view.dispatch({ selection: { anchor: 0, head: code.getText().length } });
    await screen.run();
    const sent = calls.find(([c]) => c === "editor.run");
    expect(sent?.[1]).toEqual({ id: 1, statements: ["SELECT 1", "SELECT 2"], max_rows: 500 });
  });

  it("botão Rodar faz o mesmo que o atalho", async () => {
    const { screen, calls, layout } = setup();
    screen.show(1);
    await tick();
    must(layout.main.querySelector<HTMLButtonElement>("[data-action=run-sql]")).click();
    await tick();
    expect(calls.some(([c]) => c === "editor.run")).toBe(true);
  });

  it("sem conexão ligada mostra o aviso com Conectar", async () => {
    const { screen, layout, connect } = setup({ open: false });
    screen.show(1);
    await tick();
    const notice = must(layout.main.querySelector<HTMLElement>(".sql-notice"));
    expect(notice.hidden).toBe(false);
    must(notice.querySelector<HTMLButtonElement>("[data-action=editor-connect]")).click();
    await tick();
    expect(connect).toHaveBeenCalledWith(1);
    expect(notice.hidden).toBe(true);
  });

  it("erro not_connected da ponte volta a mostrar o aviso", async () => {
    const { screen, layout } = setup({
      handlers: { "editor.run": () => ({ ok: false, error: { code: "not_connected", message: "x" } }) },
    });
    screen.show(1);
    await tick();
    expect(await screen.run()).toBeNull();
    expect(must(layout.main.querySelector<HTMLElement>(".conn-status")).hidden).toBe(false);
  });

  it("grava o texto depois de editar", async () => {
    const { screen, texts } = setup();
    screen.show(1);
    await tick();
    const code = must(screen.code());
    code.view.dispatch({ changes: { from: 0, insert: "-- oi\n" } });
    await new Promise((resolve) => setTimeout(resolve, 20));
    expect(texts.get(1)).toBe("-- oi\nSELECT 1;\nSELECT 2;");
  });

  it("sem conexões cadastradas explica", () => {
    const { screen, layout } = setup({ records: [] });
    screen.show();
    expect(layout.main.querySelector(".sql-code")).toBeNull();
    expect(layout.main.textContent).toContain("conex");
  });
});

describe("modo seguro e limite no editor", () => {
  it("diz que só lê com o modo seguro ligado e que pede confirmação com ele desligado", async () => {
    const { screen, layout } = setup({ records: [record(1), record(2, { safe_mode: false })] });
    screen.show(1);
    await tick();
    const mode = must(layout.main.querySelector<HTMLElement>(".sql-mode"));
    expect(mode.dataset.mode).toBe("read-only");
    screen.show(2);
    await tick();
    expect(must(layout.main.querySelector<HTMLElement>(".sql-mode")).dataset.mode).toBe("writable");
    expectOnlyLanguageTexts(layout.main);
  });

  it("limite de linhas vem das preferências e é gravado ao trocar", async () => {
    const { screen, layout, calls } = setup();
    screen.show(1);
    await tick();
    const limit = must(layout.main.querySelector<HTMLSelectElement>("select[name=max_rows]"));
    expect(limit.value).toBe("500");
    limit.value = "100";
    limit.dispatchEvent(new Event("change"));
    await screen.run();
    expect(calls.find(([c]) => c === "editor.set_settings")?.[1]).toEqual({ max_rows: 100 });
    expect(calls.find(([c]) => c === "editor.run")?.[1]).toMatchObject({ max_rows: 100 });
  });

  it("escrita sem modo seguro pede confirmação; confirmar roda com confirmed", async () => {
    let asked = 0;
    const { screen, calls } = setup({
      records: [record(1, { safe_mode: false })],
      handlers: {
        "editor.run": (p) => {
          const params = p as { statements: string[]; confirmed?: boolean };
          if (!params.confirmed) {
            asked += 1;
            return { ok: false, error: { code: "confirmation_required", message: "x", details: { statements: ["UPDATE t SET a=1"], indexes: [0] } } };
          }
          return { ok: true, result: run(params.statements.map((sql) => statement({ sql, columns: [], rows: [], row_count: 2 }))) };
        },
      },
    });
    screen.show(1);
    await tick();
    must(screen.code()).setText("UPDATE t SET a=1");
    const pending = screen.run();
    await tick();
    const dialog = must(document.querySelector<HTMLElement>(".dialog"));
    expect(dialog.textContent).toContain("UPDATE t SET a=1");
    must(dialog.querySelector<HTMLButtonElement>(".btn-danger")).click();
    const result = await pending;
    expect(asked).toBe(1);
    expect(result?.results[0]?.row_count).toBe(2);
    expect(calls.filter(([c]) => c === "editor.run").at(-1)?.[1]).toMatchObject({ confirmed: true });
  });

  it("cancelar a confirmação não roda nada", async () => {
    const { screen, calls } = setup({
      records: [record(1, { safe_mode: false })],
      handlers: {
        "editor.run": () => ({ ok: false, error: { code: "confirmation_required", message: "x", details: { statements: ["DELETE FROM t"], indexes: [0] } } }),
      },
    });
    screen.show(1);
    await tick();
    must(screen.code()).setText("DELETE FROM t");
    const pending = screen.run();
    await tick();
    const dialog = must(document.querySelector<HTMLElement>(".dialog"));
    // O bloco de SQL do diálogo tem o botão Copiar: o cancelar se acha pela ação, não por ser o primeiro botão
    const cancel = must(dialog.querySelector<HTMLButtonElement>('[data-action="cancel"]'));
    cancel.click();
    expect(await pending).toBeNull();
    expect(calls.filter(([c]) => c === "editor.run")).toHaveLength(1);
  });
});

describe("resultado do editor", () => {
  it("mostra tempo, linhas, afetadas e erro do banco", () => {
    const node = renderRun(
      run([
        statement({ sql: "SELECT a FROM t", rows: [[1], [null]] }),
        statement({ sql: "UPDATE t SET a=1", columns: [], rows: [], row_count: 4 }),
        statement({ sql: "SELEC", columns: [], rows: [], row_count: 0, error: { code: "query_failed", message: "falhou", detail: "syntax error" } }),
      ]),
    );
    const lines = node.querySelectorAll<HTMLElement>(".sql-result-line");
    expect(lines).toHaveLength(3);
    expect(lines[2]?.dataset.status).toBe("error");
    expect(node.textContent).toContain("syntax error");
    expect(node.querySelector(".sql-null")?.textContent).toBe("NULL");
    expectOnlyLanguageTexts(node);
  });

  it("uma aba por resultado, aberta na última, e aviso de linhas cortadas", () => {
    const node = renderRun(
      run([statement({ sql: "SELECT a", rows: [[1]] }), statement({ sql: "SELECT b", columns: ["b"], rows: [[2], [3]], truncated: true })]),
    );
    const tabs = node.querySelectorAll<HTMLButtonElement>(".sql-result-tabs button");
    expect(tabs).toHaveLength(2);
    expect(tabs[1]?.getAttribute("aria-selected")).toBe("true");
    expect(node.querySelectorAll(".sql-grid tbody tr")).toHaveLength(2);
    expect(node.querySelector(".sql-truncated")).not.toBeNull();
    tabs[0]?.click();
    expect(node.querySelectorAll(".sql-grid tbody tr")).toHaveLength(1);
    expect(node.querySelector(".sql-truncated")).toBeNull();
    expectOnlyLanguageTexts(node);
  });

  it("explica escrita barrada pelo modo seguro", () => {
    const node = renderRun(
      run([statement({ sql: "DELETE FROM t", columns: [], rows: [], row_count: 0, error: { code: "safe_mode_write", message: "x", detail: "" } })]),
    );
    expect(node.querySelector(".sql-result-message")?.textContent).toContain("modo seguro");
  });

  it("explica erro de sessão somente leitura", () => {
    const node = renderRun(
      run([statement({ sql: "DELETE FROM t", columns: [], rows: [], row_count: 0, error: { code: "read_only", message: "x", detail: "" } })]),
    );
    expect(node.querySelector(".sql-result-message")?.textContent).not.toBe("x");
  });
});

describe("edição rápida na grade", () => {
  const info = {
    editable: true,
    reason: "",
    schema: "public",
    table: "t",
    key: ["id"],
    columns: [
      { name: "id", type: "integer", readonly: false, nullable: false },
      { name: "name", type: "text", readonly: false, nullable: true },
    ],
  };
  const DB_UPDATE = `UPDATE "public"."t" SET "name" = 'x' WHERE "id" = 1`;
  const press = (action: string) => document.querySelector<HTMLButtonElement>(`.dialog [data-action="${action}"]`)?.click();

  function withTable(handlers: Partial<Record<string, Handler>> = {}) {
    return setup({
      records: [record(1, { safe_mode: false })],
      handlers: {
        "editor.edit_info": () => ({ ok: true, result: info }),
        "editor.edit_preview": () => ({ ok: true, result: { statements: [DB_UPDATE], schema: "public", table: "t" } }),
        "editor.edit_apply": () => ({
          ok: true,
          result: { ok: true, statements: [DB_UPDATE], results: [statement({ sql: DB_UPDATE, columns: [], rows: [], row_count: 1 })], duration_ms: 2, rolled_back: false, error: null, entry: null },
        }),
        "editor.run": (p) => {
          const { statements } = p as { statements: string[] };
          return { ok: true, result: run(statements.map((sql) => statement({ sql, columns: ["id", "name"], rows: [[1, "a"]] }))) };
        },
        ...handlers,
      },
    });
  }

  async function open(screen: ReturnType<typeof setup>["screen"]) {
    screen.show(1);
    await tick();
    must(screen.code()).setText("SELECT * FROM t");
    await screen.run();
    await tick();
  }

  it("editar, Ctrl+S mostra a prévia e só grava depois do sim; depois relê o resultado", async () => {
    const { screen, layout, calls } = withTable();
    await open(screen);
    expect(layout.main.querySelector(".sql-edit-note")?.textContent).toContain("Editável: public.t (chave id)");
    const grid = must(layout.main.querySelector<HTMLElement>(".sql-grid-block"));
    must(grid.querySelector<HTMLElement>("td[data-row='0'][data-col='1']")).dispatchEvent(new MouseEvent("dblclick", { bubbles: true }));
    const input = must(grid.querySelector<HTMLInputElement>("input"));
    input.value = "x";
    input.dispatchEvent(new KeyboardEvent("keydown", { key: "Enter", bubbles: true }));
    must(grid.querySelector<HTMLElement>(".sql-grid-wrap")).dispatchEvent(new KeyboardEvent("keydown", { key: "s", ctrlKey: true, bubbles: true }));
    await tick();
    expect(document.querySelector(".dialog .intervention-sql")?.getAttribute("data-sql") ?? document.querySelector(".dialog .intervention-sql")?.textContent).toBeTruthy();
    expect(document.querySelector(".dialog")?.textContent).toContain(DB_UPDATE);
    expect(calls.some(([c]) => c === "editor.edit_apply")).toBe(false);
    press("confirm");
    await tick();
    await tick();
    const apply = calls.find(([c]) => c === "editor.edit_apply");
    expect(apply?.[1]).toMatchObject({ id: 1, schema: "public", table: "t", key: ["id"], confirmed: true });
    expect((apply?.[1] as { changes: unknown }).changes).toEqual({ updates: [{ key: { id: 1 }, set: { name: "x" } }], inserts: [], deletes: [] });
    // relê o resultado do mesmo comando depois de gravar
    expect(calls.filter(([c]) => c === "editor.run")).toHaveLength(2);
  });

  it("cancelar a prévia não grava nada", async () => {
    const { screen, layout, calls } = withTable();
    await open(screen);
    const grid = must(layout.main.querySelector<HTMLElement>(".sql-grid-block"));
    must(grid.querySelector<HTMLButtonElement>("[data-action=add-row]")).click();
    must(grid.querySelector<HTMLButtonElement>("[data-action=save-edits]")).click();
    await tick();
    press("cancel");
    await tick();
    expect(calls.some(([c]) => c === "editor.edit_apply")).toBe(false);
  });

  it("falha do banco mostra a mensagem e mantém as mudanças na grade", async () => {
    const { screen, layout } = withTable({
      "editor.edit_apply": () => ({
        ok: true,
        result: { ok: false, statements: [DB_UPDATE], results: [], duration_ms: 2, rolled_back: true, error: { code: "query_failed", message: "x", detail: "violação de chave", index: 0 }, entry: null },
      }),
    });
    await open(screen);
    const grid = must(layout.main.querySelector<HTMLElement>(".sql-grid-block"));
    must(grid.querySelector<HTMLButtonElement>("[data-action=add-row]")).click();
    must(grid.querySelector<HTMLButtonElement>("[data-action=save-edits]")).click();
    await tick();
    press("confirm");
    await tick();
    await tick();
    expect(document.querySelector(".dialog h2")?.textContent).toContain("Nada foi gravado em Conn 1");
    expect(document.querySelector(".dialog .intervention-error")?.textContent).toBe("violação de chave");
    expect(grid.querySelector("tbody")?.children).toHaveLength(2);
  });

  it("explica por que não dá para editar", async () => {
    const { screen, layout } = withTable({
      "editor.edit_info": () => ({ ok: true, result: { ...info, editable: false, reason: "no_single_table" } }),
    });
    await open(screen);
    expect(layout.main.querySelector(".sql-edit-note")?.textContent).toContain("SELECT de uma única tabela");
    expect(layout.main.querySelector("[data-action=save-edits]")).toBeNull();
  });
});

describe("conexão ativa global no editor", () => {
  it("abre na ativa, segue a troca feita na barra lateral e devolve a troca feita no menu", async () => {
    window.localStorage.clear();
    const { screen, layout } = setup();
    layout.active.describe([record(1), record(2, { engine: "mysql", name: "My" })]);
    layout.active.set(2);
    layout.setActiveNav("sql-editor");
    screen.show();
    const shown = (): string | undefined => layout.main.querySelector<HTMLElement>("[data-connection]")?.dataset.connection;
    expect(shown()).toBe("2");
    layout.active.set(1);
    expect(shown()).toBe("1");
    layout.active.set(2);
    await vi.waitFor(() => expect(shown()).toBe("2"));
  });
});

describe("consulta longa no editor", () => {
  const wait = (ms: number) => new Promise((resolve) => setTimeout(resolve, ms));

  /** editor.run que só responde quando o teste mandar. */
  function slowRun() {
    let finish: (value: unknown) => void = () => undefined;
    const handler: Handler = (p) => {
      const { statements } = p as { statements: string[] };
      return new Promise((resolve) => {
        finish = (value) => resolve(value ?? { ok: true, result: run(statements.map((sql) => statement({ sql }))) });
      }) as never;
    };
    return { handler, finish: (value?: unknown) => finish(value) };
  }

  it("mostra há quanto tempo roda e o Parar manda parar a execução", async () => {
    const slow = slowRun();
    const { screen, calls, layout } = setup({
      handlers: { "editor.run": slow.handler, "editor.cancel": () => ({ ok: true, result: { sent: 1 } }) },
    });
    screen.show(1);
    await tick();
    const pending = screen.run();
    await wait(500);
    const bar = must(layout.main.querySelector<HTMLElement>(".sql-running"));
    expect(bar.textContent).toContain("Rodando há");
    must(bar.querySelector<HTMLButtonElement>('[data-action="stop-sql"]')).click();
    await tick();
    const cancel = calls.find(([c]) => c === "editor.cancel");
    expect(cancel?.[1]).toMatchObject({ id: 1 });
    expect(must(bar.querySelector<HTMLButtonElement>('[data-action="stop-sql"]')).disabled).toBe(true);
    slow.finish({
      ok: true,
      result: { ...run([statement({ error: { code: "cancelled", message: "x", detail: "" }, columns: [], rows: [] })]), stopped: true, cancelled: true },
    });
    await pending;
    expect(layout.main.querySelector(".sql-running")).toBeNull();
    expect(layout.main.textContent).toContain("Parado por você");
    expect(layout.main.querySelector(".sql-result-message")?.textContent).toContain("botão Parar");
  });

  it("comando rápido não mostra a barra de rodando", async () => {
    const { screen, layout } = setup();
    screen.show(1);
    await tick();
    await screen.run();
    await wait(450);
    expect(layout.main.querySelector(".sql-running")).toBeNull();
  });

  it("sair do editor leva a execução para a bandeja e o resultado abre pelo Ver resultado", async () => {
    const slow = slowRun();
    const { screen, layout } = setup({ handlers: { "editor.run": slow.handler } });
    screen.show(1);
    await tick();
    const pending = screen.run();
    await wait(450);
    // o usuário vai para outra tela
    layout.main.replaceChildren(document.createElement("section"));
    await wait(1100);
    const item = must(document.querySelector<HTMLElement>(".task-dock-item"));
    expect(item.textContent).toContain("Editor SQL · Conn 1");
    slow.finish();
    await pending;
    expect(item.dataset.status).toBe("done");
    must(item.querySelector<HTMLButtonElement>('[data-action="task-dock-open"]')).click();
    expect(layout.getActiveNav()).toBe("sql-editor");
    expect(layout.main.querySelector(".sql-grid")).not.toBeNull();
  });

  it("explica o tempo limite e onde mudar", () => {
    const timeout = renderRun(run([statement({ columns: [], rows: [], error: { code: "timeout", message: "x", detail: "" } })]));
    expect(timeout.querySelector(".sql-result-message")?.textContent).toContain("Tempo limite do Editor SQL");
  });

  it("queda com religação avisa para rodar de novo, sem pedir para conectar", async () => {
    const { screen, layout } = setup({
      handlers: { "editor.run": () => ({ ok: false, error: { code: "reconnected", message: "x", details: { id: 1, detail: "gone" } } }) },
    });
    screen.show(1);
    await tick();
    await screen.run();
    expect(layout.main.querySelector(".conn-status")?.textContent).toContain("já conectou de novo");
    expect(must(layout.main.querySelector<HTMLElement>(".sql-notice")).hidden).toBe(true);
  });
});

describe("comando em segundo plano", () => {
  const ALTER = "ALTER TABLE products ADD COLUMN extra int";
  const background = { job_id: "j1", sql: ALTER, index: 0, started_at: "2026-12-22T10:00:00+00:00", skipped: 2, limit_s: 60 };

  function job(over: Partial<BackgroundJob> = {}): BackgroundJob {
    return {
      ...background,
      connection_id: 1,
      connection_name: "Conn 1",
      state: "running",
      elapsed_ms: 61_000,
      duration_ms: null,
      result: null,
      stop_requested: false,
      ...over,
    };
  }

  const finished = (state: "done" | "failed" | "stopped", over: Partial<StatementResult> = {}): BackgroundJob =>
    job({ state, duration_ms: 90_000, result: statement({ sql: ALTER, columns: [], rows: [], row_count: 7, duration_ms: 90_000, ...over }) });

  async function start(current: () => BackgroundJob, extra: Partial<Record<string, Handler>> = {}) {
    const env = setup({
      handlers: {
        "editor.run": () => ({ ok: true, result: { ...run([]), background } }),
        "editor.background_get": () => ({ ok: true, result: current() }),
        "editor.background_dismiss": () => ({ ok: true, result: true }),
        ...extra,
      },
    });
    env.screen.show(1);
    await tick();
    vi.useFakeTimers();
    await env.screen.run();
    return env;
  }

  const dockItem = () => must(document.querySelector<HTMLElement>(".task-dock-item"));

  afterEach(() => vi.useRealTimers());

  it("avisa, sem erro, com o comando, o que não rodou e como parar", async () => {
    const { layout } = await start(() => job());
    const notice = must(layout.main.querySelector<HTMLElement>(".sql-background"));
    expect(notice.textContent).toContain("Passou de 60 s e continua rodando no servidor, em segundo plano");
    expect(notice.textContent).toContain(ALTER);
    expect(notice.textContent).toContain("Os 2 comando(s) seguinte(s) deste lote não vão rodar");
    expect(notice.textContent).toContain("botão Parar");
    expect(notice.textContent).toContain("Se fechar o app, o comando continua no servidor");
    expect(layout.main.querySelector<HTMLButtonElement>('[data-action="run-sql"]')?.disabled).toBe(false);
    expect(dockItem().textContent).toContain("Editor SQL · Conn 1");
    expect(dockItem().textContent).toContain("Em segundo plano");
    expectOnlyLanguageTexts(notice);
  });

  it("a bandeja mostra o tempo e vira Concluído com o resultado real", async () => {
    let current = job();
    const { layout, calls } = await start(() => current);
    await vi.advanceTimersByTimeAsync(4000);
    expect(dockItem().textContent).toContain("64 s");
    current = finished("done");
    await vi.advanceTimersByTimeAsync(2000);
    expect(dockItem().textContent).toContain("Concluído");
    expect(layout.main.querySelector(".sql-background")?.textContent).toContain("7 linha(s) afetada(s)");
    const polls = calls.filter(([name]) => name === "editor.background_get").length;
    await vi.advanceTimersByTimeAsync(6000);
    expect(calls.filter(([name]) => name === "editor.background_get")).toHaveLength(polls);
    must(dockItem().querySelector<HTMLButtonElement>('[data-action="task-dock-open"]')).click();
    expect(document.querySelector("dialog")?.textContent).toContain("90.000 ms");
    expect(calls.map(([name]) => name)).toContain("editor.background_dismiss");
  });

  it("Parar pela bandeja e o item termina como parado", async () => {
    let current = job();
    const { calls, layout } = await start(() => current, {
      "editor.background_cancel": () => ({ ok: true, result: { sent: 1 } }),
    });
    const stop = must(dockItem().querySelector<HTMLButtonElement>('[data-action="task-dock-stop"]'));
    stop.click();
    await vi.advanceTimersByTimeAsync(0);
    expect(calls).toContainEqual(["editor.background_cancel", { job_id: "j1" }]);
    expect(stop.disabled).toBe(true);
    current = finished("stopped", { error: { code: "cancelled", message: "x", detail: "" } });
    await vi.advanceTimersByTimeAsync(2000);
    expect(dockItem().textContent).toContain("Parado");
    expect(stop.hidden).toBe(true);
    expect(layout.main.querySelector(".sql-background")?.textContent).toContain("Parado por você");
  });

  it("erro do banco no fim vira Terminou com erro, com a mensagem", async () => {
    const { layout } = await start(() => finished("failed", { error: { code: "query_failed", message: "erro", detail: "1205 Lock wait timeout" } }));
    await vi.advanceTimersByTimeAsync(2000);
    expect(dockItem().textContent).toContain("Terminou com erro");
    expect(layout.main.querySelector(".sql-background")?.textContent).toContain("1205 Lock wait timeout");
  });
});

describe("SQL vindo do Diagrama ER", () => {
  it("acrescenta ao fim do texto guardado, sem apagar, e grava", async () => {
    const { screen, texts } = setup();
    expect(await screen.append(1, "ALTER TABLE t;")).toBe(true);
    expect(screen.code()?.getText()).toBe("SELECT 1;\nSELECT 2;\n\nALTER TABLE t;\n");
    await screen.flush();
    expect(texts.get(1)).toBe("SELECT 1;\nSELECT 2;\n\nALTER TABLE t;\n");
  });

  it("se o texto guardado não pôde ser lido, não grava por cima", async () => {
    const { screen, calls } = setup({ handlers: { "editor.get_text": () => ({ ok: false, error: { code: "x", message: "x" } }) } });
    expect(await screen.append(1, "ALTER TABLE t;")).toBe(false);
    await screen.flush();
    expect(calls.some(([c]) => c === "editor.save_text")).toBe(false);
  });
});
