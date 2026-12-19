import { Settings } from "lucide";
import type { BridgeClient } from "../bridge/client";
import type { ActionsList, ConnectionRecord, HistoryStats, LimitItem, LimitsResult, SamplingSettings } from "../bridge/commands";
import { openDialog } from "../components/dialog";
import { el } from "../components/dom";
import { icon } from "../components/icons";
import type { Layout } from "../components/layout";
import { showToast } from "../components/toast";
import { bind, bindText, getLanguage, t, type MessageKey } from "../i18n";

export interface SettingsScreen {
  /** `connectionId` já escolhe a conexão do histórico; `returnTo` põe o botão Voltar e é chamado ao salvar. */
  show(options?: { connectionId?: number | null; returnTo?: () => void }): Promise<void>;
  /** Escolhe a conexão que recebe os valores (null = global). */
  chooseScope(connectionId: number | null): Promise<void>;
}

const GROUP_ORDER = ["performance", "use", "maintenance", "sessions", "tables", "indexes", "locks"];

/** Bytes legíveis (KB, MB…) no idioma atual. */
export function formatBytes(bytes: number): string {
  const units = ["B", "KB", "MB", "GB"];
  let value = bytes;
  let unit = 0;
  while (value >= 1024 && unit < units.length - 1) {
    value /= 1024;
    unit += 1;
  }
  const number = new Intl.NumberFormat(getLanguage(), { maximumFractionDigits: unit === 0 ? 0 : 1 }).format(value);
  return `${number} ${units[unit]}`;
}

export interface SettingsDeps {
  /** Pede confirmação antes de apagar o histórico (padrão: diálogo). */
  confirm?: (title: string, body: string) => Promise<boolean>;
}

const defaultConfirm = async (title: string, body: string): Promise<boolean> =>
  (await openDialog({ title, body, confirm: "settings.sampling.clearConfirm", cancel: "progress.cancel", danger: true })) === true;

/** Número sem zeros à direita e com separador de milhar do idioma. */
export function formatLimit(value: number): string {
  return new Intl.NumberFormat(getLanguage(), { maximumFractionDigits: 2 }).format(value);
}

function unitLabel(unit: string): string {
  return unit === "days" ? t("settings.unit.days") : unit;
}

function limitRow(
  item: LimitItem,
  scope: number | null,
  onSave: (item: LimitItem, value: number | null) => Promise<void>,
): HTMLElement {
  const lang = getLanguage();
  const input = el("input", "field-input limit-input");
  input.type = "number";
  input.name = `limit-${item.id}`;
  input.min = String(item.min);
  input.max = String(item.max);
  input.step = "any";
  // no escopo de uma conexão, o campo mostra o valor da conexão se existir, senão o efetivo
  const own = scope === null ? item.global_value : item.override_value;
  input.value = String(own ?? item.value);
  const badge = el("span", `limit-source limit-source-${item.source}`, t(`settings.source.${item.source}` as MessageKey));
  const save = el("button", "btn btn-small", t("settings.save"));
  save.type = "button";
  save.dataset.action = "save-limit";
  const restore = el("button", "btn btn-small", t("settings.restore"));
  restore.type = "button";
  restore.dataset.action = "restore-limit";
  restore.disabled = own === null;
  save.addEventListener("click", () => void onSave(item, input.value === "" ? null : Number(input.value)));
  input.addEventListener("keydown", (event) => {
    // O Enter que confirma a composição de um IME não salva
    if (event.key === "Enter" && !event.isComposing) save.click();
  });
  restore.addEventListener("click", () => void onSave(item, null));
  const hint = el(
    "span",
    "muted limit-hint",
    t("settings.defaultIs", { value: formatLimit(item.default), unit: unitLabel(item.unit) }),
    " · ",
    t("settings.range", {
      min: formatLimit(item.min),
      max: formatLimit(item.max),
      unit: unitLabel(item.unit),
    }),
  );
  const row = el(
    "div",
    "limit-row",
    el("div", "limit-text", el("label", "limit-label", item.label[lang]), el("p", "muted", item.explanation[lang]), hint),
    el("div", "limit-control", input, el("span", "limit-unit", unitLabel(item.unit)), badge, save, restore),
  );
  row.dataset.limit = item.id;
  return row;
}

