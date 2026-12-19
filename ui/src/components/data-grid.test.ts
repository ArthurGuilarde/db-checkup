import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { setLanguage } from "../i18n";
import { expectOnlyLanguageTexts } from "../test/helpers";
import { createDataGrid, type GridColumn, type GridOptions } from "./data-grid";

interface Row {
  id: number;
  name: string;
  size: number | null;
}

const columns: GridColumn<Row>[] = [
  { key: "id", label: "clients.col.pid", numeric: true, value: (r) => r.id },
  { key: "name", label: "clients.col.user", value: (r) => r.name },
  { key: "size", label: "clients.col.duration", numeric: true, value: (r) => r.size, render: (r) => (r.size === null ? "—" : `${r.size} B`) },
];

const rows: Row[] = [
  { id: 1, name: "bravo", size: 30 },
  { id: 2, name: "alfa", size: null },
  { id: 3, name: "Charlie", size: 10 },
  { id: 4, name: "delta", size: 20 },
];

function make(extra: Partial<GridOptions<Row>> = {}, data = rows) {
  const grid = createDataGrid<Row>({ id: "t", columns, rowKey: (r) => String(r.id), ...extra });
  grid.setRows(data);
  document.body.append(grid.root);
  return grid;
}

const bodyKeys = (g: { root: HTMLElement }): string[] => [...g.root.querySelectorAll<HTMLElement>("tbody tr[data-key]")].map((r) => r.dataset.key ?? "");
const headers = (g: { root: HTMLElement }): string[] => [...g.root.querySelectorAll<HTMLElement>("thead th")].map((th) => th.dataset.col ?? "");

beforeEach(() => window.localStorage.clear());
afterEach(() => {
  setLanguage("pt");
  document.body.replaceChildren();
});

