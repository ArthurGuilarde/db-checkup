/** Tradução dos códigos de mensagem do motor de alteração de tabela. */
import type { DesignMsg } from "../bridge/commands";
import { t, type MessageKey } from "../i18n";
import { formatBytes, formatNumber } from "../screens/tables-indexes";

/** "45 s", "12 min", "3 h 5 min". */
export function formatDuration(seconds: number): string {
  if (seconds < 60) return `${formatNumber(Math.round(seconds))} s`;
  const minutes = Math.floor(seconds / 60);
  if (minutes < 60) return `${formatNumber(minutes)} min`;
  return `${formatNumber(Math.floor(minutes / 60))} h ${formatNumber(minutes % 60)} min`;
}

function param(name: string, value: unknown): string {
  if (typeof value === "number") {
    if (name === "bytes") return formatBytes(value);
    if (name === "seconds") return formatDuration(value);
    return formatNumber(value);
  }
  return Array.isArray(value) ? value.join(", ") : String(value);
}

export function msgText(msg: DesignMsg): string {
  // sem tempo estourado (0 s), o motivo é outro: o app não sabe conferir ou o banco recusou a consulta
  const code = msg.code === "not_checked" && !msg.params?.seconds ? "not_checked_other" : msg.code;
  const key = `erTable.msg.${code}` as MessageKey;
  const params = Object.fromEntries(Object.entries(msg.params ?? {}).map(([name, value]) => [name, param(name, value)]));
  const text = t(key, params);
  return text === key ? t("erTable.msg.unknown", { code: msg.code }) : text;
}
