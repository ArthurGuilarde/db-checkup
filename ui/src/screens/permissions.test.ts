import { afterEach, describe, expect, it, vi } from "vitest";
import type { ConnectionRecord } from "../bridge/commands";
import { createLayout } from "../components/layout";
import { createPrivilegeNotice } from "../components/privilege-notice";
import { findingBlockReason, gateIntervention, memberBlockReason, setPrivilegeState } from "../components/privileges";
import { runIntervention } from "../components/intervention";
import { setLanguage } from "../i18n";
import { diagnosticsResult, exactRules, finding, tablesIndexesResult } from "../test/fixtures";
import { fakeClient, type Handler } from "../test/helpers";
import { mysqlCatalog, pgCatalog, readOnlyReport } from "../test/privileges-fixtures";
import { createConnectionsScreen } from "./connections";
import { createDiagnosticsScreen } from "./diagnostics";

afterEach(() => setLanguage("pt"));

const record: ConnectionRecord = { ...diagnosticsResult().connection, id: 1, name: "Loja" };
const tick = () => new Promise((resolve) => setTimeout(resolve, 0));

const catalogs: Record<string, Handler> = {
  "privileges.catalog": (p) => ({ ok: true, result: (p as { engine: string }).engine === "mysql" ? mysqlCatalog() : pgCatalog() }),
};
const pgVersion = diagnosticsResult().version;

function connectionsSetup(handlers: Record<string, Handler> = {}) {
  const layout = createLayout();
  document.body.replaceChildren(layout.root);
  const { client, calls } = fakeClient({
    "connections.list": () => ({ ok: true, result: [record] }),
    "vault.status": () => ({ ok: true, result: { available: true, backend: "mem" } }),
    ...catalogs,
    ...handlers,
  });
  const screen = createConnectionsScreen(layout, client, {});
  return { layout, screen, calls, client };
}

describe("Tabela de permissões recomendadas no formulário", () => {
  it("Mostra uma linha por categoria com privilégios e GRANT, e troca com o motor", async () => {
    const { layout, screen } = connectionsSetup();
    await screen.refresh();
    screen.showForm();
    await vi.waitFor(() => expect(layout.main.querySelectorAll("tr[data-category]")).toHaveLength(4));
    const details = layout.main.querySelector<HTMLDetailsElement>('details[data-privileges="table"]');
    expect(details?.open).toBe(true); // ao criar, aberta
    const rows = [...layout.main.querySelectorAll("tr[data-category]")];
    expect(rows.map((r) => r.querySelector("th")?.textContent)).toEqual(["Leitura", "Monitoramento", "Operação", "Administração"]);
    expect(layout.main.querySelector(".priv-intro")?.textContent).toContain("Administração (superusuário no PostgreSQL)");
    expect(rows[1]?.textContent).toContain("GRANT pg_monitor TO usuario_app;");
    expect(rows[1]?.querySelector('[data-action="copy-grant"]')).not.toBeNull();
    const engine = layout.main.querySelector<HTMLSelectElement>('select[name="engine"]');
    if (engine) {
      engine.value = "mysql";
      engine.dispatchEvent(new Event("change"));
    }
    await vi.waitFor(() => expect(layout.main.querySelector(".priv-intro")?.textContent).toContain("root ou ALL PRIVILEGES no MySQL"));
    expect(layout.main.querySelector("tr[data-category=monitoramento]")?.textContent).toContain("GRANT monitoramento ON <banco>.*");
  });

  it("Editar não abre a tabela sozinha, e os textos seguem o idioma (PT e EN)", async () => {
    const { layout, screen } = connectionsSetup();
    await screen.refresh();
    screen.showForm(record);
    await vi.waitFor(() => expect(layout.main.querySelectorAll("tr[data-category]")).toHaveLength(4));
    expect(layout.main.querySelector<HTMLDetailsElement>('details[data-privileges="table"]')?.open).toBe(false);
    setLanguage("en");
    expect(layout.main.querySelector("tr[data-category=leitura] th")?.textContent).toBe("Read");
    expect(layout.main.querySelector(".priv-summary")?.textContent).toBe("Recommended permissions");
    expect(layout.main.querySelector("tr[data-category=leitura]")?.textContent).toContain("GRANT CONNECT ON DATABASE <database> TO app_user;");
    expect(layout.main.querySelector(".priv-intro")?.textContent).toContain("Administration category (superuser on PostgreSQL)");
  });

  it("Depois de Testar cada categoria mostra ✓, ✗ com o que falta ou ?, e destaca a atendida", async () => {
    const { layout, screen } = connectionsSetup({
      "connections.test": () => ({ ok: true, result: { version: pgVersion, rules: {}, privileges: readOnlyReport() } }),
    });
    await screen.refresh();
    screen.showForm(record);
    await vi.waitFor(() => expect(layout.main.querySelectorAll("tr[data-category]")).toHaveLength(4));
    layout.main.querySelector<HTMLButtonElement>('[data-action="test"]')?.click();
    await vi.waitFor(() => expect(layout.main.querySelector(".priv-result")).not.toBeNull());
    const cell = (id: string) => layout.main.querySelector(`tr[data-category=${id}] .priv-result`);
    expect(cell("leitura")?.textContent).toBe("✓ atende");
    expect(cell("monitoramento")?.textContent).toBe("✗ falta: pg_monitor, extensão pg_stat_statements");
    // a segunda categoria falhou: da terceira só aparece o que ela mesma acrescenta
    expect(cell("operacao")?.textContent).toBe("✗ falta: pg_signal_backend");
    expect(cell("administracao")?.textContent).toBe("? não deu para verificar");
    expect(layout.main.querySelector("tr[data-level=true]")?.getAttribute("data-category")).toBe("leitura");
    expect(layout.main.querySelector(".priv-level")?.textContent).toContain("Leitura");
  });

  it("Sem relatório (privileges null) não há coluna de resultado", async () => {
    const { layout, screen } = connectionsSetup({
      "connections.test": () => ({ ok: true, result: { version: pgVersion, rules: {}, privileges: null } }),
    });
    await screen.refresh();
    screen.showForm(record);
    await vi.waitFor(() => expect(layout.main.querySelectorAll("tr[data-category]")).toHaveLength(4));
    layout.main.querySelector<HTMLButtonElement>('[data-action="test"]')?.click();
    await vi.waitFor(() => expect(layout.main.querySelector(".conn-status-ok")).not.toBeNull());
    expect(layout.main.querySelector(".priv-result")).toBeNull();
  });
});

