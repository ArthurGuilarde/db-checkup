import { FileUp, Package } from "lucide";
import type { BridgeClient, BridgeError } from "../bridge/client";
import type { RulesPackageInfo, RulesStatus } from "../bridge/commands";
import { el } from "../components/dom";
import { icon } from "../components/icons";
import { fillTemplate, techName } from "../components/tech";
import { showToast } from "../components/toast";
import { bind, bindText, t, type MessageKey } from "../i18n";

/** Bytes do arquivo em base64: o SHA-256 no Python bate com o publicado no site. */
export async function fileToBase64(file: Blob): Promise<string> {
  const bytes = new Uint8Array(await file.arrayBuffer());
  let binary = "";
  const chunk = 0x8000;
  for (let i = 0; i < bytes.length; i += chunk) {
    binary += String.fromCharCode(...bytes.subarray(i, i + chunk));
  }
  return btoa(binary);
}

export interface RulesPackagePanel {
  root: HTMLElement;
  refresh(): Promise<void>;
  importFile(file: Blob): Promise<boolean>;
}

function packageLine(info: RulesPackageInfo): HTMLElement {
  const line = el("p", "rules-package-line");
  bind(line, (node) => {
    const source = t(info.source === "imported" ? "rulesPackage.sourceImported" : "rulesPackage.sourceBuiltin");
    node.replaceChildren(
      fillTemplate(t("rulesPackage.inUse"), {
        version: techName(info.version),
        date: document.createTextNode(info.released_at),
        source: document.createTextNode(source),
        rules: document.createTextNode(String(info.rule_count)),
      }),
    );
  });
  return line;
}

function importError(target: HTMLElement, error: BridgeError): void {
  target.hidden = false;
  target.className = "conn-status conn-status-error";
  const errors = Array.isArray(error.details?.errors) ? (error.details.errors as string[]) : [];
  const offered = typeof error.details?.offered === "string" ? error.details.offered : "";
  const current = typeof error.details?.current === "string" ? error.details.current : "";
  bind(target, (node) => {
    const known = ["invalid_rules_package", "rules_package_not_newer", "read_failed"].includes(error.code);
    const text = known ? t(`rulesPackage.error.${error.code}` as MessageKey) : error.message;
    const children: Node[] = [
      el("p", undefined, fillTemplate(text, { offered: techName(offered), current: techName(current) })),
    ];
    if (errors.length) {
      children.push(
        el(
          "ul",
          "rules-package-errors",
          ...errors.slice(0, 5).map((e) => el("li", undefined, techName(e))),
        ),
      );
    }
    node.replaceChildren(...children);
  });
}

/** Pacote de regras em uso (versão e data) e importação do update baixado do site. */
export function createRulesPackagePanel(client: BridgeClient): RulesPackagePanel {
  const body = el("div", "rules-package-body");
  const status = el("div", "conn-status");
  status.setAttribute("role", "status");
  status.hidden = true;
  const input = el("input");
  input.type = "file";
  input.accept = ".json,application/json";
  input.hidden = true;
  const importButton = el("button", "btn", icon(FileUp), bindText(el("span"), "rulesPackage.import"));
  importButton.type = "button";
  importButton.dataset.action = "import-rules";
  importButton.addEventListener("click", () => input.click());
  input.addEventListener("change", () => {
    const file = input.files?.[0];
    input.value = "";
    if (file) void panel.importFile(file);
  });

  const root = el(
    "section",
    "rules-package",
    el(
      "header",
      "rules-package-header",
      el("span", "rules-package-icon", icon(Package)),
      bindText(el("h3"), "rulesPackage.title"),
      el("span", "spacer"),
      importButton,
      input,
    ),
    body,
    bindText(el("p", "field-hint-muted"), "rulesPackage.hint"),
    status,
  );

  function render(result: RulesStatus): void {
    const parts: HTMLElement[] = [];
    if (result.active) {
      parts.push(packageLine(result.active));
      if (result.active.sha256) {
        parts.push(
          el("p", "rules-package-hash", bindText(el("span", "muted"), "rulesPackage.sha256"), " ", techName(result.active.sha256)),
        );
      }
    } else {
      parts.push(bindText(el("p", "rules-warning"), "rulesPackage.none"));
    }
    for (const problem of result.errors) {
      const key = problem.source === "imported" ? "rulesPackage.importedRefused" : "rulesPackage.builtinRefused";
      parts.push(
        el(
          "div",
          "rules-warning rules-package-problem",
          bindText(el("p"), key as MessageKey),
          ...problem.errors.slice(0, 3).map((e) => el("p", "conn-tech", techName(e))),
        ),
      );
    }
    body.replaceChildren(...parts);
  }

  const panel: RulesPackagePanel = {
    root,
    async refresh() {
      const res = await client.call("rules.status");
      if (res.ok) render(res.result);
    },
    async importFile(file) {
      status.hidden = true;
      importButton.disabled = true;
      let content: string;
      try {
        content = await fileToBase64(file);
      } catch {
        importButton.disabled = false;
        importError(status, { code: "read_failed", message: t("rulesPackage.error.read_failed") });
        return false;
      }
      const res = await client.call("rules.import", { content_base64: content });
      importButton.disabled = false;
      if (!res.ok) {
        importError(status, res.error);
        return false;
      }
      render(res.result);
      const version = res.result.active?.version ?? "";
      showToast(t("rulesPackage.imported", { version }), { kind: "success" });
      return true;
    },
  };
  return panel;
}
