import { afterEach, describe, expect, it, vi } from "vitest";
import type { ConnectionForm, ConnectionRecord, RulesSelection } from "../bridge/commands";
import { createLayout } from "../components/layout";
import { watchConnectionLost } from "../components/live";
import { setLanguage } from "../i18n";
import { expectOnlyLanguageTexts, fakeClient, type Handler } from "../test/helpers";
import { createConnectionsScreen, renderRules, shortLabels, type ConnectionsDeps } from "./connections";

function must<T>(value: T | null | undefined): T {
  if (value === null || value === undefined) throw new Error("elemento esperado não encontrado");
  return value;
}

const tick = () => new Promise((resolve) => setTimeout(resolve, 0));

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

const pg17 = {
  engine: "postgresql",
  product: "postgresql",
  version: "17.12",
  major: 17,
  minor: 12,
  patch: null,
  display: "PostgreSQL 17.12",
  raw: "PostgreSQL 17.12 on x86_64",
};
const rules: RulesSelection = {
  package: "postgresql-17",
  engine: "postgresql",
  product: "postgresql",
  detected: "17",
  target: "17",
  status: "exact",
  package_version: "0.1.0",
  released_at: "2026-12-14",
  rule_count: 1,
};

/** Python de mentira com as conexões em memória. */
function backend(initial: ConnectionRecord[] = [], extra: Partial<Record<string, Handler>> = {}) {
  let rows = [...initial];
  let next = 100;
  const handlers: Record<string, Handler> = {
    "connections.list": () => ({ ok: true, result: rows }),
    "vault.status": () => ({ ok: true, result: { available: true, backend: "mem" } }),
    "connections.create": (p) => {
      const { connection, password, save_password } = p as {
        connection: ConnectionForm;
        password: string | null;
        save_password: boolean;
      };
      if (!connection.host) {
        return { ok: false, error: { code: "invalid_connection", message: "x", details: { field: "host" } } };
      }
      const created = record(next++, {
        ...connection,
        port: Number(connection.port ?? 5432),
        password_saved: Boolean(password && save_password),
      });
      rows.push(created);
      return { ok: true, result: created };
    },
    "connections.update": (p) => {
      const { id, connection } = p as { id: number; connection: ConnectionForm };
      const updated = { ...must(rows.find((r) => r.id === id)), ...connection, port: Number(connection.port) };
      rows = rows.map((r) => (r.id === id ? updated : r));
      return { ok: true, result: updated };
    },
    "connections.delete": (p) => {
      rows = rows.filter((r) => r.id !== (p as { id: number }).id);
      return { ok: true, result: null };
    },
    "connections.test": () => ({ ok: true, result: { version: pg17, rules } }),
    "connections.open": (p) => {
      const { id } = p as { id: number };
      const row = must(rows.find((r) => r.id === id));
      row.server_version = "17.12";
      return { ok: true, result: { connection: row, version: pg17, rules } };
    },
    ...extra,
  };
  return fakeClient(handlers);
}

async function setup(
  initial: ConnectionRecord[] = [],
  extra: Partial<Record<string, Handler>> = {},
  deps: Partial<ConnectionsDeps> = {},
) {
  const layout = createLayout();
  document.body.append(layout.root);
  const { client, calls } = backend(initial, extra);
  const screen = createConnectionsScreen(layout, client, deps);
  await screen.refresh();
  screen.showWelcome();
  return { layout, screen, calls };
}

function fill(root: ParentNode, values: Record<string, string>): void {
  for (const [name, value] of Object.entries(values)) {
    const input = must(root.querySelector<HTMLInputElement | HTMLSelectElement>(`[name="${name}"]`));
    input.value = value;
    input.dispatchEvent(new Event("change"));
  }
}

const click = (root: ParentNode, selector: string) => must(root.querySelector<HTMLElement>(selector)).click();

afterEach(() => {
  document.body.replaceChildren();
  setLanguage("pt");
});

