import type { CommandName, ParamsOf, ResultOf } from "./commands";

/** Erro padronizado da ponte: código estável e mensagem legível. */
export interface BridgeError {
  code: string;
  message: string;
  details?: Record<string, unknown>;
}

export type BridgeResult<T> = { ok: true; result: T } | { ok: false; error: BridgeError };

/** Códigos gerados do lado da interface (os do Python vêm em error.code). */
export const ClientErrorCode = {
  unavailable: "bridge_unavailable",
  transport: "bridge_transport",
  badResponse: "bridge_bad_response",
} as const;

/** O que o pywebview injeta em window.pywebview.api (só o método call). */
export interface PywebviewApi {
  call(command: string, params: Record<string, unknown>): Promise<unknown>;
}

declare global {
  interface Window {
    pywebview?: { api?: PywebviewApi };
  }
}

const DEFAULT_READY_TIMEOUT_MS = 5000;

/** Espera o pywebview injetar a API (evento "pywebviewready"). */
export function waitForApi(
  win: Window = window,
  timeoutMs = DEFAULT_READY_TIMEOUT_MS,
): Promise<PywebviewApi | undefined> {
  const current = win.pywebview?.api;
  if (current) return Promise.resolve(current);
  return new Promise((resolve) => {
    const timer = setTimeout(() => {
      win.removeEventListener("pywebviewready", onReady);
      resolve(win.pywebview?.api);
    }, timeoutMs);
    function onReady(): void {
      clearTimeout(timer);
      resolve(win.pywebview?.api);
    }
    win.addEventListener("pywebviewready", onReady, { once: true });
  });
}

function isBridgeResult(value: unknown): value is BridgeResult<unknown> {
  if (typeof value !== "object" || value === null || !("ok" in value)) return false;
  if (value.ok === true) return "result" in value;
  if (value.ok !== false || !("error" in value)) return false;
  const error = value.error;
  return (
    typeof error === "object" &&
    error !== null &&
    "code" in error &&
    typeof error.code === "string" &&
    "message" in error &&
    typeof error.message === "string"
  );
}

function failure(code: string, message: string, details?: Record<string, unknown>) {
  return { ok: false as const, error: { code, message, ...(details ? { details } : {}) } };
}

export interface BridgeClient {
  call<K extends CommandName>(command: K, params?: ParamsOf<K>): Promise<BridgeResult<ResultOf<K>>>;
}

/**
 * Cliente tipado da ponte. `call` nunca rejeita: devolve sempre resultado ou erro padronizado,
 * para nenhuma falha do Python derrubar a interface.
 */
export function createBridgeClient(getApi: () => Promise<PywebviewApi | undefined> = waitForApi): BridgeClient {
  return {
    async call(command, params) {
      const api = await getApi();
      if (!api) {
        return failure(ClientErrorCode.unavailable, "A ponte com o Python não está disponível.");
      }
      let raw: unknown;
      try {
        raw = await api.call(command, (params ?? {}) as Record<string, unknown>);
      } catch (err) {
        const detail = err instanceof Error ? err.message : String(err);
        return failure(ClientErrorCode.transport, `Falha ao chamar ${command}.`, { detail });
      }
      if (!isBridgeResult(raw)) {
        return failure(ClientErrorCode.badResponse, `Resposta inesperada de ${command}.`);
      }
      return raw as BridgeResult<ResultOf<typeof command>>;
    },
  };
}

export const bridge = createBridgeClient();