/** Tela Configurações: limites do diagnóstico (global e por conexão) e histórico de clientes. */
export function createSettingsScreen(
  layout: Layout,
  client: BridgeClient,
  connections: () => ConnectionRecord[],
  deps: SettingsDeps = {},
): SettingsScreen {
  const confirm = deps.confirm ?? defaultConfirm;
  let stats: HistoryStats | null = null;
  let compacting = false;
  let scope: number | null = null;
  let data: LimitsResult | null = null;
  let sampling: SamplingSettings | null = null;
  const scopeSelect = el("select", "field-input");
  scopeSelect.name = "limit-scope";
  const list = el("div", "limit-list");
  const samplingBox = el("section", "limit-group");
  let returnTo: (() => void) | undefined;
  // Quantas ações o Histórico de ações mostra e por quantos dias guarda
  let actionsPrefs: ActionsList | null = null;
  const actionsBox = el("section", "limit-group");
  const renderActions = (): void => {
    const prefs = actionsPrefs;
    if (!prefs) {
      actionsBox.replaceChildren();
      return;
    }
    const limit = el("input", "field-input limit-input");
    limit.type = "number";
    limit.name = "actions-limit";
    limit.min = String(prefs.limit_range[0]);
    limit.max = String(prefs.limit_range[1]);
    limit.value = String(prefs.limit);
    const keep = el("input", "field-input limit-input");
    keep.type = "number";
    keep.name = "actions-keep-days";
    keep.min = String(prefs.keep_days_range[0]);
    keep.max = String(prefs.keep_days_range[1]);
    keep.value = String(prefs.keep_days);
    const save = bindText(el("button", "btn btn-primary"), "settings.actions.save");
    save.type = "button";
    save.dataset.action = "save-actions";
    save.addEventListener("click", () => {
      void client.call("actions.set_settings", { limit: Number(limit.value), keep_days: Number(keep.value) }).then((res) => {
        if (!res.ok) {
          showToast(res.error.message, { kind: "error" });
          return;
        }
        actionsPrefs = res.result;
        showToast(t("settings.saved"), { kind: "success" });
      });
    });
    actionsBox.replaceChildren(
      el("h3", undefined, t("settings.actions.title")),
      el("p", "muted", t("settings.actions.intro")),
      el("div", "limit-row", el("label", "limit-label", t("settings.actions.limit")), el("div", "limit-control", limit)),
      el("div", "limit-row", el("label", "limit-label", t("settings.actions.keepDays")), el("div", "limit-control", keep, save)),
    );
  };

  const saveLimit = async (item: LimitItem, value: number | null): Promise<void> => {
    const res = await client.call("limits.set", { id: item.id, value, connection_id: scope });
    if (!res.ok) {
      showToast(res.error.message, { kind: "error" });
      return;
    }
    data = res.result;
    renderList();
    showToast(t(value === null ? "settings.restored" : "settings.saved"), { kind: "success" });
  };

  const renderList = (): void => {
    if (!data || data.limits.length === 0) {
      list.replaceChildren(el("p", "muted", t("settings.noLimits")));
      return;
    }
    const groups = new Map<string, LimitItem[]>();
    for (const item of data.limits) groups.set(item.group, [...(groups.get(item.group) ?? []), item]);
    const ordered = [...groups.keys()].sort((a, b) => GROUP_ORDER.indexOf(a) - GROUP_ORDER.indexOf(b));
    list.replaceChildren(
      ...ordered.map((group) =>
        el(
          "section",
          "limit-group",
          el("h3", undefined, t(`settings.group.${group}` as MessageKey)),
          ...(groups.get(group) ?? []).map((item) => limitRow(item, scope, saveLimit)),
        ),
      ),
    );
  };

  const renderSampling = (): void => {
    if (!sampling) {
      samplingBox.replaceChildren();
      return;
    }
    const interval = el("input", "field-input limit-input");
    interval.type = "number";
    interval.name = "sampling-interval";
    interval.min = String(sampling.interval_range[0]);
    interval.max = String(sampling.interval_range[1]);
    interval.value = String(sampling.interval_seconds);
    const retention = el("input", "field-input limit-input");
    retention.type = "number";
    retention.name = "sampling-retention";
    retention.min = String(sampling.retention_range[0]);
    retention.max = String(sampling.retention_range[1]);
    retention.value = String(sampling.retention_days);
    const save = el("button", "btn btn-small", t("settings.save"));
    save.type = "button";
    save.dataset.action = "save-sampling";
    const maxRows = el("input", "field-input limit-input");
    maxRows.type = "number";
    maxRows.name = "sampling-max-rows";
    maxRows.min = String(sampling.max_rows_range[0]);
    maxRows.max = String(sampling.max_rows_range[1]);
    maxRows.value = String(sampling.max_rows);
    save.addEventListener("click", () => {
      void client
        .call("sampling.set_settings", {
          interval_seconds: Number(interval.value),
          retention_days: Number(retention.value),
          max_rows: Number(maxRows.value),
        })
        .then((res) => {
          if (!res.ok) {
            showToast(res.error.message, { kind: "error" });
            return;
          }
          sampling = res.result;
          showToast(t("settings.saved"), { kind: "success" });
          returnTo?.();
        });
    });
    samplingBox.replaceChildren(
      el("h3", undefined, t("settings.sampling.title")),
      el("p", "muted", t("settings.sampling.intro")),
      el(
        "div",
        "limit-row",
        el("label", "limit-label", t("settings.sampling.interval")),
        el("div", "limit-control", interval),
      ),
      el(
        "div",
        "limit-row",
        el("label", "limit-label", t("settings.sampling.retention")),
        el("div", "limit-control", retention),
      ),
      el(
        "div",
        "limit-row",
        el("div", "limit-text", el("label", "limit-label", t("settings.sampling.maxRows")), el("p", "muted", t("settings.sampling.limitHint"))),
        el("div", "limit-control", maxRows, save),
      ),
      historyView(),
    );
  };

  const clearHistory = async (connectionId: number | null, name: string): Promise<void> => {
    const title = connectionId === null ? t("settings.sampling.clearAllTitle") : t("settings.sampling.clearTitle", { name });
    if (!(await confirm(title, t("settings.sampling.clearBody")))) return;
    const res = await client.call("history.clear", { connection_id: connectionId });
    if (!res.ok) {
      showToast(res.error.message, { kind: "error" });
      return;
    }
    stats = res.result.stats;
    renderSampling();
    showToast(t("settings.sampling.cleared", { count: String(res.result.deleted) }), { kind: "success" });
  };

  const compactHistory = async (): Promise<void> => {
    compacting = true;
    renderSampling();
    const res = await client.call("history.compact");
    compacting = false;
    if (res.ok) {
      stats = res.result.stats;
      const { expired, compacted, trimmed } = res.result;
      showToast(
        t("settings.sampling.compacted", { expired: String(expired), compacted: String(compacted), trimmed: String(trimmed) }),
        { kind: "success" },
      );
    } else {
      showToast(res.error.message, { kind: "error" });
    }
    renderSampling();
  };

  /** Tamanho do histórico, por conexão, com limpar e compactar. */
  const historyView = (): HTMLElement => {
    const box = el("div", "history-size");
    if (!stats) return box;
    const day = (iso: string | null): string => (iso ? iso.slice(0, 16).replace("T", " ") : "—");
    const compact = el("button", "btn btn-small", compacting ? t("settings.sampling.compacting") : t("settings.sampling.compact"));
    compact.type = "button";
    compact.dataset.action = "compact-history";
    compact.disabled = compacting;
    compact.addEventListener("click", () => void compactHistory());
    const clearAll = el("button", "btn btn-small btn-danger", t("settings.sampling.clearAll"));
    clearAll.type = "button";
    clearAll.dataset.action = "clear-history-all";
    clearAll.disabled = stats.rows === 0;
    clearAll.addEventListener("click", () => void clearHistory(null, ""));
    box.append(
      el(
        "p",
        "muted history-total",
        stats.rows === 0
          ? t("settings.sampling.empty")
          : t("settings.sampling.size", {
              size: formatBytes(stats.estimated_bytes),
              rows: formatLimit(stats.rows),
              file: formatBytes(stats.db_bytes),
            }),
      ),
      ...stats.connections.map((c) => {
        const name = stats?.names[String(c.connection_id)] || t("settings.sampling.deletedConnection");
        const clear = el("button", "btn btn-small", t("settings.sampling.clear"));
        clear.type = "button";
        clear.dataset.action = "clear-history";
        clear.dataset.connection = String(c.connection_id);
        clear.addEventListener("click", () => void clearHistory(c.connection_id, name));
        const row = el(
          "div",
          "limit-row history-row",
          el(
            "div",
            "limit-text",
            el("strong", undefined, name),
            el(
              "p",
              "muted",
              t("settings.sampling.perConnection", {
                rows: formatLimit(c.rows),
                size: formatBytes(c.estimated_bytes),
                from: day(c.oldest),
                to: day(c.newest),
              }),
            ),
          ),
          el("div", "limit-control", clear),
        );
        return row;
      }),
      el("div", "limit-control history-actions", compact, clearAll),
    );
    return box;
  };

  const fillScope = (): void => {
    scopeSelect.replaceChildren(
      Object.assign(el("option", undefined, t("settings.scopeGlobal")), { value: "" }),
      ...connections().map((c) => Object.assign(el("option", undefined, c.name), { value: String(c.id) })),
    );
    scopeSelect.value = scope === null ? "" : String(scope);
  };

  const load = async (): Promise<void> => {
    const res = await client.call("limits.list", { connection_id: scope });
    if (!res.ok) {
      data = null;
      list.replaceChildren(el("p", "conn-status conn-status-error", res.error.message));
      return;
    }
    data = res.result;
    renderList();
  };

  scopeSelect.addEventListener("change", () => {
    scope = scopeSelect.value === "" ? null : Number(scopeSelect.value);
    void load();
  });

  const screen: SettingsScreen = {
    async show(options = {}) {
      layout.setActiveNav("settings");
      layout.setPanelContent(null);
      returnTo = options.returnTo;
      if (options.connectionId !== undefined) scope = options.connectionId;
      const header = el(
        "header",
        "conn-detail-header",
        el("span", "conn-detail-icon", icon(Settings)),
        bindText(el("h2"), "settings.title"),
      );
      const scopeField = el(
        "div",
        "field",
        bindText(el("label", "field-label"), "settings.scope"),
        scopeSelect,
        bindText(el("p", "muted"), "settings.scopeHint"),
      );
      const back = options.returnTo
        ? Object.assign(bindText(el("button", "btn btn-small"), "settings.backToClients"), { type: "button" })
        : null;
      if (back) {
        back.dataset.action = "back-to-clients";
        back.addEventListener("click", () => options.returnTo?.());
      }
      const card = el(
        "section",
        "card settings-screen",
        ...(back ? [back] : []),
        header,
        bindText(el("p", "muted"), "settings.intro"),
        scopeField,
        list,
        samplingBox,
        actionsBox,
      );
      layout.main.replaceChildren(card);
      // idioma trocado: refaz os textos que vêm do Python (rótulos dos limites) e os do formulário
      bind(list, () => {
        fillScope();
        renderList();
        renderSampling();
        renderActions();
      });
      const [, samp, hist, acts] = await Promise.all([
        load(),
        client.call("sampling.settings"),
        client.call("history.stats"),
        client.call("actions.list"),
      ]);
      sampling = samp.ok ? samp.result : null;
      stats = hist.ok ? hist.result : null;
      actionsPrefs = acts.ok ? acts.result : null;
      renderSampling();
      renderActions();
      if (options.returnTo && typeof samplingBox.scrollIntoView === "function") samplingBox.scrollIntoView({ block: "start" });
    },
    async chooseScope(connectionId) {
      scope = connectionId;
      fillScope();
      await load();
    },
  };
  return screen;
}