describe("Boas-vindas", () => {
  it("sem conexões salvas dá as boas-vindas; com conexões pede para escolher uma", async () => {
    const empty = await setup([]);
    expect(empty.layout.main.textContent).toContain("Bem-vindo ao DB-Checkup");
    expect(empty.layout.main.querySelector('[data-welcome="pick"]')).toBeNull();
    document.body.replaceChildren();
    const saved = await setup([record(1)]);
    expect(saved.layout.main.querySelector('[data-welcome="pick"]')?.textContent).toContain("Escolha uma conexão");
    expect(saved.layout.main.textContent).not.toContain("Bem-vindo ao DB-Checkup");
  });
});

describe("lista de conexões", () => {
  it("mostra tipo do banco e versão detectada de cada conexão", async () => {
    const { screen } = await setup([record(1, { server_version: "17.12" }), record(2, { engine: "mysql" })]);
    const items = screen.list.querySelectorAll(".conn-item");
    expect(items).toHaveLength(2);
    expect(items[0]?.textContent).toBe("PostgreSQLC1Conn 117.12");
    expect(items[1]?.querySelector(".engine-badge")?.textContent).toBe("MySQL");
    expect(items[1]?.querySelector(".conn-version")?.textContent).toBe("versão não detectada");
  });

  it("Conexões salvas fica acima da Navegação na barra lateral", async () => {
    const { layout } = await setup([record(1)]);
    const sections = [...layout.sidebar.children];
    const saved = sections.findIndex((section) => section.classList.contains("conn-section"));
    const nav = sections.findIndex((section) => section.querySelector('[data-nav="diagnostics"]') !== null);
    expect(saved).toBe(0);
    expect(nav).toBeGreaterThan(saved);
  });

  it('"Criar conexão" fica no bloco de cima e abre o formulário', async () => {
    const { layout } = await setup([record(1)]);
    const create = must(layout.sidebar.querySelector<HTMLElement>('.conn-section [data-nav="connections"]'));
    expect(create.textContent).toContain("Criar conexão");
    expect(layout.sidebar.querySelectorAll('[data-nav="connections"]')).toHaveLength(1);
  });

  it("sem conexões mostra o aviso e o botão de nova conexão", async () => {
    const { layout, screen } = await setup();
    expect(screen.list.querySelector(".conn-empty")?.hasAttribute("hidden")).toBe(false);
    expect(layout.main.querySelector('[data-action="new-connection"]')).not.toBeNull();
  });
});

