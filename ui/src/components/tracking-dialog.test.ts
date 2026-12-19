import { afterEach, describe, expect, it, vi } from "vitest";
import type { TrackingJoinSuggestion, TrackingSessionInfo } from "../bridge/commands";
import { setLanguage } from "../i18n";
import { clientSession, clientsResult, diagnosticsResult } from "../test/fixtures";
import { fakeClient, type Handler } from "../test/helpers";
import { detail, FAST_SQL, heavy, list, SLOW_SQL, summary } from "../test/tracking-fixtures";
import { createClientsView } from "../screens/clients";
import { createQueriesView } from "../screens/queries";
import { openTrackQueryDialog, openTrackSessionDialog, suggestSnippet } from "./tracking-dialog";

const record = diagnosticsResult().connection;
const deps = () => ({
  connectionId: () => 1,
  connection: () => record,
  askPassword: vi.fn(async () => "pw"),
  openTracking: vi.fn(),
});

const candidate = (writes: boolean, source: "current" | "snapshot" = "current") => ({
  source,
  snapshot_id: source === "snapshot" ? 3 : null,
  taken_at: source === "snapshot" ? "2026-12-12T10:00:00+00:00" : null,
  writes_target: writes,
  query: heavy({ key: "old", sql: SLOW_SQL, digest: "9f3c1a7e" + "0".repeat(56) }),
});

const sourceOk = { available: true, missing: [], notes: [], howto: null, intervention: null, history: true, history_short: true, history_long: true, session_digest: true } as never;

function info(change: Partial<TrackingSessionInfo> = {}): TrackingSessionInfo {
  return { digest: "4ad21b9c" + "0".repeat(56), digest_source: "statement_digest", sql: FAST_SQL, tables: [{ schema: "ic_ferramentas", name: "f_CartaoICP" }], query: null, join: null, candidates: [], source: sourceOk, ...change };
}

const join = (already = false): TrackingJoinSuggestion => ({ tracking_id: 7, name: "Carga do cartão", already_version: already, reason: "same_target" });

afterEach(() => {
  setLanguage("pt");
  document.body.replaceChildren();
});

const flush = () => new Promise((r) => setTimeout(r, 0));
const must = <T,>(v: T | null | undefined): T => {
  if (v === null || v === undefined) throw new Error("elemento não encontrado");
  return v;
};
const form = () => must(document.querySelector<HTMLFormElement>("form.tracking-dialog"));
const confirm = () => must(form().querySelector<HTMLButtonElement>('[data-action="confirm-track"]'));

describe("diálogo Acompanhar da aba Consultas", () => {
  it("Mostra nome, versão atual, anteriores sugeridas e a opção de nenhuma", async () => {
    const { client } = fakeClient({
      "tracking.previous_candidates": () => ({ ok: true, result: { candidates: [candidate(true), candidate(false, "snapshot")] } }),
    });
    const done = openTrackQueryDialog(client, deps(), heavy());
    await flush();
    const f = form();
    expect(must(f.querySelector<HTMLInputElement>("#tracking-name-input")).value).toContain("f_CartaoICP");
    expect(f.textContent).toContain("INSERT INTO ic_ferramentas.f_CartaoICP");
    const options = [...f.querySelectorAll<HTMLOptionElement>("select.tracking-previous option")];
    expect(options.length).toBe(3); // nenhuma + 2 candidatas
    expect(must(options[0]).value).toBe("");
    const groups = [...f.querySelectorAll<HTMLOptGroupElement>("select.tracking-previous optgroup")].map((g) => g.label);
    expect(groups.some((g) => g.includes("snapshot"))).toBe(true); // o snapshot aparece em grupo próprio, com a data
    f.querySelector<HTMLButtonElement>('[data-action="cancel"]')?.click();
    expect(await done).toBeNull();
  });

  it("O modo por texto vem com o trecho preenchido e a criação leva previous e modo", async () => {
    const created = detail();
    let params: Record<string, unknown> = {};
    const { client } = fakeClient({
      "tracking.previous_candidates": () => ({ ok: true, result: { candidates: [candidate(true)] } }),
      "tracking.create": (p) => {
        params = p as Record<string, unknown>;
        return { ok: true, result: created };
      },
    });
    const d = deps();
    const done = openTrackQueryDialog(client, d, heavy());
    await flush();
    const f = form();
    const snippet = must(f.querySelector<HTMLInputElement>(".tracking-snippet"));
    expect(snippet.value).toBe(suggestSnippet(FAST_SQL));
    expect(snippet.disabled).toBe(true);
    const text = must(f.querySelector<HTMLInputElement>('input[name="tracking-mode"][value="text"]'));
    text.checked = true;
    text.dispatchEvent(new Event("change"));
    expect(snippet.disabled).toBe(false);
    const select = must(f.querySelector<HTMLSelectElement>("select.tracking-previous"));
    select.value = "0";
    f.requestSubmit();
    expect(await done).toBe(created);
    expect(params).toMatchObject({ id: 1, mode: "text", snippet: snippet.value });
    expect(params.previous).toBeTruthy();
    expect(d.openTracking).toHaveBeenCalledWith(created.tracking.id);
  });

  it("Sem nenhuma anterior a criação segue com previous nulo", async () => {
    let params: Record<string, unknown> = {};
    const { client } = fakeClient({
      "tracking.previous_candidates": () => ({ ok: true, result: { candidates: [] } }),
      "tracking.create": (p) => {
        params = p as Record<string, unknown>;
        return { ok: true, result: detail() };
      },
    });
    const done = openTrackQueryDialog(client, deps(), heavy());
    await flush();
    form().requestSubmit();
    await done;
    expect(params.previous).toBeNull();
    expect(params.mode).toBe("digest");
  });
});

