import { describe, expect, it, vi } from "vitest";
import { fakeClient } from "../test/helpers";
import { onConnectionLost, watchConnectionLost } from "./live";

describe("watchConnectionLost", () => {
  it("avisa quando a ponte responde connection_lost e devolve a resposta igual", async () => {
    const target = new EventTarget();
    const handler = vi.fn();
    const stop = onConnectionLost(handler, target);
    const lostError = { code: "connection_lost", message: "x", details: { id: 7 } };
    const { client } = fakeClient({
      "clients.list": () => ({ ok: false, error: lostError }),
      "logs.access": () => ({ ok: false, error: { code: "timeout", message: "x" } }),
    });
    const watched = watchConnectionLost(client, target);
    expect(await watched.call("clients.list", { id: 7 })).toEqual({ ok: false, error: lostError });
    expect(handler).toHaveBeenCalledWith(7);
    await watched.call("logs.access", { id: 7 });
    expect(handler).toHaveBeenCalledTimes(1);
    stop();
    await watched.call("clients.list", { id: 7 });
    expect(handler).toHaveBeenCalledTimes(1);
  });
});