describe("formulário", () => {
  it("testa, salva e abre os detalhes da nova conexão", async () => {
    const { layout, screen, calls } = await setup();
    click(layout.main, '[data-action="new-connection"]');
    const form = must(layout.main.querySelector("form"));
    expect(form.querySelector<HTMLInputElement>('[name="host"]')?.value).toBe("localhost");
    fill(form, { name: "Local", port: "55432", username: "dbcheckup", database: "shop", password: "x" });

    click(form, '[data-action="test"]');
    await tick();
    expect(form.querySelector(".conn-status-ok")?.textContent).toBe("Conectou: PostgreSQL 17.12");
    expect(calls.at(-1)).toEqual([
      "connections.test",
      {
        connection: { name: "Local", engine: "postgresql", host: "localhost", port: "55432", username: "dbcheckup", database: "shop" },
        password: "x",
        id: null,
      },
    ]);

    click(form, '[data-action="save"]');
    await tick();
    const create = calls.find(([c]) => c === "connections.create")?.[1] as { save_password: boolean };
    expect(create.save_password).toBe(true);
    expect(screen.records().map((r) => r.name)).toEqual(["Local"]);
    expect(layout.main.querySelector(".conn-detail h2")?.textContent).toBe("Local");
  });

  it("troca o placeholder da porta conforme o banco", async () => {
    const { layout } = await setup();
    click(layout.main, '[data-action="new-connection"]');
    const port = must(layout.main.querySelector<HTMLInputElement>('[name="port"]'));
    expect(port.placeholder).toBe("padrão: 5432");
    fill(layout.main, { engine: "mysql" });
    expect(port.placeholder).toBe("padrão: 3306");
  });

  it("banco é obrigatório no PostgreSQL e opcional no MySQL", async () => {
    const { layout } = await setup();
    click(layout.main, '[data-action="new-connection"]');
    const database = must(layout.main.querySelector<HTMLInputElement>('[name="database"]'));
    const hint = must(layout.main.querySelector<HTMLElement>('[data-hint="database"]'));
    expect(database.getAttribute("aria-required")).toBe("true");
    expect(database.placeholder).toBe("obrigatório, ex.: shop");
    expect(hint.hidden).toBe(false);
    fill(layout.main, { engine: "mysql" });
    expect(database.getAttribute("aria-required")).toBe("false");
    expect(database.placeholder).toBe("opcional");
    expect(hint.hidden).toBe(true);
  });

  it("explica o erro do teste e mostra o detalhe técnico", async () => {
    const { layout } = await setup([], {
      "connections.test": () => ({
        ok: false,
        error: { code: "auth_failed", message: "pt", details: { detail: "FATAL: password authentication failed" } },
      }),
    });
    click(layout.main, '[data-action="new-connection"]');
    click(layout.main, '[data-action="test"]');
    await tick();
    const status = must(layout.main.querySelector(".conn-status-error"));
    expect(status.textContent).toContain("Usuário ou senha incorretos");
    expect(status.querySelector("code.tech")?.textContent).toBe("FATAL: password authentication failed");
    setLanguage("en");
    expect(status.textContent).toContain("Wrong user or password");
  });

  it("destaca o campo com erro", async () => {
    const { layout } = await setup();
    click(layout.main, '[data-action="new-connection"]');
    fill(layout.main, { name: "x", host: "" });
    click(layout.main, '[data-action="save"]');
    await tick();
    expect(layout.main.querySelector('[name="host"]')?.getAttribute("aria-invalid")).toBe("true");
    expect(layout.main.querySelector(".conn-status-error")?.textContent).toContain("Confira o campo destacado");
  });

  it("ao editar, senha em branco mantém a guardada", async () => {
    const { layout, screen, calls } = await setup([record(1)]);
    screen.showForm(screen.records()[0]);
    const password = must(layout.main.querySelector<HTMLInputElement>('[name="password"]'));
    expect(password.placeholder).toBe("deixe em branco para manter a guardada");
    fill(layout.main, { name: "Novo nome" });
    click(layout.main, '[data-action="save"]');
    await tick();
    const update = calls.find(([c]) => c === "connections.update")?.[1] as Record<string, unknown>;
    expect(update.id).toBe(1);
    expect(update.password).toBeNull();
    expect(update.save_password).toBe(true);
    expect(screen.list.textContent).toContain("Novo nome");
  });

  it("sem cofre, desliga a opção de guardar a senha e avisa", async () => {
    const { layout } = await setup([], {
      "vault.status": () => ({ ok: true, result: { available: false, backend: "fail" } }),
    });
    click(layout.main, '[data-action="new-connection"]');
    const save = must(layout.main.querySelector<HTMLInputElement>('[name="save_password"]'));
    expect(save.disabled).toBe(true);
    expect(save.checked).toBe(false);
    expect(layout.main.querySelector(".field-hint")?.hasAttribute("hidden")).toBe(false);
  });
});

