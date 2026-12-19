import { t } from "../i18n";
import { el } from "./dom";

/** Tamanho da senha gerada. */
export const GENERATED_LENGTH = 20;

const CLASSES = ["ABCDEFGHJKLMNPQRSTUVWXYZ", "abcdefghijkmnopqrstuvwxyz", "23456789", "!#$%&*+-=?@^_"];

function randomBelow(limit: number): number {
  // sorteio sem viés: descarta os valores que sobram da divisão
  const max = Math.floor(0x100000000 / limit) * limit;
  const buffer = new Uint32Array(1);
  do {
    crypto.getRandomValues(buffer);
  } while ((buffer[0] as number) >= max);
  return (buffer[0] as number) % limit;
}

/** Senha aleatória (crypto), com ao menos um caractere de cada classe. */
export function generatePassword(length: number = GENERATED_LENGTH): string {
  const all = CLASSES.join("");
  const chars = CLASSES.map((set) => set[randomBelow(set.length)] as string);
  while (chars.length < length) chars.push(all[randomBelow(all.length)] as string);
  for (let i = chars.length - 1; i > 0; i--) {
    const j = randomBelow(i + 1);
    [chars[i], chars[j]] = [chars[j] as string, chars[i] as string];
  }
  return chars.join("");
}

export interface SecretField {
  root: HTMLElement;
  /** O valor digitado ou gerado (só existe na memória da tela). */
  value: () => string;
  /** Apaga o valor da memória da tela. */
  clear: () => void;
}

/**
 * Campo de senha: mostrar/ocultar e Gerar senha (aleatória, 20 caracteres). A senha
 * gerada aparece uma única vez, com Copiar; depois de ocultada ela não volta a ser mostrada.
 */
export function createSecretField(label?: string): SecretField {
  const input = el("input", "field-input secret-input");
  input.type = "password";
  input.autocomplete = "new-password";
  input.spellcheck = false;
  input.setAttribute("aria-label", label ?? t("interventions.secret.label"));
  const toggle = el("button", "btn", t("interventions.secret.show"));
  toggle.type = "button";
  toggle.dataset.action = "secret-toggle";
  const generate = el("button", "btn", t("interventions.secret.generate"));
  generate.type = "button";
  generate.dataset.action = "secret-generate";
  const copy = el("button", "btn", t("interventions.secret.copy"));
  copy.type = "button";
  copy.dataset.action = "secret-copy";
  const note = el("p", "secret-note muted");
  const status = el("p", "secret-status muted");
  status.setAttribute("aria-live", "polite");
  copy.hidden = true;
  let generated = false;

  const setShown = (shown: boolean): void => {
    input.type = shown ? "text" : "password";
    toggle.textContent = t(shown ? "interventions.secret.hide" : "interventions.secret.show");
  };
  const lockGenerated = (): void => {
    // a senha gerada só é mostrada uma vez: depois de ocultar, não dá para ver de novo
    generated = false;
    toggle.disabled = true;
    copy.hidden = true;
    note.textContent = t("interventions.secret.hiddenOnce");
  };
  toggle.addEventListener("click", () => {
    const hiding = input.type === "text";
    setShown(!hiding);
    if (hiding && generated) lockGenerated();
  });
  input.addEventListener("input", () => {
    // o usuário passou a digitar a própria senha: volta ao uso normal
    generated = false;
    toggle.disabled = false;
    copy.hidden = true;
    note.textContent = "";
    status.textContent = "";
  });
  generate.addEventListener("click", () => {
    input.value = generatePassword();
    generated = true;
    toggle.disabled = false;
    setShown(true);
    copy.hidden = false;
    status.textContent = "";
    note.textContent = t("interventions.secret.once");
  });
  copy.addEventListener("click", async () => {
    try {
      await navigator.clipboard.writeText(input.value);
      status.textContent = t("interventions.secret.copied");
    } catch {
      input.select();
      status.textContent = t("interventions.secret.copyFailed");
    }
  });

  const root = el(
    "div",
    "secret-field",
    el("div", "secret-row", input, toggle, generate, copy),
    note,
    status,
  );
  return {
    root,
    value: () => input.value,
    clear: () => {
      input.value = "";
      generated = false;
      setShown(false);
      note.textContent = "";
      status.textContent = "";
      copy.hidden = true;
    },
  };
}
