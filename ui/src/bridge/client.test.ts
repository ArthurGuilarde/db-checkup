import { describe, expect, it, vi } from "vitest";
import { ClientErrorCode, createBridgeClient, waitForApi, type PywebviewApi } from "./client";

function fakeApi(impl: PywebviewApi["call"]): () => Promise<PywebviewApi> {
  return () => Promise.resolve({ call: impl });
}

describe("createBridgeClient", () => {
  it("devolve o resultado de sucesso", async () => {
    const call = vi.fn().mockResolvedValue({ ok: true, result: { message: "oi" } });
    const client = createBridgeClient(fakeApi(call));
    const res = await client.call("app.ping", { message: "oi" });
    expect(call).toHaveBeenCalledWith("app.ping", { message: "oi" });
    expect(res).toEqual({ ok: true, result: { message: "oi" } });
  });

  it("repassa o erro padronizado do Python", async () => {
    const error = { code: "unknown_command", message: "Comando desconhecido: x" };
    const client = createBridgeClient(fakeApi(() => Promise.resolve({ ok: false, error })));
    expect(await client.call("app.info")).toEqual({ ok: false, error });
  });

  it("vira erro legível quando o pywebview rejeita", async () => {
    const client = createBridgeClient(fakeApi(() => Promise.reject(new Error("caiu"))));
    const res = await client.call("app.info");
    expect(res.ok).toBe(false);
    if (!res.ok) {
      expect(res.error.code).toBe(ClientErrorCode.transport);
      expect(res.error.details).toEqual({ detail: "caiu" });
    }
  });

  it("rejeita resposta fora do formato", async () => {
    const client = createBridgeClient(fakeApi(() => Promise.resolve("lixo")));
    const res = await client.call("app.info");
    expect(res.ok === false && res.error.code).toBe(ClientErrorCode.badResponse);
  });

  it("avisa quando a ponte não existe (ex.: aberto no navegador)", async () => {
    const client = createBridgeClient(() => Promise.resolve(undefined));
    const res = await client.call("app.info");
    expect(res.ok === false && res.error.code).toBe(ClientErrorCode.unavailable);
  });
});

describe("waitForApi", () => {
  it("resolve quando o pywebview fica pronto", async () => {
    const win = new EventTarget() as unknown as Window;
    const promise = waitForApi(win, 1000);
    const api = { call: vi.fn() };
    win.pywebview = { api };
    win.dispatchEvent(new Event("pywebviewready"));
    expect(await promise).toBe(api);
  });

  it("resolve undefined depois do tempo limite", async () => {
    vi.useFakeTimers();
    const win = new EventTarget() as unknown as Window;
    const promise = waitForApi(win, 100);
    vi.advanceTimersByTime(100);
    expect(await promise).toBeUndefined();
    vi.useRealTimers();
  });
});