describe("Conexão ativa global", () => {
  it("Clicar numa conexão liga e a torna a ativa, com destaque, e abre os detalhes na tela Conexões", async () => {
    window.localStorage.clear();
    const { layout, screen, calls } = await setup([record(1), record(2, { engine: "mysql" })]);
    expect(screen.list.querySelector('[data-active="true"]')).toBeNull();
    click(screen.list, '.conn-item[data-id="2"]');
    await tick();
    expect(calls).toContainEqual(["connections.open", { id: 2 }]);
    expect(screen.isOpen(2)).toBe(true);
    expect(layout.active.id()).toBe(2);
    expect(layout.active.info()?.connected).toBe(true);
    expect(screen.list.querySelector('.conn-item[data-id="2"]')?.getAttribute("data-active")).toBe("true");
    expect(screen.list.querySelector('.conn-item[data-id="1"]')?.getAttribute("data-active")).toBeNull();
    expect(layout.main.querySelector(".conn-detail")).not.toBeNull();
    expect(layout.root.querySelector(".active-chip-state")?.textContent).toBe("ligada");
    click(screen.list, '.conn-item[data-id="1"]');
    await tick();
    expect(layout.active.id()).toBe(1);
    expect(screen.list.querySelectorAll('[data-active="true"]')).toHaveLength(1);
  });

  it("Em outra tela o clique liga e troca a conexão ativa, sem abrir os detalhes", async () => {
    window.localStorage.clear();
    const { layout, screen } = await setup([record(1), record(2)]);
    await screen.open(1);
    layout.active.set(1);
    layout.setActiveNav("diagnostics");
    layout.main.replaceChildren(document.createElement("p"));
    click(screen.list, '.conn-item[data-id="2"]');
    await tick();
    expect(layout.active.id()).toBe(2);
    expect(layout.main.querySelector(".conn-detail")).toBeNull();
  });

  it("em outra tela, clicar de novo na conexão ativa abre o cartão dela com Desconectar", async () => {
    window.localStorage.clear();
    const { layout, screen } = await setup([record(1), record(2)]);
    await screen.open(1);
    layout.active.set(1);
    layout.setActiveNav("diagnostics");
    layout.main.replaceChildren(document.createElement("p"));
    click(screen.list, '.conn-item[data-id="1"]');
    await tick();
    expect(layout.active.id()).toBe(1);
    expect(layout.getActiveNav()).toBe("connections");
    expect(layout.main.querySelector(".conn-detail")).not.toBeNull();
    expect(layout.main.querySelector('[data-action="close"]')).not.toBeNull();
  });

  it("Sem conexão ligada, Diagnóstico, Editor SQL e Diagrama ER ficam desabilitados com dica; Configurações segue aberta", async () => {
    window.localStorage.clear();
    const { layout, screen } = await setup([record(1)]);
    for (const nav of ["diagnostics", "sql-editor", "er-diagram"]) {
      const button = must(layout.sidebar.querySelector<HTMLButtonElement>(`[data-nav="${nav}"]`));
      // Indisponível mas alcançável pelo Tab; o motivo vai na dica (aria-describedby), não no title
      expect(button.getAttribute("aria-disabled")).toBe("true");
      expect(button.disabled).toBe(false);
      expect(button.dataset.disabledReason).toContain("Escolha uma conexão");
    }
    for (const nav of ["compare", "actions", "settings"]) {
      expect(must(layout.sidebar.querySelector<HTMLButtonElement>(`[data-nav="${nav}"]`)).getAttribute("aria-disabled")).toBeNull();
    }
    click(screen.list, '.conn-item[data-id="1"]');
    await tick();
    for (const nav of ["diagnostics", "sql-editor", "er-diagram"]) {
      expect(must(layout.sidebar.querySelector<HTMLButtonElement>(`[data-nav="${nav}"]`)).getAttribute("aria-disabled")).toBeNull();
    }
  });

  it("Se a conexão cai ou é desligada numa tela de banco, volta ao estado desligado com Reconectar", async () => {
    window.localStorage.clear();
    const { layout, screen } = await setup([record(1)]);
    click(screen.list, '.conn-item[data-id="1"]');
    await tick();
    layout.setActiveNav("diagnostics");
    layout.main.replaceChildren(document.createElement("p"));
    screen.markLost(1);
    expect(layout.getActiveNav()).toBe("connections");
    expect(layout.main.querySelector(".conn-detail")).not.toBeNull();
    expect(must(layout.main.querySelector('[data-action="open"]')).textContent).toBe("Reconectar");
    expect(must(layout.sidebar.querySelector<HTMLButtonElement>('[data-nav="diagnostics"]')).getAttribute("aria-disabled")).toBe("true");
    expect(layout.main.textContent).not.toContain("connection_lost");
  });

  it("Clicar numa conexão com senha fora do cofre pede a senha; cancelar não liga", async () => {
    window.localStorage.clear();
    const askPassword = vi.fn().mockResolvedValue(null);
    const { screen } = await setup(
      [record(1, { password_saved: false })],
      { "connections.open": () => ({ ok: false, error: { code: "password_required", message: "x" } }) },
      { askPassword },
    );
    click(screen.list, '.conn-item[data-id="1"]');
    await tick();
    expect(askPassword).toHaveBeenCalledOnce();
    expect(screen.isOpen(1)).toBe(false);
  });

  it("Cada item tem o nome na dica e no nome acessível, para o menu recolhido", async () => {
    const { screen } = await setup([record(1)]);
    const item = must(screen.list.querySelector<HTMLElement>(".conn-item"));
    expect(item.title).toBe("Conn 1 · PostgreSQL versão não detectada · desligada");
    expect(item.getAttribute("aria-label")).toBe(item.title);
  });
});

