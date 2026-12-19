/**
 * Medidor de interações lentas. Fica desligado no uso normal; liga com `--debug` (a janela
 * abre com `?debug=1`) ou com a preferência de desenvolvimento `dbcheckup.ui.dev.inp = "1"`.
 *
 * Usa a Event Timing API (entradas `event` com interactionId) e, quando há, a Long Animation Frames
 * API para dizer qual script rodou. Uma interação acima do limiar vira um aviso no console com as
 * três partes do tempo: espera antes do handler, handler e pintura.
 */
import { loadPref } from "./prefs";

export const INP_THRESHOLD_MS = 200;

export interface SlowInteraction {
  name: string;
  target: string;
  duration: number;
  inputDelay: number;
  processing: number;
  presentation: number;
  scripts: string[];
}

type Log = (message: string, detail: SlowInteraction) => void;

/** Nome curto do elemento: tag, id, data-* que identificam a tela e o texto, sem o conteúdo da linha. */
export function describeTarget(node: Node | null | undefined): string {
  if (!(node instanceof Element)) return "?";
  const el = node.closest("button, a, [role], th, tr, input, select, textarea") ?? node;
  const parts = [el.tagName.toLowerCase()];
  if (el.id) parts.push(`#${el.id}`);
  const role = el.getAttribute("role");
  if (role) parts.push(`[role=${role}]`);
  const grid = el.closest("[data-grid]")?.getAttribute("data-grid");
  if (grid) parts.push(`in [data-grid=${grid}]`);
  const label = (el.getAttribute("aria-label") ?? el.textContent ?? "").trim().replace(/\s+/g, " ");
  if (label && el.tagName !== "TR") parts.push(`"${label.slice(0, 40)}"`);
  return parts.join(" ");
}

interface EventEntry extends PerformanceEntry {
  interactionId?: number;
  processingStart: number;
  processingEnd: number;
  target?: Node | null;
}

interface ScriptEntry {
  invoker?: string;
  sourceFunctionName?: string;
  sourceURL?: string;
  duration: number;
}

interface FrameEntry extends PerformanceEntry {
  scripts?: ScriptEntry[];
}

/** Divide uma entrada de evento nas três partes do INP. */
export function splitEntry(entry: EventEntry): Omit<SlowInteraction, "target" | "scripts"> {
  return {
    name: entry.name,
    duration: Math.round(entry.duration),
    inputDelay: Math.round(entry.processingStart - entry.startTime),
    processing: Math.round(entry.processingEnd - entry.processingStart),
    presentation: Math.round(entry.startTime + entry.duration - entry.processingEnd),
  };
}

export function inpMeterEnabled(): boolean {
  try {
    if (new URLSearchParams(window.location.search).get("debug") === "1") return true;
  } catch {
    // sem location: segue para a preferência
  }
  return loadPref("dev.inp") === "1";
}

/**
 * Liga o medidor. Devolve uma função que desliga (os testes usam). Sem PerformanceObserver ou sem
 * suporte a `event`, não faz nada.
 */
export function startInpMeter(log: Log = (m, d) => console.warn(m, d), threshold = INP_THRESHOLD_MS): () => void {
  if (typeof PerformanceObserver === "undefined") return () => undefined;
  const supported = PerformanceObserver.supportedEntryTypes ?? [];
  if (!supported.includes("event")) return () => undefined;

  const frames: FrameEntry[] = [];
  const observers: PerformanceObserver[] = [];

  if (supported.includes("long-animation-frame")) {
    const loaf = new PerformanceObserver((list) => {
      for (const entry of list.getEntries()) frames.push(entry as FrameEntry);
      if (frames.length > 50) frames.splice(0, frames.length - 50);
    });
    loaf.observe({ type: "long-animation-frame", buffered: true });
    observers.push(loaf);
  }

  const seen = new Set<number>();
  const events = new PerformanceObserver((list) => {
    for (const raw of list.getEntries()) {
      const entry = raw as EventEntry;
      const id = entry.interactionId ?? 0;
      if (!id || entry.duration < threshold || seen.has(id)) continue;
      seen.add(id);
      const end = entry.startTime + entry.duration;
      const scripts = frames
        .filter((f) => f.startTime < end && f.startTime + f.duration > entry.startTime)
        .flatMap((f) => f.scripts ?? [])
        .sort((a, b) => b.duration - a.duration)
        .slice(0, 3)
        .map((s) => `${s.sourceFunctionName || s.invoker || "?"} ${Math.round(s.duration)}ms ${s.sourceURL ?? ""}`.trim());
      const detail: SlowInteraction = { ...splitEntry(entry), target: describeTarget(entry.target), scripts };
      log(
        `[INP] ${detail.name} em ${detail.target}: ${detail.duration} ms (espera ${detail.inputDelay}, handler ${detail.processing}, pintura ${detail.presentation})`,
        detail,
      );
    }
  });
  events.observe({ type: "event", durationThreshold: Math.max(16, threshold), buffered: true } as PerformanceObserverInit);
  observers.push(events);

  return () => {
    for (const o of observers) o.disconnect();
  };
}
