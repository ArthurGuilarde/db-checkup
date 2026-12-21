import { createRowAnnouncer } from "./row-announcer";
import { withoutReveal } from "./reveal";

/**
 * Seleção de linha de uma grade: clique seleciona, setas movem, Esc limpa.
 * A tabela é refeita a cada leitura; `select` guarda a chave e remarca a linha na nova tabela.
 */
export interface RowSelection {
  /** Liga a seleção na tabela recém-montada e remarca a linha selecionada, se ela ainda existir. */
  attach(table: HTMLTableElement): void;
  /**
   * Depois de trocar só as linhas da tabela (sem refazê-la): remarca a linha selecionada.
   * Devolve `kept` se ela ainda existe, `gone` se sumiu (a seleção continua guardada) e `none` sem seleção.
   */
  sync(): "kept" | "gone" | "none";
  /** Seleciona pela chave (null limpa). */
  select(key: string | null): void;
  selected(): string | null;
}

const INTERACTIVE = "button, a, input, select, textarea, label";

export function rowSelection(keyOf: (row: HTMLTableRowElement) => string | undefined, onSelect: (key: string | null, row: HTMLTableRowElement | null) => void): RowSelection {
  let current: string | null = null;
  let table: HTMLTableElement | null = null;
  // A linha escolhida é anunciada ao leitor de tela; a região fica logo depois da tabela
  const announcer = createRowAnnouncer();
  const announce = (): void => {
    if (table && announcer.root.previousElementSibling !== table) table.after(announcer.root);
    const list = rows();
    announcer.announce(list.find((r) => keyOf(r) === current) ?? null, list);
  };

  const rows = (): HTMLTableRowElement[] => [...(table?.tBodies[0]?.rows ?? [])].filter((r) => keyOf(r) !== undefined);

  function mark(): HTMLTableRowElement | null {
    let found: HTMLTableRowElement | null = null;
    for (const row of rows()) {
      const on = current !== null && keyOf(row) === current;
      row.classList.toggle("row-selected", on);
      row.setAttribute("aria-selected", String(on));
      if (on) found = row;
    }
    return found;
  }

  const api: RowSelection = {
    attach(next) {
      table = next;
      table.classList.add("row-selectable");
      table.tabIndex = 0;
      table.addEventListener("click", (event) => {
        const target = event.target as Element;
        if (target.closest(INTERACTIVE)) return;
        const row = target.closest("tbody tr") as HTMLTableRowElement | null;
        const key = row ? keyOf(row) : undefined;
        if (key !== undefined) {
          api.select(key);
          announce();
        }
      });
      table.addEventListener("keydown", (event) => {
        if (event.key === "Escape") {
          api.select(null);
          announce();
          return;
        }
        if (event.key !== "ArrowDown" && event.key !== "ArrowUp") return;
        const list = rows();
        if (!list.length) return;
        event.preventDefault();
        const index = list.findIndex((r) => keyOf(r) === current);
        const next = index < 0 ? 0 : Math.max(0, Math.min(list.length - 1, index + (event.key === "ArrowDown" ? 1 : -1)));
        const key = keyOf(list[next] as HTMLTableRowElement);
        if (key !== undefined) api.select(key);
        list[next]?.scrollIntoView?.({ block: "nearest" });
        announce();
      });
      if (current === null) return;
      const row = mark();
      if (row) {
        // a leitura é nova: a Inspeção mostra os dados atuais do mesmo item, sem reabrir
        const key = current;
        withoutReveal(() => onSelect(key, row));
      } else {
        // a linha sumiu na nova leitura: a seleção acaba e a Inspeção limpa
        current = null;
        withoutReveal(() => onSelect(null, null));
      }
    },
    sync() {
      if (current === null) return "none";
      return mark() ? "kept" : "gone";
    },
    select(key) {
      current = key;
      const row = mark();
      onSelect(key, row);
    },
    selected: () => current,
  };
  return api;
}
