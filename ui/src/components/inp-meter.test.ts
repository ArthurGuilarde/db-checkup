import { afterEach, describe, expect, it, vi } from "vitest";
import { describeTarget, inpMeterEnabled, splitEntry, startInpMeter, type SlowInteraction } from "./inp-meter";

type Callback = (list: { getEntries(): PerformanceEntry[] }) => void;

/** PerformanceObserver de mentira: guarda o callback por tipo para o teste entregar entradas. */
function fakeObserver(types: string[]) {
  const callbacks = new Map<string, Callback>();
  const disconnected: string[] = [];
  class Fake {
    private type = "";
    static supportedEntryTypes = types;
    constructor(private readonly cb: Callback) {}
    observe(init: { type: string }) {
      this.type = init.type;
      callbacks.set(init.type, this.cb);
    }
    disconnect() {
      disconnected.push(this.type);
    }
  }
  vi.stubGlobal("PerformanceObserver", Fake);
  return {
    emit: (type: string, entries: object[]) => callbacks.get(type)?.({ getEntries: () => entries as PerformanceEntry[] }),
    callbacks,
    disconnected,
  };
}

const slowClick = (target: Node | null, extra: object = {}) => ({
  name: "click",
  entryType: "event",
  interactionId: 7,
  startTime: 1000,
  processingStart: 1010,
  processingEnd: 1060,
  duration: 240,
  target,
  ...extra,
});

afterEach(() => {
  vi.unstubAllGlobals();
  window.localStorage.clear();
  window.history.replaceState(null, "", "/");
  document.body.replaceChildren();
});

describe("Medidor de interações", () => {
  it("Fica desligado no uso normal; liga com ?debug=1 ou a preferência dev.inp", () => {
    expect(inpMeterEnabled()).toBe(false);
    window.history.replaceState(null, "", "/?debug=1");
    expect(inpMeterEnabled()).toBe(true);
    window.history.replaceState(null, "", "/");
    window.localStorage.setItem("dbcheckup.ui.dev.inp", "1");
    expect(inpMeterEnabled()).toBe(true);
  });

  it("Divide a interação em espera, handler e pintura", () => {
    expect(splitEntry(slowClick(null) as never)).toEqual({ name: "click", duration: 240, inputDelay: 10, processing: 50, presentation: 180 });
  });

  it("Registra no console só a interação acima do limiar, uma vez por interação, com o alvo e o script", () => {
    const fake = fakeObserver(["event", "long-animation-frame"]);
    const log = vi.fn<(m: string, d: SlowInteraction) => void>();
    const stop = startInpMeter(log);
    const grid = document.createElement("div");
    grid.dataset.grid = "inventory-tables";
    const button = document.createElement("button");
    button.textContent = "Total";
    grid.append(button);
    document.body.append(grid);

    fake.emit("long-animation-frame", [{ startTime: 990, duration: 260, scripts: [{ sourceFunctionName: "toggleSort", duration: 45, sourceURL: "app.js" }] }]);
    fake.emit("event", [
      slowClick(button),
      slowClick(button, { name: "pointerup" }), // mesma interação: não repete
      slowClick(button, { interactionId: 8, duration: 120 }), // abaixo do limiar
      slowClick(button, { interactionId: 0 }), // sem interação (ex.: mousemove)
    ]);

    expect(log).toHaveBeenCalledTimes(1);
    const [message, detail] = log.mock.calls[0] ?? [];
    expect(message).toContain("[INP] click");
    expect(message).toContain("240 ms");
    expect(detail?.target).toBe('button in [data-grid=inventory-tables] "Total"');
    expect(detail?.scripts).toEqual(["toggleSort 45ms app.js"]);

    stop();
    expect(fake.disconnected.sort()).toEqual(["event", "long-animation-frame"]);
  });

  it("Sem suporte à Event Timing API, não liga nada", () => {
    const fake = fakeObserver([]);
    const stop = startInpMeter(vi.fn());
    expect(fake.callbacks.size).toBe(0);
    stop();
  });

  it("O alvo diz a tela sem copiar o conteúdo da linha", () => {
    const table = document.createElement("table");
    table.dataset.grid = "clients";
    table.innerHTML = "<tbody><tr><td>senha123</td></tr></tbody>";
    document.body.append(table);
    expect(describeTarget(table.querySelector("td"))).toBe("tr in [data-grid=clients]");
    expect(describeTarget(null)).toBe("?");
  });
});
