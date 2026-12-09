import { api } from '../apiClient'
import type { CartoSequenceContent, CartoSequenceDiagramReference } from '../apiClient'
import { withCurrentNames } from './SequenceLinks'

// Les lectures du contenu d'un diagramme (modèle, processus, décision, séquence), en un
// seul endroit : l'écran d'édition de chaque diagramme et sa lecture dans le volet de la
// Documentation (ticket 47ee3580) partagent ainsi la même entrée du cache. Passer de la
// lecture au crayon ne relit pas un contenu différent, et un enregistrement qui invalide
// ces clés rafraîchit les deux.
//
// Aucune ne se relit au retour sur la fenêtre : l'éditeur garde le dessin en cours, on ne
// le recharge pas dans son dos (règle déjà posée par chaque écran d'édition).
// Ces options ne suffisent pas à tenir la règle : une invalidation générale (compagnon,
// changement de vue, fusion) relit une lecture affichée quelles qu'elles soient. L'écran
// d'édition d'un processus, d'une décision ou d'une séquence lit donc par `useEditorContent`
// (ticket 8e1b1bc0), qui ne passe un autre contenu à l'éditeur que s'il n'a rien à perdre.

/** Le modèle hydraté, tel que le composant urban-archimate le reçoit (avant `forEditor`). */
export function cartoModelHydratedQuery(spaceId: string, branchId: string, slug: string) {
  return {
    queryKey: ['carto-model-hydrated', spaceId, branchId, slug],
    queryFn: () => api.getCartoModelHydrated(spaceId, branchId, slug),
    refetchOnWindowFocus: false,
  }
}

/** Le XML d'un processus et ses objets référencés, noms à jour. Sous la clé du processus :
 *  invalider le processus relit aussi son contenu. */
export function cartoProcessContentQuery(spaceId: string, branchId: string, key: string) {
  return {
    queryKey: ['carto-process', spaceId, branchId, key, 'contenu'],
    queryFn: () => api.getCartoProcessContent(spaceId, branchId, key),
    refetchOnWindowFocus: false,
  }
}

/** Le XML d'une décision et ses objets référencés, noms à jour. */
export function cartoDecisionContentQuery(spaceId: string, branchId: string, key: string) {
  return {
    queryKey: ['carto-decision', spaceId, branchId, key, 'contenu'],
    queryFn: () => api.getCartoDecisionContent(spaceId, branchId, key),
    refetchOnWindowFocus: false,
  }
}

/** Le Mermaid et l'annexe d'une séquence. Hors de la clé de la séquence : un rattachement ne
 *  relit pas le contenu ; après un enregistrement, l'écran le relit lui-même, sans recharger
 *  l'éditeur (`useEditorContent`). */
export function cartoSequenceContentQuery(spaceId: string, branchId: string, key: string) {
  return {
    queryKey: ['carto-sequence-contenu', spaceId, branchId, key],
    queryFn: () => api.cartoSequenceContent(spaceId, branchId, key),
    refetchOnWindowFocus: false,
    refetchOnReconnect: false,
  }
}

/** Les références trouvées par le serveur (noms à jour, introuvables) : objets liés au
 *  diagramme et liens des participants et des messages (ticket 481c0dc1). */
export function sequenceServerReferences(content: CartoSequenceContent | undefined): CartoSequenceDiagramReference[] {
  return [...(content?.diagram_references ?? []), ...(content?.item_references ?? [])]
}

/** L'annexe à ouvrir dans l'éditeur, avec les noms à jour des objets (la source du nom est
 *  l'objet Ossie) ; null sans contenu. */
export function sequenceOpening(
  content: CartoSequenceContent | undefined,
  current: CartoSequenceDiagramReference[],
): Record<string, unknown> | null {
  return content ? withCurrentNames(content.extend, current) : null
}
