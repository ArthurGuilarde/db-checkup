/**
 * Preferências de aparência lembradas entre execuções.
 * Ficam no armazenamento do WebView (o app abre com private_mode desligado). Sem armazenamento
 * disponível, vale o padrão e nada quebra.
 */
const PREFIX = "dbcheckup.ui.";

export function loadPref(key: string): string | null {
  try {
    return window.localStorage.getItem(PREFIX + key);
  } catch {
    return null;
  }
}

export function savePref(key: string, value: string): void {
  try {
    window.localStorage.setItem(PREFIX + key, value);
  } catch {
    // sem armazenamento: a preferência vale só nesta execução
  }
}