describe("diálogo Acompanhar da aba Sessões", () => {
  const session = { pid: 9, query: FAST_SQL, user: "app", host: "10.0.0.1", seconds: 12, rowsLocked: 100, tablesLocked: 2 };

  it("Sugere juntar como nova versão e envia o acompanhamento escolhido", async () => {
    const added = vi.fn(() => ({ ok: true as const, result: detail() }));
    const { client } = fakeClient({
      "tracking.session_info": () => ({ ok: true, result: info({ join: join() }) }),
      "tracking.list": () => ({ ok: true, result: list({ trackings: [summary({ id: 7 })] }) }),
      "tracking.add_version": added as Handler,
    });
    const done = openTrackSessionDialog(client, deps(), session);
    await flush();
    const f = form();
    expect(f.textContent).toContain("Carga do cartão");
    const radios = [...f.querySelectorAll<HTMLInputElement>('input[type="radio"]:not([name="tracking-mode"])')];
    expect(radios.length).toBe(2);
    expect(must(radios[0]).checked).toBe(true); // juntar é o padrão
    f.requestSubmit();
    await done;
    expect(added).toHaveBeenCalledWith(expect.objectContaining({ tracking_id: 7 }));
  });

  it("Escolher criar novo não envia o acompanhamento para juntar", async () => {
    let params: Record<string, unknown> = {};
    const { client } = fakeClient({
      "tracking.session_info": () => ({ ok: true, result: info({ join: join() }) }),
      "tracking.list": () => ({ ok: true, result: list({ trackings: [summary({ id: 7 })] }) }),
      "tracking.create_from_session": (p) => {
        params = p as Record<string, unknown>;
        return { ok: true, result: detail() };
      },
    });
    const done = openTrackSessionDialog(client, deps(), session);
    await flush();
    const radios = [...form().querySelectorAll<HTMLInputElement>('input[type="radio"]:not([name="tracking-mode"])')];
    must(radios[1]).checked = true;
    must(radios[1]).dispatchEvent(new Event("change"));
    form().requestSubmit();
    await done;
    expect(params.join_tracking_id ?? null).toBeNull();
  });

  it("Consulta que já é versão de um acompanhamento só oferece abrir", async () => {
    const d = deps();
    const create = vi.fn();
    const { client } = fakeClient({
      "tracking.session_info": () => ({ ok: true, result: info({ join: join(true) }) }),
      "tracking.list": () => ({ ok: true, result: list({ trackings: [summary({ id: 7 })] }) }),
      "tracking.create_from_session": create as Handler,
    });
    const done = openTrackSessionDialog(client, d, session);
    await flush();
    expect(form().textContent).toContain("Carga do cartão");
    confirm().click();
    await done;
    expect(create).not.toHaveBeenCalled();
  });
});

describe("botões Acompanhar", () => {
  it("Cada linha da aba Consultas tem o botão Acompanhar", async () => {
    const queries = {
      engine: "postgresql", available: true, reason: null, howto: null, intervention: null,
      since: null, until: null, sort: "total_time", limit: 20, table: null, include_system: false,
      accumulated: true, rows_read_kind: "blocks", candidates: 2, matched: 2, hidden: 0,
      queries: [heavy({ rank: 1, key: "a" }), heavy({ rank: 2, key: "b" })],
    };
    const { client, calls } = fakeClient({
      "queries.snapshots": () => ({ ok: true, result: [] }),
      "queries.top": () => ({ ok: true, result: queries as never }),
      "tracking.previous_candidates": () => ({ ok: true, result: { candidates: [] } }),
    });
    const view = createQueriesView(client, { ...deps(), inspect: vi.fn() });
    document.body.append(view.root);
    await view.refresh();
    const buttons = view.root.querySelectorAll<HTMLButtonElement>('[data-action="track-query"]');
    expect(buttons.length).toBe(2);
    must(buttons[0]).click();
    await flush();
    expect(calls.some((c) => c[0] === "tracking.previous_candidates")).toBe(true);
    expect(document.querySelector("form.tracking-dialog")).not.toBeNull();
  });

  it("Só sessões ativas com consulta e que não são do app têm o botão", async () => {
    const sessions = [
      clientSession({ pid: 1, state: "active", query: FAST_SQL, own: false }),
      clientSession({ pid: 2, state: "idle", query: "", own: false }),
      clientSession({ pid: 3, state: "active", query: FAST_SQL, own: true }),
    ];
    const base = clientsResult();
    const result = { ...base, clients: { ...base.clients, sessions } };
    const { client } = fakeClient({ "clients.list": () => ({ ok: true, result }) } as Record<string, Handler>);
    const view = createClientsView(client, { ...deps(), now: () => new Date("2026-12-15T10:30:00Z") });
    document.body.append(view.root);
    await view.refresh();
    const pids = [...view.root.querySelectorAll<HTMLElement>('[data-action="track-query"]')].map((b) => b.dataset.pid);
    expect(pids).toEqual(["1"]);
  });
});
