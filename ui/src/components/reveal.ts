/**
 * Atualização sem abrir a Inspeção. Quando uma leitura nova chega (atualização automática
 * de Sessões, Bloqueios...), a grade avisa a tela de novo sobre a linha selecionada para a Inspeção
 * mostrar os dados atuais. Isso não pode reabrir o painel que a pessoa fechou: só um clique abre.
 */
let quiet = 0;

/** Roda `fn` sem que a Inspeção se abra sozinha; o conteúdo dela ainda é trocado. */
export function withoutReveal<T>(fn: () => T): T {
  quiet += 1;
  try {
    return fn();
  } finally {
    quiet -= 1;
  }
}

/** A Inspeção pode abrir agora? Falso dentro de `withoutReveal`. */
export function mayReveal(): boolean {
  return quiet === 0;
}
