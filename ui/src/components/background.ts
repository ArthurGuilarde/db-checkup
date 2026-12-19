/**
 * Leituras periódicas que seguem rodando com outra tela na frente.
 * Cada leitura se registra aqui enquanto o relógio dela está ligado; o indicador do topo
 * lista o que está rodando e deixa pausar.
 */
export interface BackgroundTask {
  /** Identifica a leitura (ex.: `clients:3`); registrar de novo a mesma chave troca a anterior. */
  key: string;
  connectionId: number;
  /** Nome da leitura, já traduzido (ex.: "Clientes"). */
  label: string;
  /** Nome da conexão. */
  connectionName: string;
  intervalSeconds: number;
  /** Para o relógio dela (a tela mostra "pausado"). */
  pause(): void;
}

export interface BackgroundTasks {
  register(task: BackgroundTask): void;
  /** Tira a leitura da lista (relógio parado). */
  unregister(key: string): void;
  list(): BackgroundTask[];
  /** Avisa a cada mudança da lista; devolve o cancelamento. */
  subscribe(listener: () => void): () => void;
  /** Pausa tudo que lê a conexão dada. */
  pauseConnection(connectionId: number): void;
  /** Pausa as leituras de todas as conexões menos a dada (trocou a conexão ativa). */
  pauseExcept(connectionId: number | null): void;
  pauseAll(): void;
}

export function createBackgroundTasks(): BackgroundTasks {
  const tasks = new Map<string, BackgroundTask>();
  const listeners = new Set<() => void>();
  const emit = (): void => {
    for (const listener of [...listeners]) listener();
  };
  const pauseWhere = (match: (task: BackgroundTask) => boolean): void => {
    for (const task of [...tasks.values()]) if (match(task)) task.pause();
  };
  return {
    register(task) {
      tasks.set(task.key, task);
      emit();
    },
    unregister(key) {
      if (tasks.delete(key)) emit();
    },
    list: () => [...tasks.values()],
    subscribe(listener) {
      listeners.add(listener);
      return () => listeners.delete(listener);
    },
    pauseConnection: (id) => pauseWhere((task) => task.connectionId === id),
    pauseExcept: (id) => pauseWhere((task) => task.connectionId !== id),
    pauseAll: () => pauseWhere(() => true),
  };
}
