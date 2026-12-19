import { CircleStop, Unplug } from "lucide";
import type { BridgeClient } from "../bridge/client";
import type { ConnectionRecord } from "../bridge/commands";
import { bindAttr, bindText, type MessageKey } from "../i18n";
import { el } from "./dom";
import { icon } from "./icons";
import { runIntervention, type InterventionOutcome } from "./intervention";
import { gateIntervention } from "./privileges";

export type SessionAction = "cancel" | "terminate";

export interface SessionActionsDeps {
  connectionId: () => number;
  connection: (id: number) => ConnectionRecord | undefined;
  askPassword: (record: ConnectionRecord) => Promise<string | null>;
  /** Depois de executar: a tela relê os dados. */
  onDone: () => void;
}

const ACTIONS: { action: SessionAction; label: MessageKey; hint: MessageKey; data: string; iconNode: typeof CircleStop }[] = [
  { action: "cancel", label: "sessionActions.cancel", hint: "sessionActions.cancelHint", data: "cancel-query", iconNode: CircleStop },
  { action: "terminate", label: "sessionActions.terminate", hint: "sessionActions.terminateHint", data: "terminate-session", iconNode: Unplug },
];

/** Roda cancelar consulta ou encerrar sessão pela base das intervenções. */
export async function runSessionAction(
  client: BridgeClient,
  deps: SessionActionsDeps,
  action: SessionAction,
  pid: number,
): Promise<InterventionOutcome> {
  const id = deps.connectionId();
  const record = deps.connection(id);
  if (!record) return "failed";
  const outcome = await runIntervention(client, id, `${record.engine}.sessions.${action}`, { pid }, {
    askPassword: deps.askPassword,
  });
  if (outcome === "done") deps.onDone();
  return outcome;
}

/**
 * Botões Cancelar consulta e Encerrar sessão de uma sessão do servidor. A sessão do próprio app
 * não tem ações: aparece só a marca "sessão do app".
 */
export function sessionActions(
  client: BridgeClient,
  deps: SessionActionsDeps,
  pid: number,
  own = false,
): HTMLElement {
  if (own) {
    const mark = bindText(el("span", "session-own muted"), "sessionActions.own");
    bindAttr(mark, "title", "sessionActions.ownHint");
    mark.dataset.own = "true";
    return mark;
  }
  const wrap = el("span", "session-actions");
  for (const item of ACTIONS) {
    const button = el("button", "btn btn-small btn-danger-ghost", icon(item.iconNode), bindText(el("span"), item.label));
    button.type = "button";
    button.dataset.action = item.data;
    button.dataset.pid = String(pid);
    bindAttr(button, "title", item.hint);
    // Sem permissão para agir em sessões, o botão fica opaco com o motivo
    gateIntervention(button, deps.connectionId, () => `${deps.connection(deps.connectionId())?.engine ?? "postgresql"}.sessions.${item.action}`);
    button.addEventListener("click", () => {
      button.disabled = true;
      void runSessionAction(client, deps, item.action, pid).finally(() => {
        button.disabled = false;
      });
    });
    wrap.append(button);
  }
  return wrap;
}
