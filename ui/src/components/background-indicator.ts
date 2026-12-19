import { Radio } from "lucide";
import { bind, bindAttr, t } from "../i18n";
import type { BackgroundTasks } from "./background";
import { el } from "./dom";
import { icon } from "./icons";
import { attachPopover } from "./popover";

export interface BackgroundIndicator {
  root: HTMLElement;
}

/** Indicador discreto do topo: quantas leituras rodam em segundo plano, com a lista e o botão Pausar. */
export function createBackgroundIndicator(tasks: BackgroundTasks): BackgroundIndicator {
  const count = el("span", "bg-count");
  const button = el("button", "icon-button bg-button", icon(Radio), count);
  button.type = "button";
  button.dataset.action = "background-toggle";
  bindAttr(button, "title", "background.hint");
  bindAttr(button, "aria-label", "background.title");
  const popover = el("div", "bg-popover");
  const root = el("div", "bg-indicator", button, popover);
  const panel = attachPopover(button, popover, { align: "end" });
  root.hidden = true;

  const render = (): void => {
    const list = tasks.list();
    root.hidden = list.length === 0;
    count.textContent = String(list.length);
    if (!list.length) panel.close();
    popover.replaceChildren(
      el("strong", "bg-title", t("background.title")),
      ...list.map((task) => {
        const pause = el("button", "btn btn-small", t("background.pause"));
        pause.type = "button";
        pause.dataset.action = "background-pause";
        pause.dataset.key = task.key;
        pause.addEventListener("click", () => task.pause());
        return el(
          "div",
          "bg-item",
          el("span", "bg-item-text", `${task.label} · ${task.connectionName} · ${t("background.every", { seconds: String(task.intervalSeconds) })}`),
          pause,
        );
      }),
      ...(list.length > 1
        ? [
            (() => {
              const all = el("button", "btn btn-small", t("background.pauseAll"));
              all.type = "button";
              all.dataset.action = "background-pause-all";
              all.addEventListener("click", () => tasks.pauseAll());
              return all;
            })(),
          ]
        : []),
    );
  };
  tasks.subscribe(render);
  bind(button, render);
  render();
  return { root };
}