describe("Selo da conexão com o menu recolhido", () => {
  it("Cada conexão tem um selo com o ícone do banco e as iniciais, e a dica traz banco, versão e estado", async () => {
    const { screen } = await setup([record(1, { name: "Loja Prod", server_version: "17.12" }), record(2, { engine: "mysql", name: "Vendas" })]);
    const tiles = [...screen.list.querySelectorAll(".conn-tile")];
    expect(tiles).toHaveLength(2);
    expect(tiles[0]?.querySelector("svg")).not.toBeNull();
    expect(tiles[0]?.textContent).toBe("LP");
    expect(tiles[1]?.className).toContain("engine-mysql");
    expect(screen.list.querySelector<HTMLElement>('.conn-item[data-id="1"]')?.title).toBe(
      "Loja Prod · PostgreSQL 17.12 · desligada",
    );
    await screen.open(1);
    expect(screen.list.querySelector<HTMLElement>('.conn-item[data-id="1"]')?.title).toContain("ligada");
    expect(screen.list.querySelector<HTMLElement>('.conn-item[data-id="1"]')?.title).not.toContain("desligada");
  });

  it("Com 1, 5 e 15 conexões os selos são distintos entre si", async () => {
    for (const total of [1, 5, 15]) {
      const rows = Array.from({ length: total }, (_, i) => record(i + 1, { name: `Servidor de teste ${i + 1}` }));
      const { screen } = await setup(rows);
      const labels = [...screen.list.querySelectorAll(".conn-tile-text")].map((n) => n.textContent);
      expect(labels).toHaveLength(total);
      expect(new Set(labels).size).toBe(total);
      expect(Math.max(...labels.map((l) => l?.length ?? 0))).toBeLessThanOrEqual(4);
      document.body.replaceChildren();
    }
  });
});

