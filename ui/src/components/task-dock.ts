import { CircleAlert, CircleCheck, Maximize2, Square, X } from "lucide";
import { bind, bindAttr, getLanguage, t } from "../i18n";
import { el } from "./dom";
import { icon } from "./icons";

/**
 * Bandeja de ações minimizadas: toda janela de "executando" pode ser minimizada para
 * esta bandeja, no canto de baixo da tela. Cada item mostra o indicador girando, o nome da ação,
 * o andamento (quando há) e o tempo; clicar em Abrir devolve a janela. Quando a ação termina
 * minimizada, o item vira "Concluído" ou "Falhou" e o resultado só abre quando o usuário pede.
 *
 * A bandeja se monta sozinha no `document.body` na primeira ação minimizada e some quando fica
 * vazia: as telas não precisam saber dela.
 */

export type DockStatus = "running" | "done" | "failed" | "stopped";

export interface DockOptions {
  /** Botão Parar enquanto roda; false = o pedido não foi aceito e o botão volta. */
  stop?: () => Promise<boolean>;
  /** Abrir não tira o item da bandeja: a ação não tem uma janela para onde voltar. */
  keepOnRestore?: boolean;
  /** O usuário tirou da lista um item terminado (ou pediu o resultado dele). */
  onDismiss?: () => void;
}

export interface DockItemState {
  title: string;
  /** Andamento já traduzido (ex.: "Passo 2 de 5"); vazio quando não há. */
  detail: string;
  /** 0 a 100 quando o andamento é conhecido; null mostra só o indicador girando. */
  percent: number | null;
  startedAt: number;
}

export interface DockItem {
  /** Troca o andamento mostrado. */
  update(state: Partial<DockItemState>): void;
  /** A ação terminou minimizada: o item fica até o usuário abrir o resultado ou fechar. */
  finish(status: Exclude<DockStatus, "running">, openResult?: () => void): void;
  /** Tira o item da bandeja. */
  remove(): void;
}

const DOCK_ID = "task-dock";
/** Evento disparado quando a bandeja muda de tamanho (os avisos se empilham acima dela). */
export const DOCK_RESIZE_EVENT = "task-dock-resize";

function dock(): HTMLElement {
  let node = document.getElementById(DOCK_ID);
  if (!node) {
    node = el("div", "task-dock");
    node.id = DOCK_ID;
    node.setAttribute("role", "region");
    bindAttr(node, "aria-label", "taskDock.region");
    document.body.append(node);
  }
  return node;
}

function changed(): void {
  const node = document.getElementById(DOCK_ID);
  if (node && node.childElementCount === 0) node.remove();
  document.dispatchEvent(new CustomEvent(DOCK_RESIZE_EVENT));
}

/** Altura ocupada pela bandeja no canto (0 sem itens), para os avisos ficarem acima dela. */
export function dockHeight(): number {
  const node = document.getElementById(DOCK_ID);
  return node ? node.getBoundingClientRect().height : 0;
}

/** Quantos itens estão na bandeja agora. */
export function dockCount(): number {
  return document.getElementById(DOCK_ID)?.childElementCount ?? 0;
}

function seconds(ms: number): string {
  return new Intl.NumberFormat(getLanguage(), { maximumFractionDigits: 0 }).format(Math.max(0, ms) / 1000);
}

/**
 * Põe uma ação na bandeja. `restore` devolve a janela da ação (o item sai da bandeja).
 */
export function addToDock(initial: DockItemState, restore: () => void, options: DockOptions = {}): DockItem {
  const state: DockItemState = { ...initial };
  let status: DockStatus = "running";
  let openResult: (() => void) | undefined;

  const spinner = el("span", "progress-spinner");
  spinner.setAttribute("aria-hidden", "true");
  const mark = el("span", "task-dock-mark");
  mark.setAttribute("aria-hidden", "true");
  const title = el("strong", "task-dock-title");
  const detail = el("span", "task-dock-detail muted");
  const fill = el("div", "progress-fill");
  const bar = el("div", "progress-bar task-dock-bar", fill);
  bar.setAttribute("role", "progressbar");
  bar.setAttribute("aria-valuemin", "0");
  bar.setAttribute("aria-valuemax", "100");
  const open = el("button", "btn btn-small task-dock-open");
  open.type = "button";
  open.dataset.action = "task-dock-open";
  const stop = el("button", "btn btn-small btn-danger task-dock-stop");
  stop.type = "button";
  stop.dataset.action = "task-dock-stop";
  let stopping = false;
  const close = el("button", "icon-button task-dock-close", icon(X));
  close.type = "button";
  close.dataset.action = "task-dock-close";
  close.hidden = true;
  const item = el(
    "div",
    "task-dock-item",
    el("div", "task-dock-head", spinner, mark, el("div", "task-dock-text", title, detail)),
    bar,
    el("div", "task-dock-actions", stop, open, close),
  );
  item.dataset.status = status;

  function paint(): void {
    title.textContent = state.title;
    title.title = state.title;
    const time = t("taskDock.elapsed", { time: seconds(performance.now() - state.startedAt) });
    if (status === "running") {
      detail.textContent = state.detail ? `${state.detail} · ${time}` : time;
    } else {
      detail.textContent = t(status === "done" ? "taskDock.done" : status === "stopped" ? "taskDock.stopped" : "taskDock.failed");
    }
    const known = status === "running" && state.percent !== null;
    bar.hidden = !known;
    if (known) {
      fill.style.width = `${state.percent}%`;
      bar.setAttribute("aria-valuenow", String(Math.round(state.percent ?? 0)));
    }
    spinner.hidden = status !== "running";
    mark.hidden = status === "running";
    mark.replaceChildren(icon(status === "failed" ? CircleAlert : status === "stopped" ? Square : CircleCheck));
    stop.replaceChildren(icon(Square), t(stopping ? "taskDock.stopping" : "taskDock.stop"));
    stop.disabled = stopping;
    stop.hidden = status !== "running" || !options.stop;
    open.replaceChildren(icon(Maximize2), status === "running" ? t("taskDock.open") : t("taskDock.result"));
    open.hidden = status !== "running" && !openResult;
    close.hidden = status === "running";
    close.setAttribute("aria-label", t("taskDock.close"));
    close.title = t("taskDock.close");
  }

  let removed = false;
  const timer = setInterval(() => {
    if (status === "running") paint();
  }, 1000);
  function remove(): void {
    if (removed) return;
    removed = true;
    clearInterval(timer);
    item.remove();
    changed();
  }
  open.addEventListener("click", () => {
    if (status === "running") {
      if (!options.keepOnRestore) remove();
      restore();
      return;
    }
    const show = openResult;
    remove();
    show?.();
    options.onDismiss?.();
  });
  stop.addEventListener("click", () => {
    stopping = true;
    paint();
    void options.stop?.().then((accepted) => {
      if (accepted || removed) return;
      stopping = false;
      paint();
    });
  });
  close.addEventListener("click", () => {
    remove();
    options.onDismiss?.();
  });

  bind(item, paint);
  dock().append(item);
  changed();
  return {
    update(change) {
      Object.assign(state, change);
      if (!removed) paint();
    },
    finish(next, result) {
      status = next;
      openResult = result;
      item.dataset.status = next;
      if (!removed) {
        paint();
        changed();
      }
    },
    remove,
  };
}
