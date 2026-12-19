/**
 * Cache em memória do estado de uma tela, por conexão.
 * Vive só enquanto o app está aberto: nada vai para o SQLite.
 */
export interface ScreenCache<T> {
  get(connectionId: number): T | undefined;
  set(connectionId: number, entry: T): void;
  delete(connectionId: number): void;
  has(connectionId: number): boolean;
  /** Descarta as conexões que não existem mais; `onDrop` recebe cada estado descartado. */
  keepOnly(ids: Iterable<number>, onDrop?: (entry: T) => void): void;
  clear(): void;
}

export function createScreenCache<T>(): ScreenCache<T> {
  const map = new Map<number, T>();
  return {
    get: (id) => map.get(id),
    set: (id, entry) => void map.set(id, entry),
    delete: (id) => void map.delete(id),
    has: (id) => map.has(id),
    keepOnly(ids, onDrop) {
      const keep = new Set(ids);
      for (const id of [...map.keys()]) {
        if (keep.has(id)) continue;
        const entry = map.get(id) as T;
        map.delete(id);
        onDrop?.(entry);
      }
    },
    clear: () => map.clear(),
  };
}