describe("Grade única", () => {
  it("Ordena clicando no cabeçalho: crescente, decrescente, sem; nulos sempre no fim", () => {
    const g = make();
    expect(bodyKeys(g)).toEqual(["1", "2", "3", "4"]);
    g.root.querySelector<HTMLElement>('[data-sort="name"]')?.click();
    expect(bodyKeys(g)).toEqual(["2", "1", "3", "4"]); // alfa, bravo, Charlie, delta (sem diferenciar caixa)
    expect(g.root.querySelector('th[data-col="name"]')?.getAttribute("aria-sort")).toBe("ascending");
    g.root.querySelector<HTMLElement>('[data-sort="name"]')?.click();
    expect(bodyKeys(g)).toEqual(["4", "3", "1", "2"]);
    g.root.querySelector<HTMLElement>('[data-sort="name"]')?.click();
    expect(g.sort()).toBeNull();
    expect(bodyKeys(g)).toEqual(["1", "2", "3", "4"]);
    // numérica começa decrescente; o nulo vai para o fim nos dois sentidos
    g.toggleSort("size");
    expect(bodyKeys(g)).toEqual(["1", "4", "3", "2"]);
    g.toggleSort("size");
    expect(bodyKeys(g)).toEqual(["3", "4", "1", "2"]);
  });

  it("Mover colunas, redimensionar e escolher quais mostrar", () => {
    const g = make();
    g.moveColumn("size", "id");
    expect(headers(g)).toEqual(["size", "id", "name"]);
    g.setWidth("name", 200);
    expect(g.root.querySelector<HTMLElement>('col[data-col="name"]')?.style.width).toBe("200px");
    g.setWidth("name", 5);
    expect(g.root.querySelector<HTMLElement>('col[data-col="name"]')?.style.width).toBe("48px"); // mínimo
    g.setColumnHidden("id", true);
    expect(headers(g)).toEqual(["size", "name"]);
    expect(g.root.querySelectorAll("tbody tr:first-child td")).toHaveLength(2);
    g.setColumnHidden("size", true);
    g.setColumnHidden("name", true); // a última não some
    expect(headers(g)).toEqual(["name"]);
    expect(g.root.querySelector<HTMLInputElement>('input[data-col="name"]')?.disabled).toBe(true);
  });

  it("O seletor de colunas esconde e mostra pela caixa de marcar", () => {
    const g = make();
    g.root.querySelector<HTMLElement>('[data-action="choose-columns"]')?.click();
    const box = g.root.querySelector<HTMLInputElement>('input[data-col="name"]');
    if (!box) throw new Error("sem caixa");
    box.checked = false;
    box.dispatchEvent(new Event("change"));
    expect(headers(g)).toEqual(["id", "size"]);
  });

  it("A lista de colunas fecha com Esc ou clique fora e o botão diz se está aberta", () => {
    const g = make();
    const button = g.root.querySelector<HTMLElement>('[data-action="choose-columns"]');
    const chooser = g.root.querySelector<HTMLElement>(".dg-chooser");
    if (!button || !chooser) throw new Error("sem seletor de colunas");
    expect(button.getAttribute("aria-expanded")).toBe("false");
    button.click();
    expect(chooser.dataset.popoverOpen).toBe("true");
    expect(button.getAttribute("aria-expanded")).toBe("true");
    chooser.dispatchEvent(new KeyboardEvent("keydown", { key: "Escape", bubbles: true }));
    expect(chooser.dataset.popoverOpen).toBeUndefined();
    expect(button.getAttribute("aria-expanded")).toBe("false");
    button.click();
    document.body.click();
    expect(chooser.dataset.popoverOpen).toBeUndefined();
    expect(button.getAttribute("aria-expanded")).toBe("false");
  });

  it("A grade marca quando tem uma página só e quando está vazia, para esconder a paginação", () => {
    const g = make();
    expect(g.root.dataset.pages).toBe("one");
    expect(g.root.dataset.empty).toBe("false");
    g.setRows([]);
    expect(g.root.dataset.empty).toBe("true");
    g.setRows(Array.from({ length: 120 }, (_, i) => ({ id: i + 1, name: `n${i}`, size: i })));
    expect(g.root.dataset.pages).toBe("many");
  });

  it("Restaurar é ação de apoio, sem caixa", () => {
    const g = make();
    expect(g.root.querySelector('[data-action="reset-grid"]')?.classList.contains("btn-quiet")).toBe(true);
  });

  it("Pagina em 25, 50, 100 e 500 por página", () => {
    const many = Array.from({ length: 120 }, (_, i) => ({ id: i + 1, name: `n${i}`, size: i }));
    const g = make({}, many);
    expect(g.pageSize()).toBe(100);
    expect(g.pageCount()).toBe(2);
    expect(bodyKeys(g)).toHaveLength(100);
    g.root.querySelector<HTMLElement>('[data-action="page-next"]')?.click();
    expect(bodyKeys(g)).toHaveLength(20);
    expect(g.root.querySelector<HTMLButtonElement>('[data-action="page-next"]')?.disabled).toBe(true);
    const select = g.root.querySelector<HTMLSelectElement>('[data-action="page-size"]');
    expect([...(select?.options ?? [])].map((o) => o.value)).toEqual(["25", "50", "100", "500"]);
    if (select) {
      select.value = "25";
      select.dispatchEvent(new Event("change"));
    }
    expect(g.pageSize()).toBe(25);
    expect(g.page()).toBe(0);
    expect(g.pageCount()).toBe(5);
    expect(g.root.querySelector(".dg-info")?.textContent).toBe("1–25 de 120");
    g.setPageSize(77); // valor fora da lista é ignorado
    expect(g.pageSize()).toBe(25);
  });

  it("Lembra ordem, larguras, colunas, ordenação e tamanho da página por grade; Restaurar volta ao padrão", () => {
    const a = make({}, rows);
    a.moveColumn("size", "id");
    a.setWidth("name", 150);
    a.setColumnHidden("id", true);
    a.toggleSort("name");
    a.setPageSize(50);
    a.root.remove();
    const b = make();
    expect(headers(b)).toEqual(["size", "name"]);
    expect(b.root.querySelector<HTMLElement>('col[data-col="name"]')?.style.width).toBe("150px");
    expect(b.sort()).toEqual({ key: "name", dir: "asc" });
    expect(b.pageSize()).toBe(50);
    // outra grade não é afetada
    const other = createDataGrid<Row>({ id: "outra", columns, rowKey: (r) => String(r.id) });
    expect(other.visibleColumns()).toHaveLength(3);
    b.root.querySelector<HTMLElement>('[data-action="reset-grid"]')?.click();
    expect(headers(b)).toEqual(["id", "name", "size"]);
    expect(b.sort()).toBeNull();
    expect(b.pageSize()).toBe(100);
    expect(b.root.querySelector("col")).toBeNull();
    expect(make().sort()).toBeNull(); // o padrão também ficou gravado
  });

  it("Restaurar volta à ordenação e às colunas padrão informadas", () => {
    const g = make({ defaultSort: { key: "id", dir: "desc" }, defaultHidden: ["size"] });
    expect(bodyKeys(g)).toEqual(["4", "3", "2", "1"]);
    expect(headers(g)).toEqual(["id", "name"]);
    g.toggleSort("name");
    g.setColumnHidden("size", false);
    g.reset();
    expect(g.sort()).toEqual({ key: "id", dir: "desc" });
    expect(headers(g)).toEqual(["id", "name"]);
  });

  it("Migra a preferência antiga (por posição) sem perda", () => {
    window.localStorage.setItem("dbcheckup.ui.cols.t", JSON.stringify({ order: [2, 0, 1], widths: { "1": 222 } }));
    const g = make();
    expect(headers(g)).toEqual(["size", "id", "name"]);
    expect(g.root.querySelector<HTMLElement>('col[data-col="name"]')?.style.width).toBe("222px");
    g.setWidth("id", 90); // passa a gravar no formato novo
    expect(window.localStorage.getItem("dbcheckup.ui.grid.t")).toContain("222");
  });

  it("Clicar na linha seleciona e avisa a tela (Inspeção); botão dentro da célula não seleciona; Esc limpa", () => {
    const seen: (string | null)[] = [];
    const g = make({
      onSelect: (_row, key) => seen.push(key),
      columns: columns.map((c) => (c.key === "size" ? { ...c, render: () => document.createElement("button") } : c)),
    });
    g.root.querySelector<HTMLElement>('tr[data-key="3"] td')?.click();
    expect(g.selectedKey()).toBe("3");
    expect(g.root.querySelector(".row-selected")?.getAttribute("data-key")).toBe("3");
    g.root.querySelector<HTMLElement>('tr[data-key="1"] button')?.click();
    expect(g.selectedKey()).toBe("3");
    g.root.querySelector("table")?.dispatchEvent(new KeyboardEvent("keydown", { key: "ArrowDown", bubbles: true }));
    expect(g.selectedKey()).toBe("4");
    g.root.querySelector("table")?.dispatchEvent(new KeyboardEvent("keydown", { key: "Escape", bubbles: true }));
    expect(g.selectedKey()).toBeNull();
    expect(seen).toEqual(["3", "4", null]);
  });

  it("A coluna com render próprio (como Problemas) continua funcionando e ordena pelo valor", () => {
    const quality: GridColumn<Row> = {
      key: "quality",
      label: "clients.col.quality",
      value: (r) => (r.id % 2 ? 2 : 0),
      render: (r) => {
        const span = document.createElement("span");
        span.className = "ti-quality";
        span.textContent = r.id % 2 ? "alto" : "ok";
        return span;
      },
    };
    const g = make({ columns: [...columns, quality] });
    g.toggleSort("quality");
    expect(bodyKeys(g)).toEqual(["2", "4", "1", "3"]);
    expect(g.root.querySelectorAll(".ti-quality")).toHaveLength(4);
  });

  it("Expõe as linhas filtradas, na ordem atual e de todas as páginas, para exportar", () => {
    const many = Array.from({ length: 60 }, (_, i) => ({ id: i + 1, name: `n${i}`, size: i }));
    const g = make({}, many);
    g.setPageSize(25);
    g.toggleSort("id"); // numérica: começa decrescente
    g.setFilter((r) => r.id % 2 === 0);
    const exported = g.rows();
    expect(exported).toHaveLength(30);
    expect(exported[0]?.id).toBe(60);
    expect(exported.at(-1)?.id).toBe(2);
    expect(bodyKeys(g)).toHaveLength(25);
    g.setFilter(null);
    expect(g.rows()).toHaveLength(60);
  });

  it("Atualizar os dados mantém ordenação, página, seleção e rolagem", () => {
    const many = Array.from({ length: 80 }, (_, i) => ({ id: i + 1, name: `n${i}`, size: i }));
    const seen: (string | null)[] = [];
    const g = make({ onSelect: (_r, key) => seen.push(key) }, many);
    g.setPageSize(25);
    g.toggleSort("name");
    g.setPage(2);
    g.select("60");
    const scroller = g.root.querySelector<HTMLElement>(".dg-scroll");
    if (!scroller) throw new Error("sem rolagem");
    scroller.scrollTop = 120;
    scroller.scrollLeft = 30;
    g.setRows(many.map((r) => ({ ...r, size: (r.size ?? 0) + 1 })));
    expect(g.sort()).toEqual({ key: "name", dir: "asc" });
    expect(g.page()).toBe(2);
    expect(g.pageSize()).toBe(25);
    expect(g.selectedKey()).toBe("60");
    expect(scroller.scrollTop).toBe(120);
    expect(scroller.scrollLeft).toBe(30);
    expect(g.root.querySelector(".dg-scroll")).toBe(scroller);
    // a Inspeção é avisada com a linha atual; se a linha sumir, a seleção acaba
    g.setRows(many.filter((r) => r.id !== 60));
    expect(g.selectedKey()).toBeNull();
    expect(seen.at(-1)).toBeNull();
  });

  it("A página volta para a última quando a leitura nova tem menos linhas", () => {
    const many = Array.from({ length: 80 }, (_, i) => ({ id: i + 1, name: `n${i}`, size: i }));
    const g = make({}, many);
    g.setPageSize(25);
    g.setPage(3);
    g.setRows(many.slice(0, 30));
    expect(g.page()).toBe(1);
  });

  it("10 mil linhas ordenam e desenham sem travar", () => {
    const many = Array.from({ length: 10_000 }, (_, i) => ({ id: i, name: `nome-${(i * 7919) % 10_000}`, size: i % 97 }));
    const g = make({}, many);
    const start = performance.now();
    g.toggleSort("name");
    g.toggleSort("name");
    g.setFilter((r) => (r.size ?? 0) > 10);
    g.setPage(1);
    g.setRows(many);
    const elapsed = performance.now() - start;
    expect(elapsed).toBeLessThan(2000);
    expect(bodyKeys(g)).toHaveLength(100); // só a página vai para o DOM
    expect(g.rows().length).toBeGreaterThan(8000);
  });

  it("Sem linhas mostra o aviso e acompanha o idioma", () => {
    const g = make({}, []);
    expect(g.root.querySelector(".dg-empty")?.textContent).toBe("Nenhuma linha.");
    g.setRows(rows);
    setLanguage("en");
    expect(g.root.querySelector(".dg-columns-btn")?.textContent).toContain("Columns");
    expect(g.root.querySelector(".dg-info")?.textContent).toBe("1–4 of 4");
    expectOnlyLanguageTexts(g.root);
  });

  it("preferência estragada vale o padrão", () => {
    window.localStorage.setItem("dbcheckup.ui.grid.t", "{não é json");
    vi.spyOn(console, "error").mockImplementation(() => undefined);
    expect(make().sort()).toBeNull();
  });
});