describe("abrir conexão", () => {
  it("mostra a versão detectada e o pacote de regras", async () => {
    const { layout, screen } = await setup([record(1)]);
    screen.showDetail(1);
    expect(layout.main.textContent).toContain("Clique em Conectar");
    click(layout.main, '[data-action="open"]');
    await tick();
    const detail = must(layout.main.querySelector(".conn-detail"));
    expect(detail.textContent).toContain("PostgreSQL 17.12");
    expect([...detail.querySelectorAll("code.tech")].map((e) => e.textContent)).toContain("postgresql-17");
    expect(detail.textContent).toContain("postgresql-17 · pacote de regras 0.1.0");
    expect(screen.list.querySelector(".conn-version")?.textContent).toBe("17.12");
  });

  it("mostra o estado conectado nos detalhes e o indicador na lista", async () => {
    const { layout, screen } = await setup([record(1), record(2)]);
    screen.showDetail(1);
    expect(layout.main.querySelector(".conn-state")?.textContent).toBe("não conectada");
    expect(screen.list.querySelector(".conn-live")).toBeNull();
    click(layout.main, '[data-action="open"]');
    await tick();
    expect(layout.main.querySelector(".conn-state-live")?.textContent).toBe("conectada: PostgreSQL 17.12 · gravando o histórico de sessões");
    expect(screen.list.querySelector('.conn-item[data-id="1"] .conn-live')?.getAttribute("title")).toBe(
      "Conectada nesta sessão do app",
    );
    expect(screen.list.querySelector('.conn-item[data-id="2"] .conn-live')).toBeNull();
    expect(screen.isOpen(1)).toBe(true);
    expect(screen.isOpen(2)).toBe(false);
    setLanguage("en");
    expect(layout.main.querySelector(".conn-state-live")?.textContent).toBe("connected: PostgreSQL 17.12 · recording the session history");
    expect(screen.list.querySelector(".conn-live")?.getAttribute("title")).toBe("Connected in this app session");
    setLanguage("pt");
  });

  it("Desconectar para o histórico e volta ao estado não conectada", async () => {
    const { layout, screen, calls } = await setup([record(1)], {
      "connections.close": () => ({ ok: true, result: { id: 1, sampling_stopped: true } }),
    });
    screen.showDetail(1);
    expect(layout.main.querySelector('[data-action="close"]')).toBeNull();
    click(layout.main, '[data-action="open"]');
    await tick();
    // conectada: Conectar fica desligado até Desconectar
    const open = () => layout.main.querySelector<HTMLButtonElement>('[data-action="open"]');
    expect(open()?.disabled).toBe(true);
    expect(open()?.title).toBe("Já conectada. Para conectar de novo, clique em Desconectar antes.");
    click(layout.main, '[data-action="close"]');
    await tick();
    expect(calls.at(-1)).toEqual(["connections.close", { id: 1 }]);
    expect(open()?.disabled).toBe(false);
    expect(screen.isOpen(1)).toBe(false);
    expect(layout.main.querySelector(".conn-state")?.textContent).toBe("não conectada");
    expect(screen.list.querySelector(".conn-live")).toBeNull();
  });

  it("o banco derrubou a conexão: desliga na lista e nos detalhes e avisa", async () => {
    const { layout, screen } = await setup([record(1)]);
    screen.showDetail(1);
    click(layout.main, '[data-action="open"]');
    await tick();
    expect(screen.isOpen(1)).toBe(true);
    const lost = watchConnectionLost(
      fakeClient({
        "clients.list": () => ({ ok: false, error: { code: "connection_lost", message: "x", details: { id: 1 } } }),
      }).client,
    );
    const res = await lost.call("clients.list", { id: 1 });
    expect(res.ok).toBe(false);
    expect(screen.isOpen(1)).toBe(false);
    expect(screen.list.querySelector(".conn-live")).toBeNull();
    expect(layout.main.querySelector(".conn-state")?.textContent).toBe("não conectada");
    expect(document.body.textContent).toContain("A conexão Conn 1 caiu: o banco encerrou a sessão do app.");
    // nos detalhes, Conectar volta a funcionar
    expect(layout.main.querySelector<HTMLButtonElement>('[data-action="open"]')?.disabled).toBe(false);
  });

  it("outra tela aberta não é trocada pelos detalhes quando a conexão cai", async () => {
    const { layout, screen } = await setup([record(1)]);
    screen.showDetail(1);
    click(layout.main, '[data-action="open"]');
    await tick();
    const other = document.createElement("div");
    layout.main.replaceChildren(other);
    screen.markLost(1);
    expect(layout.main.firstChild).toBe(other);
    expect(screen.isOpen(1)).toBe(false);
  });

  it("com onOpened, Conectar que dá certo chama a navegação; o que falha não", async () => {
    const onOpened = vi.fn();
    let fail = true;
    const { layout, screen } = await setup(
      [record(1)],
      {
        "connections.open": () =>
          fail
            ? { ok: false, error: { code: "host_unreachable", message: "x" } }
            : { ok: true, result: { connection: record(1, { server_version: "17.12" }), version: pg17, rules } },
      },
      { onOpened },
    );
    screen.showDetail(1);
    click(layout.main, '[data-action="open"]');
    await tick();
    expect(onOpened).not.toHaveBeenCalled();
    expect(layout.main.querySelector(".conn-status-error")?.textContent).toContain("Não foi possível chegar");
    fail = false;
    click(layout.main, '[data-action="open"]');
    await tick();
    expect(onOpened).toHaveBeenCalledWith(1);
  });

  it("pede a senha quando ela não está no cofre", async () => {
    const askPassword = vi.fn().mockResolvedValue("digitada");
    let attempts = 0;
    const { screen, calls } = await setup(
      [record(1, { password_saved: false })],
      {
        "connections.open": (p) => {
          attempts++;
          const { password } = p as { password?: string };
          if (!password) return { ok: false, error: { code: "password_required", message: "x" } };
          return { ok: true, result: { connection: record(1, { server_version: "17.12" }), version: pg17, rules } };
        },
      },
      { askPassword },
    );
    const opened = await screen.open(1);
    expect(askPassword).toHaveBeenCalledOnce();
    expect(attempts).toBe(2);
    expect(calls.filter(([command]) => command === "connections.open").at(-1)).toEqual(["connections.open", { id: 1, password: "digitada" }]);
    expect(opened?.version.display).toBe("PostgreSQL 17.12");
  });

  it("cancelar a senha não conecta", async () => {
    const { screen } = await setup(
      [record(1, { password_saved: false })],
      { "connections.open": () => ({ ok: false, error: { code: "password_required", message: "x" } }) },
      { askPassword: () => Promise.resolve(null) },
    );
    expect(await screen.open(1)).toBeNull();
  });
});

