import type { ConnectionRecord, Engine } from "../bridge/commands";
import { loadPref, savePref } from "./prefs";

/** O que o app mostra da conexão ativa, sempre à vista. */
export interface ActiveInfo {
  id: number;
  name: string;
  engine: Engine;
  version: string | null;
  safeMode: boolean;
  /** Ligada nesta sessão do app. */
  connected: boolean;
}

/**
 * Conexão ativa global: uma só para o app todo. Clicar numa conexão em "Conexões salvas" troca
 * o banco do Diagnóstico, do Editor SQL, do Diagrama ER e da Comparativa; o nome fica sempre no topo
 * para ninguém rodar algo no banco errado. É lembrada entre execuções.
 */
export interface ActiveConnection {
  id(): number | null;
  info(): ActiveInfo | null;
  /** Troca a conexão ativa; só avisa quem ouve quando muda de verdade. */
  set(id: number | null): void;
  /** Atualiza o que se sabe das conexões salvas (nome, versão, modo seguro) e restaura a lembrada. */
  describe(records: ConnectionRecord[]): void;
  /** Garante uma conexão ativa que exista entre `ids`: mantém a atual ou usa a primeira. */
  resolve(ids: number[]): number | null;
  /** Diz quais conexões estão ligadas; quem chama avisa depois (describe/set), este não avisa. */
  setConnected(ids: number[]): void;
  isConnected(): boolean;
  subscribe(listener: (id: number | null, info: ActiveInfo | null) => void): () => void;
}

const PREF = "active-connection";

export function createActiveConnection(): ActiveConnection {
  let current: number | null = null;
  let records: ConnectionRecord[] = [];
  let restored = false;
  let connectedIds = new Set<number>();
  const listeners = new Set<(id: number | null, info: ActiveInfo | null) => void>();

  const info = (): ActiveInfo | null => {
    const record = records.find((r) => r.id === current);
    return record
      ? { id: record.id, name: record.name, engine: record.engine, version: record.server_version, safeMode: record.safe_mode, connected: connectedIds.has(record.id) }
      : null;
  };
  const notify = (): void => {
    for (const listener of listeners) listener(current, info());
  };

  const store: ActiveConnection = {
    id: () => current,
    info,
    set(id) {
      if (id === current) return;
      current = id;
      if (id !== null) savePref(PREF, String(id));
      notify();
    },
    describe(next) {
      records = next;
      if (!restored) {
        restored = true;
        const saved = Number(loadPref(PREF));
        if (current === null && records.some((r) => r.id === saved)) {
          current = saved;
        }
      }
      // a conexão ativa foi apagada: não sobra "ativa" apontando para nada
      if (current !== null && !records.some((r) => r.id === current)) current = null;
      notify();
    },
    setConnected(ids) {
      connectedIds = new Set(ids);
    },
    isConnected: () => current !== null && connectedIds.has(current),
    resolve(ids) {
      if (current !== null && ids.includes(current)) return current;
      const first = ids[0] ?? null;
      store.set(first);
      return first;
    },
    subscribe(listener) {
      listeners.add(listener);
      return () => listeners.delete(listener);
    },
  };
  return store;
}
