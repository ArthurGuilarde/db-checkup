/**
 * Aviso discreto no topo de uma tela ou aba que abre com menos do que tem: o recurso está
 * `partial` para o usuário do banco. Diz o que fica de fora e o que falta. Some sozinho quando o
 * relatório muda e o recurso passa a completo.
 */
import { bind, t } from "../i18n";
import { el } from "./dom";
import { partialInfo, watchPrivileges } from "./privileges";

export function createPrivilegeNotice(connection: () => number | null, featureId: string): HTMLElement {
  const root = el("div", "priv-notice");
  root.setAttribute("role", "note");
  root.dataset.feature = featureId;
  const paint = (): void => {
    const info = partialInfo(connection(), featureId);
    root.hidden = info === null;
    if (!info) {
      root.replaceChildren();
      return;
    }
    root.replaceChildren(
      el("strong", "priv-notice-title", `${t("privileges.partialTitle")}. `),
      t("privileges.partialBody", { note: info.note, missing: info.missing }).trim(),
    );
  };
  watchPrivileges(root, paint);
  bind(root, paint);
  return root;
}