describe("Conexão ativa: relatório, barra lateral e detalhes", () => {
  const open: Record<string, Handler> = {
    "connections.open": () => ({ ok: true, result: { connection: record, version: pgVersion, rules: exactRules } }),
    "privileges.check": () => ({ ok: true, result: { connection: record, version: pgVersion, report: readOnlyReport() } }),
  };

  it("Ao conectar guarda o relatório; Diagnóstico livre e o resto da barra continua como estava", async () => {
    const { layout, screen, calls } = connectionsSetup(open);
    await screen.refresh();
    await screen.open(1);
    await vi.waitFor(() => expect(calls.map(([c]) => c)).toContain("privileges.check"));
    await tick();
    layout.active.set(1);
    screen.showDetail(1);
    const nav = (id: string) => layout.sidebar.querySelector<HTMLElement>(`[data-nav="${id}"]`);
    expect(nav("diagnostics")?.getAttribute("aria-disabled")).toBeNull();
    expect(nav("sql-editor")?.getAttribute("aria-disabled")).toBeNull();
  });

  it("Item da barra sem permissão fica opaco com o motivo e não navega; sem conexão vale o motivo de conexão", () => {
    const layout = createLayout();
    layout.active.describe([record]);
    layout.active.set(1);
    const state = { report: readOnlyReport(), catalog: pgCatalog() };
    state.report.features["er-diagram"] = { status: "blocked", missing: ["pg_monitor"], unknown: [] };
    layout.setPrivileges(state);
    const er = layout.sidebar.querySelector<HTMLButtonElement>('[data-nav="er-diagram"]');
    expect(er?.getAttribute("aria-disabled")).toBe("true");
    expect(er?.dataset.disabledReason).toBe("Precisa da categoria Leitura: falta pg_monitor");
    er?.click();
    expect(layout.getActiveNav()).toBe("connections");
    // sem conexão ligada, o motivo é o da conexão
    layout.setDbNavEnabled(false);
    expect(er?.dataset.disabledReason).toContain("Escolha uma conexão");
    layout.setDbNavEnabled(true);
    expect(er?.dataset.disabledReason).toContain("Precisa da categoria");
    // sem relatório (desconectou) volta ao normal
    layout.setPrivileges(null);
    expect(er?.getAttribute("aria-disabled")).toBeNull();
    setLanguage("en");
    layout.setPrivileges(state);
    expect(er?.dataset.disabledReason).toBe("Needs the Read category: missing pg_monitor");
  });

  it("Aba do Diagnóstico bloqueada fica opaca com o motivo e não abre, nem pela aba salva", async () => {
    const layout = createLayout();
    const { client } = fakeClient({ "inventory.tables_indexes": () => ({ ok: true, result: tablesIndexesResult() }) });
    setPrivilegeState(1, { report: readOnlyReport(), catalog: pgCatalog() });
    const screen = createDiagnosticsScreen(layout, client, () => [record], { askPassword: vi.fn() });
    screen.show(1, "clients"); // aba pedida (salva) está bloqueada
    const tab = (id: string) => layout.main.querySelector<HTMLElement>(`[data-tab="${id}"]`);
    expect(tab("clients")?.getAttribute("aria-disabled")).toBe("true");
    expect(tab("clients")?.dataset.disabledReason).toBe("Precisa da categoria Monitoramento: falta pg_monitor");
    expect(tab("clients")?.getAttribute("aria-selected")).toBe("false");
    expect(tab("tables-indexes")?.getAttribute("aria-selected")).toBe("true");
    tab("clients")?.click();
    expect(tab("clients")?.getAttribute("aria-selected")).toBe("false");
    expect(layout.main.querySelector<HTMLElement>('[data-tab="queries"]')?.getAttribute("aria-disabled")).toBeNull();
  });

  it("Relatório que chega depois tira da aba aberta para a primeira livre", async () => {
    const layout = createLayout();
    const { client } = fakeClient({ "inventory.tables_indexes": () => ({ ok: true, result: tablesIndexesResult() }) });
    const screen = createDiagnosticsScreen(layout, client, () => [record], { askPassword: vi.fn() });
    screen.show(1, "clients");
    expect(layout.main.querySelector('[data-tab="clients"]')?.getAttribute("aria-selected")).toBe("true");
    setPrivilegeState(1, { report: readOnlyReport(), catalog: pgCatalog() });
    expect(layout.main.querySelector('[data-tab="clients"]')?.getAttribute("aria-selected")).toBe("false");
    expect(layout.main.querySelector('[data-tab="tables-indexes"]')?.getAttribute("aria-selected")).toBe("true");
  });

  it("Recurso parcial abre normalmente e mostra o aviso no topo da aba", () => {
    const layout = createLayout();
    const { client } = fakeClient({ "inventory.tables_indexes": () => ({ ok: true, result: tablesIndexesResult() }) });
    setPrivilegeState(1, { report: readOnlyReport(), catalog: pgCatalog() });
    createDiagnosticsScreen(layout, client, () => [record], { askPassword: vi.fn() }).show(1, "queries");
    const tab = layout.main.querySelector<HTMLElement>('[data-tab="queries"]');
    expect(tab?.getAttribute("aria-disabled")).toBeNull();
    expect(tab?.getAttribute("aria-selected")).toBe("true");
    const notice = layout.main.querySelector<HTMLElement>('.priv-notice[data-feature="queries"]');
    expect(notice?.hidden).toBe(false);
    expect(notice?.textContent).toBe(
      "Acesso parcial. Sem a extensão não há consultas acumuladas. Falta extensão pg_stat_statements (categoria Monitoramento).",
    );
    expect(notice?.closest(".diag-panel")?.firstElementChild).toBe(notice);
    // recurso completo: sem aviso
    expect(layout.main.querySelector<HTMLElement>('.priv-notice[data-feature="tables-indexes"]')?.hidden).toBe(true);
  });

  it("O aviso some quando o relatório passa a completo", () => {
    setPrivilegeState(1, { report: readOnlyReport(), catalog: pgCatalog() });
    const notice = createPrivilegeNotice(() => 1, "sessions.kill");
    expect(notice.hidden).toBe(false);
    const report = readOnlyReport();
    report.features["sessions.kill"] = { status: "ok", missing: [], unknown: [] };
    setPrivilegeState(1, { report, catalog: pgCatalog() });
    expect(notice.hidden).toBe(true);
  });

  it("O aviso diz a categoria do que falta, não a do recurso (Inventário é Leitura)", () => {
    const report = readOnlyReport();
    report.features["tables-indexes"] = { status: "partial", missing: ["pg_monitor"], unknown: [] };
    setPrivilegeState(1, { report, catalog: pgCatalog() });
    const notice = createPrivilegeNotice(() => 1, "tables-indexes");
    expect(notice.textContent).toContain("(categoria Monitoramento)");
  });

  it("Botão de ação fica opaco com o motivo; parcial não bloqueia; o fluxo nem chama a prévia", async () => {
    setPrivilegeState(1, { report: readOnlyReport(), catalog: pgCatalog() });
    const create = document.createElement("button");
    const kill = document.createElement("button");
    gateIntervention(create, () => 1, "postgresql.access.user.create");
    gateIntervention(kill, () => 1, "postgresql.sessions.cancel");
    expect(create.getAttribute("aria-disabled")).toBe("true");
    expect(create.dataset.disabledReason).toBe("Precisa da categoria Administração: falta superusuário ou pg_read_all_stats");
    expect(kill.getAttribute("aria-disabled")).toBeNull(); // parcial (só as próprias sessões)
    const onClick = vi.fn();
    create.addEventListener("click", onClick);
    create.click();
    expect(onClick).not.toHaveBeenCalled();
    // sem o relatório (desconectou) volta a ficar livre
    setPrivilegeState(1, null);
    expect(create.getAttribute("aria-disabled")).toBeNull();
    setPrivilegeState(1, { report: readOnlyReport(), catalog: pgCatalog() });
    expect(create.getAttribute("aria-disabled")).toBe("true");
    // rede de segurança: executar direto também é barrado antes de ler a prévia
    const { client, calls } = fakeClient({});
    const outcome = await runIntervention(client, 1, "postgresql.access.user.create", {}, { askPassword: vi.fn() });
    expect(outcome).toBe("blocked");
    expect(calls).toEqual([]);
  });

  it("O Executar de um achado de intervenção segue o grupo da regra", () => {
    setPrivilegeState(1, { report: readOnlyReport(), catalog: pgCatalog() });
    const report = readOnlyReport();
    report.features.maintenance = { status: "blocked", missing: ["pg_signal_backend"], unknown: [] };
    setPrivilegeState(1, { report, catalog: pgCatalog() });
    const tableFinding = finding({ rule_id: "postgresql.tables.dead_tuples", suggested_sql_kind: "intervention" });
    expect(findingBlockReason(1, tableFinding)).toBe("Precisa da categoria Operação: falta pg_signal_backend");
    expect(findingBlockReason(1, finding({ rule_id: "postgresql.tables.dead_tuples", suggested_sql_kind: "read" }))).toBeNull();
    expect(findingBlockReason(2, tableFinding)).toBeNull();
  });

  it("Os detalhes da conexão ativa mostram a categoria e Verificar de novo repinta", async () => {
    let level = readOnlyReport();
    const { layout, screen, calls } = connectionsSetup({
      ...open,
      "privileges.check": () => ({ ok: true, result: { connection: record, version: pgVersion, report: level } }),
    });
    await screen.refresh();
    await screen.open(1);
    await vi.waitFor(() => expect(calls.map(([c]) => c)).toContain("privileges.check"));
    await tick();
    screen.showDetail(1);
    const value = () => layout.main.querySelector(".perm-level")?.textContent;
    expect(value()).toBe("Leitura");
    level = { ...readOnlyReport(), level: "monitoramento" };
    layout.main.querySelector<HTMLButtonElement>('[data-action="recheck-privileges"]')?.click();
    await vi.waitFor(() => expect(value()).toBe("Monitoramento"));
    expect(calls.filter(([c]) => c === "privileges.check")).toHaveLength(2);
    setLanguage("en");
    expect(value()).toBe("Monitoring");
    expect(layout.main.textContent).toContain("Permission category");
    expect(layout.main.querySelector('[data-action="recheck-privileges"]')?.textContent).toBe("Check again");
  });

  it("Desconectar apaga o relatório e reabre o que estava opaco", async () => {
    const { layout, screen } = connectionsSetup({ ...open, "connections.close": () => ({ ok: true, result: null }) });
    await screen.refresh();
    await screen.open(1);
    await vi.waitFor(() => expect(layout.sidebar.querySelector('[data-nav="diagnostics"]')).not.toBeNull());
    await tick();
    layout.active.set(1);
    setPrivilegeState(1, { report: readOnlyReport(), catalog: pgCatalog() });
    layout.setPrivileges({ report: { ...readOnlyReport(), features: { ...readOnlyReport().features, diagnostics: { status: "blocked", missing: ["superuser"], unknown: [] } } }, catalog: pgCatalog() });
    expect(layout.sidebar.querySelector('[data-nav="diagnostics"]')?.getAttribute("aria-disabled")).toBe("true");
    await screen.close(1);
    expect(layout.sidebar.querySelector<HTMLElement>('[data-nav="diagnostics"]')?.dataset.disabledReason).toContain("Escolha uma conexão");
    layout.setDbNavEnabled(true);
    expect(layout.sidebar.querySelector('[data-nav="diagnostics"]')?.getAttribute("aria-disabled")).toBeNull();
  });
});

describe("colocar e tirar conta de grupo", () => {
  it("só bloqueia quando se sabe que falta ROLE_ADMIN", () => {
    const state = (role_admin: boolean | null) => {
      const report = readOnlyReport();
      report.engine = "mysql";
      report.features["access.write"] = { status: "ok", missing: [], unknown: [] };
      report.checks = { create_user: true, role_admin };
      setPrivilegeState(77, { report, catalog: mysqlCatalog() });
      return memberBlockReason(77);
    };
    expect(state(false)).toContain("Falta ROLE_ADMIN");
    expect(state(true)).toBeNull();
    expect(state(null)).toBeNull();
  });
});