describe("Atualização só das linhas", () => {
  it("SetRows reaproveita a tabela e as linhas que não mudaram e troca só as que mudaram", () => {
    const g = make();
    const table = g.root.querySelector("table");
    const row1 = g.root.querySelector('tr[data-key="1"]');
    const row3 = g.root.querySelector('tr[data-key="3"]');
    g.setRows(rows.map((r) => (r.id === 3 ? { ...r, size: 99 } : r)));
    expect(g.root.querySelector("table")).toBe(table);
    expect(g.root.querySelector('tr[data-key="1"]')).toBe(row1);
    expect(g.root.querySelector('tr[data-key="3"]')).toBe(row3); // o mesmo nó, com o dado novo
    expect(row3?.textContent).toContain("99 B");
  });

  it("Mantém a seleção quando a linha some, se a tela pedir (keepMissingSelection)", () => {
    const onSelect = vi.fn();
    const g = make({ keepMissingSelection: true, onSelect });
    g.select("2");
    g.setRows(rows.filter((r) => r.id !== 2));
    expect(g.selectedKey()).toBe("2");
    expect(onSelect).toHaveBeenLastCalledWith(null, "2");
  });
});


describe("Ordenar sem refazer a tabela", () => {
  it("Ordenar reaproveita as linhas e o cabeçalho já desenhados e troca a seta no lugar", () => {
    const g = make();
    const table = g.root.querySelector("table");
    const before = new Map([...g.root.querySelectorAll<HTMLElement>("tbody tr[data-key]")].map((tr) => [tr.dataset.key, tr]));
    const nameHead = g.root.querySelector('th[data-col="name"]');
    g.toggleSort("name");
    expect(g.root.querySelector("table")).toBe(table);
    expect(g.root.querySelector('th[data-col="name"]')).toBe(nameHead);
    expect(bodyKeys(g)).toEqual(["2", "1", "3", "4"]);
    for (const tr of g.root.querySelectorAll<HTMLElement>("tbody tr[data-key]")) expect(before.get(tr.dataset.key)).toBe(tr);
    expect(nameHead?.getAttribute("aria-sort")).toBe("ascending");
    expect(nameHead?.querySelectorAll("svg")).toHaveLength(1);
    g.toggleSort("size");
    expect(nameHead?.hasAttribute("aria-sort")).toBe(false);
    expect(nameHead?.querySelectorAll("svg")).toHaveLength(0);
    expect(g.root.querySelector('th[data-col="size"]')?.getAttribute("aria-sort")).toBe("descending");
    expect(g.root.querySelectorAll('th[data-col="size"] svg')).toHaveLength(1);
  });
});
