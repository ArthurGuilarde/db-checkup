import { t } from "../i18n";

export interface FormattableLimit {
  name: string;
  unit: "ms" | "s" | "count" | string;
  value: number | null;
  raw: string;
  unlimited: boolean;
}

const NUMBER = new Intl.NumberFormat();

/** "30 s", "8 h", "sem limite": o valor de um limite na unidade que mais se lê. */
export function formatLimit(limit: FormattableLimit): string {
  if (limit.value === null) return limit.raw;
  if (limit.unit === "count") {
    return limit.value === 0 && limit.name.startsWith("tcp_keepalives") ? t("server.osDefault") : NUMBER.format(limit.value);
  }
  if (limit.unlimited) return t("server.noLimit");
  if (limit.value === 0 && limit.name.startsWith("tcp_keepalives")) return t("server.osDefault");
  const seconds = limit.unit === "ms" ? limit.value / 1000 : limit.value;
  if (seconds < 1) return `${limit.value} ms`;
  for (const [size, label] of [[86_400, "d"], [3_600, "h"], [60, "min"]] as const) {
    if (seconds >= size && seconds % size === 0) return `${seconds / size} ${label}`;
  }
  return `${Number(seconds.toFixed(3))} s`;
}

/** Limites em que 0 quer dizer "sem limite" (nos demais, 0 não existe ou é outra coisa). */
export const ZERO_IS_NONE = new Set([
  "idle_session_timeout",
  "idle_in_transaction_session_timeout",
  "statement_timeout",
  "lock_timeout",
  "max_execution_time",
]);

/** Valor em texto (como o servidor devolve) formatado para ler; "—" se não existe. */
export function formatLimitText(name: string, unit: string, text: string | null): string {
  if (text === null) return "—";
  const number = /^-?\d+$/.test(text) ? Number(text) : null;
  return formatLimit({ name, unit, value: number, raw: text, unlimited: number === 0 && ZERO_IS_NONE.has(name) });
}