describe("apagar", () => {
  it("pede confirmação e só apaga se confirmado", async () => {
    const confirmDelete = vi.fn().mockResolvedValueOnce(false).mockResolvedValueOnce(true);
    const { screen, calls } = await setup([record(1), record(2)], {}, { confirmDelete });
    expect(await screen.remove(1)).toBe(false);
    expect(calls.some(([c]) => c === "connections.delete")).toBe(false);
    expect(await screen.remove(1)).toBe(true);
    expect(calls).toContainEqual(["connections.delete", { id: 1 }]);
    expect(screen.records().map((r) => r.id)).toEqual([2]);
    expect(screen.list.querySelectorAll(".conn-item")).toHaveLength(1);
  });

  it("o diálogo padrão de confirmação aparece com o nome da conexão", async () => {
    const { layout, screen } = await setup([record(1)]);
    screen.showDetail(1);
    click(layout.main, '[data-action="delete"]');
    const dialog = must(document.querySelector(".dialog"));
    expect(dialog.textContent).toContain("Apagar a conexão Conn 1?");
    click(dialog, '[data-action="cancel"]');
    await tick();
    expect(document.querySelector(".dialog")).toBeNull();
    expect(screen.records()).toHaveLength(1);
  });
});

describe("idiomas", () => {
  it("formulário e detalhes só têm textos do idioma atual", async () => {
    const { layout, screen } = await setup([record(1)]);
    screen.showForm();
    expectOnlyLanguageTexts(layout.root);
    setLanguage("pt");
    await screen.open(1);
    screen.showDetail(1);
    expectOnlyLanguageTexts(layout.root);
  });
});

describe("pacote de regras da versão", () => {
  it("versão exata mostra pacote, versão e data", () => {
    setLanguage("pt");
    const node = renderRules(rules);
    expect(node.className).toBe("rules-ok");
    expect(node.textContent).toContain("postgresql-17");
    expect(node.textContent).toContain("0.1.0");
    expect(node.textContent).toContain("2026-12-14");
  });

  it("outra versão mostra aviso com a detectada e a usada, e troca de idioma", () => {
    setLanguage("pt");
    const node = renderRules({ ...rules, status: "nearest", detected: "16", package: "postgresql-17" });
    expect(node.className).toBe("rules-warning");
    expect(node.textContent).toContain("Não há regras para a versão 16");
    expect(node.querySelectorAll("code.tech")).not.toHaveLength(0);
    setLanguage("en");
    expect(node.textContent).toContain("There are no rules for version 16");
    setLanguage("pt");
  });

  it("MariaDB, banco não coberto e pacote indisponível também avisam", () => {
    setLanguage("pt");
    expect(renderRules({ ...rules, status: "nearest", product: "mariadb" }).textContent).toContain("MariaDB");
    expect(renderRules({ ...rules, status: "unsupported", target: null }).textContent).toContain("não cobre");
    expect(renderRules({ ...rules, status: "unavailable", package_version: null }).textContent).toContain(
      "Nenhum pacote",
    );
  });
});

