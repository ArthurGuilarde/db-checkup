import { afterEach, describe, expect, it, vi } from "vitest";
import type { AuditTrailEvent, AuditTrailResult } from "../bridge/commands";
import { setLanguage } from "../i18n";
import { diagnosticsResult } from "../test/fixtures";
import { expectOnlyLanguageTexts, fakeClient, type Handler } from "../test/helpers";
import { createAuditTrail } from "./audit-trail";

const record = diagnosticsResult().connection;

function event(change: Partial<AuditTrailEvent>): AuditTrailEvent {
  return {
    key: "trail:1",
    source: "trail",
    at: "2026-12-17T17:30:01.456+00:00",
    at_local: "2026-12-17 14:30:01.456",
    user: "maria",
    host: "10.0.0.5",
    application: "app-web",
    schema: "public",
    table: "pedidos",
    object: "public.pedidos",
    action: "UPDATE",
    result: "ok",
    rows: 1,
    before: { id: 1, total: 10 },
    after: { id: 1, total: 12 },
    changed: ["total"],
    ...change,
  };
}

function found(change: Partial<AuditTrailResult> = {}): AuditTrailResult {
  return {
    connection: record,
    read_at: "2026-12-17T21:00:00+00:00",
    trail_exists: true,
    trail_error: null,
    events: [event({}), event({ key: "trail:2", action: "INSERT", before: null, after: { id: 2 }, changed: [], at: "2026-12-17T17:00:00.000+00:00", at_local: "2026-12-17 14:00:00.000" })],
    truncated: false,
    limit: 200,
    log: null,
    zone: "America/Sao_Paulo",
    ...change,
  };
}

function setup(handlers: Record<string, Handler>, askPassword = vi.fn()) {
  const { client, calls } = fakeClient(handlers);
  const trail = createAuditTrail(client, {
    connectionId: () => 1,
    connection: () => record,
    askPassword,
    password: () => undefined,
    rememberPassword: () => undefined,
  });
  document.body.append(trail.root);
  return { trail, calls };
}

function fill(root: HTMLElement, name: string, value: string): void {
  const control = root.querySelector<HTMLInputElement | HTMLSelectElement>(`[name="${name}"]`) as HTMLInputElement;
  control.value = value;
}

afterEach(() => {
  setLanguage("pt");
  document.body.replaceChildren();
});

