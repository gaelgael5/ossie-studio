import type { QueryClient } from '@tanstack/react-query'

// Ticket aa63e0f2 : la pastille et « Publier (N) » de l'en-tête lisent `draft` (gardée
// fraîche 30 s, ticket 2daae568 : elle relit tout le brouillon) et la vue « Modifications »
// lit `draftChanges`. Rien d'autre ne les relit : une écriture dans le brouillon qui ne les
// invalide pas laisse le compteur faux jusqu'au retour du focus. Liste explicite par écran
// plutôt qu'une invalidation globale dans `apiClient.ts`, qui changerait tous les écrans
// (question réservée à Gael par le ticket).
const DRAFT_KEYS = ['draft', 'draftChanges']

/** Après une écriture dans le brouillon : relit les lectures nommées (premier élément de
 * leur clé) et le compteur du brouillon. */
export async function refreshAfterDraftWrite(queryClient: QueryClient, keys: string[] = []): Promise<void> {
  await Promise.all([...keys, ...DRAFT_KEYS].map((key) => queryClient.invalidateQueries({ queryKey: [key] })))
}