describe("modo seguro", () => {
  it("nasce ligado e aparece na tela", async () => {
    setLanguage("pt");
    const { layout, screen } = await setup([record(1)]);
    screen.showDetail(1);
    expect(layout.main.querySelector(".safe-on")?.textContent).toContain("ligado");
    expect(screen.list.querySelector(".safe-off-badge")).toBeNull();
  });

  it("desligar pede confirmação e fica visível na lista e nos detalhes", async () => {
    setLanguage("pt");
    const confirmSafeModeOff = vi.fn().mockResolvedValue(true);
    const { layout, screen, calls } = await setup(
      [record(1)],
      { "connections.set_safe_mode": () => ({ ok: true, result: record(1, { safe_mode: false }) }) },
      { confirmSafeModeOff },
    );
    screen.showDetail(1);
    layout.main.querySelector<HTMLButtonElement>('[data-action="toggle-safe-mode"]')?.click();
    await vi.waitFor(() => expect(layout.main.querySelector(".safe-off")).not.toBeNull());
    expect(confirmSafeModeOff).toHaveBeenCalledOnce();
    expect(calls.at(-1)).toEqual(["connections.set_safe_mode", { id: 1, enabled: false, confirmed: true }]);
    expect(layout.main.querySelector(".safe-off")?.textContent).toContain("desligado");
    expect(screen.list.querySelector(".safe-off-badge")?.getAttribute("title")).toBe("Modo seguro desligado");
  });

  it("cancelar a confirmação mantém ligado", async () => {
    const { screen, calls } = await setup([record(1)], {}, { confirmSafeModeOff: () => Promise.resolve(false) });
    expect(await screen.setSafeMode(1, false)).toBe(false);
    expect(calls.some(([c]) => c === "connections.set_safe_mode")).toBe(false);
  });

  it("ligar de novo não pede confirmação", async () => {
    const confirmSafeModeOff = vi.fn();
    const { screen, calls } = await setup(
      [record(1, { safe_mode: false })],
      { "connections.set_safe_mode": () => ({ ok: true, result: record(1) }) },
      { confirmSafeModeOff },
    );
    expect(screen.list.querySelector(".safe-off-badge")).not.toBeNull();
    expect(await screen.setSafeMode(1, true)).toBe(true);
    expect(confirmSafeModeOff).not.toHaveBeenCalled();
    expect(calls.at(-1)).toEqual(["connections.set_safe_mode", { id: 1, enabled: true, confirmed: false }]);
    expect(screen.list.querySelector(".safe-off-badge")).toBeNull();
  });
});

describe("selos do menu recolhido", () => {
  it("conexões com nomes parecidos recebem selos diferentes", () => {
    const labels = shortLabels([
      { id: 1, name: "Loja PG" },
      { id: 2, name: "Loja MySQL" },
      { id: 3, name: "Loja PG 17" },
      { id: 4, name: "Loja PG" },
    ]);
    const values = [...labels.values()];
    expect(new Set(values).size).toBe(4);
    expect(labels.get(1)).toBe("LP");
    expect(labels.get(2)).toBe("LM");
    expect(values.every((v) => v.length <= 3)).toBe(true);
  });

  it("nome de uma palavra usa as duas primeiras letras", () => {
    expect([...shortLabels([{ id: 1, name: "producao" }]).values()]).toEqual(["PR"]);
  });
});