describe("Auditoria > Rastro", () => {
  it("Busca por usuário, período em milissegundos, objeto, ação e resultado", async () => {
    const { trail, calls } = setup({ "audit.trail_search": () => ({ ok: true, result: found() }) });
    fill(trail.root, "trail-user", " maria ");
    fill(trail.root, "trail-start", "2026-12-17T14:00:00.123");
    fill(trail.root, "trail-end", "2026-12-17T15:00:00.456");
    fill(trail.root, "trail-object", "public.pedidos");
    fill(trail.root, "trail-action", "UPDATE");
    fill(trail.root, "trail-result", "error");
    fill(trail.root, "trail-source", "trail");
    trail.root.querySelector("form")?.dispatchEvent(new Event("submit", { cancelable: true }));
    await vi.waitFor(() => expect(trail.result()).not.toBeNull());
    expect(calls[0]).toEqual([
      "audit.trail_search",
      { id: 1, query: { user: "maria", start: "2026-12-17T14:00:00.123", end: "2026-12-17T15:00:00.456", object: "public.pedidos", action: "UPDATE", result: "error", source: "trail" } },
    ]);
  });

  it("Mostra os eventos com a hora de America/Sao_Paulo", async () => {
    const { trail } = setup({ "audit.trail_search": () => ({ ok: true, result: found() }) });
    await trail.search();
    const rows = [...trail.root.querySelectorAll("tbody tr")];
    expect(rows).toHaveLength(2);
    expect(rows[0]?.textContent).toContain("2026-12-17 14:30:01.456");
    expect(rows[0]?.textContent).toContain("maria");
    expect(rows[0]?.textContent).toContain("Alteração");
    expect(trail.root.textContent).toContain("America/Sao_Paulo");
    expect(trail.root.textContent).toContain("2 evento(s)");
  });

  it("O detalhe mostra antes e depois e destaca o que mudou", async () => {
    const { trail } = setup({ "audit.trail_search": () => ({ ok: true, result: found() }) });
    await trail.search();
    (trail.root.querySelector("tbody tr") as HTMLElement).click();
    const changed = [...trail.root.querySelectorAll<HTMLElement>(".audit-trail-diff tr")].filter((r) => r.classList.contains("audit-trail-changed"));
    expect(changed.map((r) => r.dataset.column)).toEqual(["total"]);
    expect(changed[0]?.textContent).toContain("10");
    expect(changed[0]?.textContent).toContain("12");
    expect(trail.root.querySelector(".audit-trail-detail")?.textContent).toContain("maria");
  });

  it("Exporta os eventos exibidos em CSV pelo diálogo de salvar", async () => {
    const { trail, calls } = setup({
      "audit.trail_search": () => ({ ok: true, result: found() }),
      "audit.trail_export": () => ({ ok: true, result: { filename: "rastro.csv", content: "csv" } }),
      "report.save": () => ({ ok: true, result: { path: "/tmp/rastro.csv", cancelled: false } }),
    });
    expect(trail.root.querySelector<HTMLButtonElement>('[data-action="trail-export"]')?.disabled).toBe(true);
    await trail.search();
    await trail.exportCsv();
    const sent = calls.find(([c]) => c === "audit.trail_export")?.[1] as { events: AuditTrailEvent[] };
    expect(sent.events.map((e) => e.key).sort()).toEqual(["trail:1", "trail:2"]);
    expect(calls.find(([c]) => c === "report.save")?.[1]).toEqual({ filename: "rastro.csv", content: "csv" });
  });

  it("avisa quando a tabela de trilha não existe, apontando a implantação", async () => {
    const { trail } = setup({ "audit.trail_search": () => ({ ok: true, result: found({ trail_exists: false, events: [] }) }) });
    await trail.search();
    expect(trail.root.textContent).toContain("Implantação guiada");
    expect(trail.root.querySelector<HTMLButtonElement>('[data-action="trail-export"]')?.disabled).toBe(true);
  });

  it("avisa quando a trilha não pôde ser lida e quando os logs de acesso estão indisponíveis", async () => {
    const { trail } = setup({
      "audit.trail_search": () => ({ ok: true, result: found({ trail_error: "permission denied", log: { enabled: false, readable: false, reason: "logging_off" } }) }),
    });
    await trail.search();
    expect(trail.root.textContent).toContain("permission denied");
    expect(trail.root.textContent).toContain("logging_off");
  });

  it("avisa que o resultado foi cortado no limite", async () => {
    const { trail } = setup({ "audit.trail_search": () => ({ ok: true, result: found({ truncated: true }) }) });
    await trail.search();
    expect(trail.root.textContent).toContain("200 mais recentes");
  });

  it("pede a senha quando a conexão não está ligada e repete a busca", async () => {
    let first = true;
    const askPassword = vi.fn().mockResolvedValue("segredo");
    const { trail, calls } = setup(
      {
        "audit.trail_search": () => {
          if (first) {
            first = false;
            return { ok: false, error: { code: "password_required", message: "senha", details: null } };
          }
          return { ok: true, result: found() };
        },
      },
      askPassword,
    );
    await trail.search();
    expect(askPassword).toHaveBeenCalledOnce();
    expect(calls.filter(([c]) => c === "audit.trail_search").map(([, p]) => (p as { password?: string }).password)).toEqual([undefined, "segredo"]);
  });

  it("fala só o idioma escolhido", async () => {
    const { trail } = setup({ "audit.trail_search": () => ({ ok: true, result: found() }) });
    await trail.search();
    (trail.root.querySelector("tbody tr") as HTMLElement).click();
    expectOnlyLanguageTexts(trail.root);
  });
});
