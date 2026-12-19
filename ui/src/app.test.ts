import { afterEach, describe, expect, it, vi } from "vitest";
import { APP_NAME, initLanguage, loadAppInfo, renderApp, startApp } from "./app";
import type { BridgeClient } from "./bridge/client";
import type { CommandName } from "./bridge/commands";
import { getLanguage, setLanguage } from "./i18n";

type Handler = (params: unknown) => unknown;

/** Respostas padrão para os comandos que o início do app sempre chama. */
const defaultHandlers: Partial<Record<CommandName, Handler>> = {
  "connections.list": () => ({ ok: true, result: [] }),
  "vault.status": () => ({ ok: true, result: { available: true, backend: "test" } }),
};

/** Cliente falso: cada comando devolve o envelope definido no teste. */
function fakeClient(handlers: Partial<Record<CommandName, Handler>>) {
  const calls: [string, unknown][] = [];
  const client: BridgeClient = {
    call: ((command: CommandName, params?: unknown) => {
      calls.push([command, params]);
      const handler = handlers[command] ?? defaultHandlers[command];
      return Promise.resolve(
        handler ? handler(params) : { ok: false, error: { code: "unknown_command", message: command } },
      );
    }) as BridgeClient["call"],
  };
  return { client, calls };
}

const info = { name: "DB-Checkup", version: "1.2.3", platform: "Windows" };

afterEach(() => {
  document.body.replaceChildren();
  setLanguage("pt");
});

describe("renderApp", () => {
  it("mostra o nome do app e as três áreas do layout", () => {
    const root = document.createElement("div");
    const layout = renderApp(root);
    expect(root.textContent).toContain(APP_NAME);
    expect(root.querySelector(".sidebar")).toBe(layout.sidebar);
    expect(root.querySelector("main")).toBe(layout.main);
    expect(root.querySelector("#inspector-panel")).toBe(layout.panel);
  });
});

describe("loadAppInfo", () => {
  it("mostra a versão vinda do Python", async () => {
    const layout = renderApp(document.createElement("div"));
    const { client } = fakeClient({ "app.info": () => ({ ok: true, result: info }) });
    await loadAppInfo(layout, client);
    expect(layout.root.querySelector(".version-badge")?.textContent).toBe("v1.2.3");
  });

  it("mostra o erro do Python num toast, sem quebrar", async () => {
    const layout = renderApp(document.createElement("div"));
    const message = "Erro inesperado ao executar app.info.";
    const { client } = fakeClient({
      "app.info": () => ({ ok: false, error: { code: "internal_error", message } }),
    });
    await loadAppInfo(layout, client);
    expect(document.querySelector(".toast-error")?.textContent).toBe(message);
  });
});

describe("initLanguage", () => {
  it("aplica o idioma salvo sem perguntar", async () => {
    const ask = vi.fn();
    const { client } = fakeClient({
      "settings.get": () => ({ ok: true, result: { language: "en", supported_languages: ["pt", "en"] } }),
    });
    expect(await initLanguage(client, ask)).toBe("en");
    expect(getLanguage()).toBe("en");
    expect(ask).not.toHaveBeenCalled();
  });

  it("no primeiro uso pergunta o idioma e salva a escolha", async () => {
    const { client, calls } = fakeClient({
      "settings.get": () => ({ ok: true, result: { language: null, supported_languages: ["pt", "en"] } }),
      "settings.set_language": (p) => ({ ok: true, result: { ...(p as object), supported_languages: [] } }),
    });
    const chosen = await initLanguage(client, () => Promise.resolve("en"));
    expect(chosen).toBe("en");
    expect(getLanguage()).toBe("en");
    expect(calls).toContainEqual(["settings.set_language", { language: "en" }]);
  });

  it("sem ponte usa o idioma do sistema", async () => {
    const { client } = fakeClient({
      "settings.get": () => ({ ok: false, error: { code: "bridge_unavailable", message: "x" } }),
    });
    const language = await initLanguage(client, vi.fn());
    expect(["pt", "en"]).toContain(language);
  });
});

