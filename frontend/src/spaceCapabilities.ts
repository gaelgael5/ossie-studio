import { useQuery } from '@tanstack/react-query'
import { ADMIN_ONLY, api, currentSpaceId, type SessionState } from './apiClient'
import { useSession } from './hooks'

// Capacités de la personne DANS l'espace regardé (ticket 86c29891). `sessionCapabilities`
// rend l'union des capacités gagnées sur tous les espaces : bonne pour le menu et le
// routage (ouvrir une page, puis y changer d'espace), fausse pour un bouton d'écriture.
// Une personne contributrice sur A et lectrice sur B voyait dans B des boutons que le
// serveur refusait (403). Tout écran d'un espace qui décide d'un bouton ou d'un mode
// d'édition passe par ce hook. Le serveur reste juge : l'écran ne fait que montrer.

/** Clé de la lecture `/api/spaces/{id}/me`, partagée avec la fiche de l'espace : une
 * invalidation (droits de l'espace, équipes, profils) rafraîchit tous les écrans. */
export const SPACE_ME_KEY = 'space-me'

/** Les capacités qui valent partout : celles de la session SANS `space_capabilities`
 * (l'union par espace), plus la marque admin. Pour une capacité globale lue dans un écran
 * d'un espace (`parsing:manage`, `settings:write`…), qui n'est pas dans `/me`. */
export function globalCapabilities(session: SessionState | undefined): string[] {
  return [...(session?.capabilities ?? []), ...(session?.is_admin ? [ADMIN_ONLY] : [])]
}

export interface SpaceCapabilities {
  /** L'espace retenu : celui de la page, sinon celui de l'en-tête ; null : aucun. */
  spaceId: string | null
  /** `/me` a répondu. Faux pendant le chargement, en échec, ou sans espace. */
  ready: boolean
  /** `/me` (ou la session) est encore attendu ; faux une fois lu ou en échec, et sans espace. */
  pending: boolean
  /** Globales ∪ `/me` ; VIDE tant que `ready` est faux (jamais l'union, ticket 86c29891). */
  caps: string[]
  can: (capability: string) => boolean
}

/** Les capacités de la personne dans un espace. L'appelant passe l'espace de la page
 * (paramètre d'URL, prop) ou, à défaut, celui de `useWorkspace()`. Sans argument : l'espace
 * de l'en-tête, celui où écrivent les appels « /api/governance/… » (écrans de gouvernance
 * qui n'ont pas l'espace en main). `null` ou « » : aucun espace, rien n'est permis. Tant
 * que `/me` n'a pas répondu (ou s'il échoue), rien n'est permis non plus : un bouton
 * d'écriture reste masqué plutôt que d'apparaître puis disparaître, ou de finir sur un 403.
 *
 * Le contexte d'espace de travail n'est volontairement pas lu ici : beaucoup de tests
 * remplacent `./workspace` par un double qui n'expose que `useWorkspace`. */
export function useSpaceCapabilities(pageSpaceId?: string | null): SpaceCapabilities {
  const spaceId = (pageSpaceId === undefined ? currentSpaceId() : pageSpaceId) || null
  const session = useSession()
  const me = useQuery({
    queryKey: [SPACE_ME_KEY, spaceId],
    queryFn: () => api.mySpaceCapabilities(spaceId as string),
    enabled: Boolean(spaceId),
  })
  // Les globales seules ne suffisent pas à ouvrir un bouton : il faut aussi la réponse de
  // l'espace (critère 3 du ticket). La marque admin de la session donne tout, mais `/me`
  // la reflète déjà (`load_capabilities` d'un administrateur rend toutes les capacités).
  const ready = Boolean(spaceId) && me.isSuccess && session.data !== undefined
  const caps = ready ? [...globalCapabilities(session.data), ...(me.data?.capabilities ?? [])] : []
  const pending = Boolean(spaceId) && (me.isPending || (session.data === undefined && !session.isError))
  return { spaceId, ready, pending, caps, can: (capability) => caps.includes(capability) }
}
