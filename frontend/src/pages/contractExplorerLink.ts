// L'adresse de « Exploration des contrats » et le paramètre de retour de l'explorateur raw,
// dans un module à part : l'explorateur les lit sans importer la page.

/** Chemin de la page, que l'explorateur raw accepte comme retour (`RETURN_PARAM`). */
export const CONTRACT_EXPLORER_PATH = '/exploration-contrats'

/** Paramètre de l'explorateur raw : la page où ramène « Retour » (Gael, 15/12/2026 : le
 * retour d'un contrat ouvert depuis l'exploration doit y revenir, pas aux vignettes). */
export const RETURN_PARAM = 'retour'

/** Le retour demandé par l'adresse, s'il mène à l'exploration des contrats ; sinon null.
 * Le paramètre vient de l'adresse : il ne doit mener nulle part ailleurs. */
export function contractExplorerReturn(value: string | null): string | null {
  if (!value) return null
  return value === CONTRACT_EXPLORER_PATH || value.startsWith(`${CONTRACT_EXPLORER_PATH}?`) ? value : null
}