describe("startApp", () => {
  it("troca o idioma pela barra superior sem reiniciar e salva", async () => {
    const root = document.createElement("div");
    const { client, calls } = fakeClient({
      "settings.get": () => ({ ok: true, result: { language: "pt", supported_languages: ["pt", "en"] } }),
      "settings.set_language": () => ({ ok: true, result: { language: "en", supported_languages: [] } }),
      "app.info": () => ({ ok: true, result: info }),
    });
    const layout = await startApp(root, client);
    expect(layout.sidebar.textContent).toContain("Conexões");

    root.querySelector<HTMLElement>('[data-language="en"]')?.click();
    expect(layout.sidebar.textContent).toContain("Create connection");
    expect(layout.sidebar.textContent).not.toContain("Conexões");
    expect(document.documentElement.lang).toBe("en");
    await Promise.resolve();
    expect(calls).toContainEqual(["settings.set_language", { language: "en" }]);
  });

  it("avisa quando não consegue salvar o idioma", async () => {
    const root = document.createElement("div");
    const { client } = fakeClient({
      "settings.get": () => ({ ok: true, result: { language: "pt", supported_languages: [] } }),
      "settings.set_language": () => ({ ok: false, error: { code: "internal_error", message: "disco cheio" } }),
      "app.info": () => ({ ok: true, result: info }),
    });
    await startApp(root, client);
    root.querySelector<HTMLElement>('[data-language="en"]')?.click();
    await new Promise((r) => setTimeout(r, 0));
    expect(document.querySelector(".toast-error")?.textContent).toBe(
      "Could not save the language: disco cheio",
    );
  });

  it("Conectar leva direto ao diagnóstico com a conexão escolhida e marca a conexão ligada", async () => {
    const root = document.createElement("div");
    document.body.append(root);
    const conn = {
      id: 7,
      name: "Loja",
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
    };
    const other = { ...conn, id: 3, name: "Antes" };
    const version = { engine: "postgresql", product: "postgresql", version: "17.12", major: 17, minor: 12, patch: null, display: "PostgreSQL 17.12", raw: "x" };
    const { client } = fakeClient({
      "settings.get": () => ({ ok: true, result: { language: "pt", supported_languages: ["pt", "en"] } }),
      "app.info": () => ({ ok: true, result: info }),
      "connections.list": () => ({ ok: true, result: [other, conn] }),
      "connections.close": () => ({ ok: true, result: null }),
      "connections.open": () => ({
        ok: true,
        result: {
          connection: { ...conn, server_version: "17.12" },
          version,
          rules: { package: "postgresql-17", engine: "postgresql", product: "postgresql", detected: "17", target: "17", status: "exact", package_version: "0.2.0", released_at: "2026-12-15", rule_count: 3 },
        },
      }),
      "rules.status": () => ({ ok: true, result: { active: null, builtin: null, imported: null, errors: [] } }),
    });
    const layout = await startApp(root, client);
    // Clicar na conexão já liga; Desconectar e Conectar de novo leva ao diagnóstico
    root.querySelector<HTMLElement>('.conn-item[data-id="7"]')?.click();
    await vi.waitFor(() => expect(root.querySelector('[data-action="close"]')).not.toBeNull());
    root.querySelector<HTMLElement>('[data-action="close"]')?.click();
    await vi.waitFor(() => expect(root.querySelector('[data-action="open"]:not([disabled])')).not.toBeNull());
    root.querySelector<HTMLElement>('[data-action="open"]')?.click();
    await vi.waitFor(() => expect(layout.main.querySelector("[data-connection]")).not.toBeNull());
    expect(layout.main.querySelector<HTMLElement>("[data-connection]")?.dataset.connection).toBe("7");
    expect(layout.sidebar.querySelector('[data-nav="diagnostics"]')?.getAttribute("aria-current")).toBe("page");
    expect(layout.sidebar.querySelector('[data-nav="connections"]')?.hasAttribute("aria-current")).toBe(false);
    expect(root.querySelector('.conn-item[data-id="7"] .conn-live')).not.toBeNull();
    expect(root.querySelector('.conn-item[data-id="3"] .conn-live')).toBeNull();
  });

  it("Conectar que falha fica nos detalhes com o erro explicado", async () => {
    const root = document.createElement("div");
    document.body.append(root);
    const conn = {
      id: 7, name: "Loja", engine: "postgresql", host: "localhost", port: 55432, username: "dbcheckup", database: "shop",
      safe_mode: true, server_version: null, version_checked_at: null, password_saved: true,
      created_at: "2026-12-14T00:00:00Z", updated_at: "2026-12-14T00:00:00Z",
    };
    const { client } = fakeClient({
      "settings.get": () => ({ ok: true, result: { language: "pt", supported_languages: ["pt", "en"] } }),
      "app.info": () => ({ ok: true, result: info }),
      "connections.list": () => ({ ok: true, result: [conn] }),
      "connections.open": () => ({ ok: false, error: { code: "auth_failed", message: "x", details: { detail: "FATAL" } } }),
    });
    const layout = await startApp(root, client);
    root.querySelector<HTMLElement>('.conn-item[data-id="7"]')?.click();
    await vi.waitFor(() => expect(layout.main.querySelector(".conn-detail")).not.toBeNull());
    root.querySelector<HTMLElement>('[data-action="open"]')?.click();
    await vi.waitFor(() => expect(layout.main.querySelector(".conn-status-error")).not.toBeNull());
    expect(layout.main.querySelector(".conn-detail")).not.toBeNull();
    expect(layout.main.textContent).toContain("Usuário ou senha incorretos");
    expect(layout.sidebar.querySelector('[data-nav="connections"]')?.getAttribute("aria-current")).toBe("page");
    expect(root.querySelector(".conn-live")).toBeNull();
  });
});
