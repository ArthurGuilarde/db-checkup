import type { BridgeClient } from "../bridge/client";

/** Código do erro quando o banco derruba a conexão ligada. */
export const CONNECTION_LOST = "connection_lost";
/** Evento no `document` com `detail.id` da conexão que caiu. */
export const CONNECTION_LOST_EVENT = "dbcheckup:connection-lost";

export interface ConnectionLostDetail {
  id: number;
}

/**
 * Envolve o cliente da ponte: qualquer resposta `connection_lost` (de qualquer aba) avisa o app,
 * que desliga a conexão na interface. A resposta segue igual para quem chamou.
 */
export function watchConnectionLost(client: BridgeClient, target: EventTarget = document): BridgeClient {
  return {
    async call(command, params) {
      const res = await client.call(command, params);
      if (!res.ok && res.error.code === CONNECTION_LOST) {
        const id = res.error.details?.id;
        if (typeof id === "number") {
          target.dispatchEvent(new CustomEvent<ConnectionLostDetail>(CONNECTION_LOST_EVENT, { detail: { id } }));
        }
      }
      return res;
    },
  };
}

export function onConnectionLost(handler: (id: number) => void, target: EventTarget = document): () => void {
  const listener = (event: Event): void => {
    const detail = (event as CustomEvent<ConnectionLostDetail>).detail;
    if (detail && typeof detail.id === "number") handler(detail.id);
  };
  target.addEventListener(CONNECTION_LOST_EVENT, listener);
  return () => target.removeEventListener(CONNECTION_LOST_EVENT, listener);
}
