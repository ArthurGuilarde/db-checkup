import type { pt } from "./pt";

type Widen<T> = { [K in keyof T]: T[K] extends string ? string : Widen<T[K]> };

/** Formato dos textos: o mesmo de pt.ts, com valores string. */
export type Messages = Widen<typeof pt>;

type Join<P extends string, K extends string> = P extends "" ? K : `${P}.${K}`;
type Paths<T, P extends string = ""> = {
  [K in keyof T & string]: T[K] extends string ? Join<P, K> : Paths<T[K], Join<P, K>>;
}[keyof T & string];

/** Chave de texto, ex.: "nav.connections". */
export type MessageKey = Paths<Messages>;

export type Language = "pt" | "en";
export const LANGUAGES: readonly Language[] = ["pt", "en"];
/** Nome de cada idioma no próprio idioma (não muda com a tradução). */
export const LANGUAGE_NAMES: Record<Language, string> = { pt: "Português", en: "English" };
