import { afterEach, describe, expect, it, vi } from "vitest";
import type { ConnectionRecord } from "../bridge/commands";
import { createActiveConnection } from "./active-connection";

afterEach(() => window.localStorage.clear());

const record = (id: number, name: string, change: Partial<ConnectionRecord> = {}): ConnectionRecord =>
  ({ id, name, engine: "postgresql", server_version: "17.2", safe_mode: true, ...change }) as ConnectionRecord;

describe("conexão ativa global", () => {
  it("troca a conexão e só avisa quando muda de verdade", () => {
    const active = createActiveConnection();
    const listener = vi.fn();
    active.subscribe(listener);
    active.set(2);
    active.set(2);
    expect(listener).toHaveBeenCalledTimes(1);
    expect(active.id()).toBe(2);
  });

  it("descreve a ativa com nome, banco, versão e modo seguro", () => {
    const active = createActiveConnection();
    active.describe([record(1, "Loja", { safe_mode: false }), record(2, "Blog", { engine: "mysql", server_version: "8.4.1" })]);
    active.set(1);
    expect(active.info()).toEqual({ id: 1, name: "Loja", engine: "postgresql", version: "17.2", safeMode: false, connected: false });
    active.set(2);
    expect(active.info()?.engine).toBe("mysql");
  });

  it("resolve mantém a atual ou usa a primeira", () => {
    const active = createActiveConnection();
    expect(active.resolve([5, 6])).toBe(5);
    active.set(6);
    expect(active.resolve([5, 6])).toBe(6);
    expect(active.resolve([7])).toBe(7);
    expect(active.resolve([])).toBeNull();
  });

  it("lembra a ativa entre execuções e esquece a que foi apagada", () => {
    const first = createActiveConnection();
    first.describe([record(1, "Loja"), record(2, "Blog")]);
    first.set(2);
    const second = createActiveConnection();
    second.describe([record(1, "Loja"), record(2, "Blog")]);
    expect(second.id()).toBe(2);
    second.describe([record(1, "Loja")]);
    expect(second.id()).toBeNull();
  });
});
