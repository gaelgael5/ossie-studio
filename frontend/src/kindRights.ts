import { useQuery } from '@tanstack/react-query'
import type { TFunction } from 'i18next'
import { api, sessionCapabilities } from './apiClient'
import type { KindRightsState } from './apiClient'
import { useSession } from './hooks'

// Droits par genre côté écran (ticket e33f145d), l'équivalent de `authz/kind_rights.py` :
// une clé `<genre>:<type>` (`cartographie-objet:application`) et une action. L'écran ne fait
// que montrer, griser ou masquer : le serveur contrôle chaque écriture.
// Générique par genre (le ticket 6aee9bd6 y ajoute dataset, domaine, diagrammes…) : rien
// ici n'est propre à la cartographie hors `cartoKind` et le repli ci-dessous.

export const VIEW = 'view'
export const CREATE = 'create'
export const UPDATE = 'update'
export const DELETE = 'delete'
export const CARTO_OBJECT = 'cartographie-objet'
export const CARTO_RELATION = 'cartographie-relation'

/** La clé d'un type de la cartographie : objet ou relation. */
export function cartoKind(typeSlug: string, isRelation: boolean): string {
  return `${isRelation ? CARTO_RELATION : CARTO_OBJECT}:${typeSlug}`
}

export function genreOf(kind: string): string {
  return kind.split(':', 1)[0]
}

// Le repli tant que l'état du serveur n'est pas lu (ou s'il est illisible) : les capacités
// de la session, comme avant ce ticket. Copie volontaire de `GENRES[*].fallback` côté
// serveur, limitée à cet intervalle : dès la réponse, `defaults` fait foi.
const SESSION_FALLBACK: Record<string, Record<string, string>> = {
  [CARTO_OBJECT]: {
    [VIEW]: 'cartographie:read',
    [CREATE]: 'cartographie:write',
    [UPDATE]: 'cartographie:write',
    [DELETE]: 'cartographie:write',
  },
  [CARTO_RELATION]: {
    [CREATE]: 'cartographie:write',
    [UPDATE]: 'cartographie:write',
    [DELETE]: 'cartographie:write',
  },
}

/** La règle du serveur : `kinds[clé] ?? defaults[genre]`. */
export function kindAllows(state: KindRightsState, kind: string, action: string): boolean {
  const actions = state.kinds[kind] ?? state.defaults[genreOf(kind)] ?? []
  return actions.includes(action)
}

function isState(data: unknown): data is KindRightsState {
  const value = data as Partial<KindRightsState> | undefined
  return Boolean(value && typeof value.defaults === 'object' && typeof value.kinds === 'object')
}

export type KindCan = (kind: string, action: string) => boolean

/** « Peut-on faire `action` sur `kind` dans cet espace ? » Le ticket 11e4a372 s'en sert
 * avec `VIEW` pour refuser une fiche. */
export function useKindRights(spaceId: string): KindCan {
  const session = useSession()
  const rights = useQuery({
    queryKey: ['kind-rights', spaceId],
    queryFn: () => api.getKindRights(spaceId),
    enabled: Boolean(spaceId),
    staleTime: 30_000,
  })
  const caps = sessionCapabilities(session.data)
  const state = isState(rights.data) ? rights.data : null
  return (kind, action) => {
    if (state) return kindAllows(state, kind, action)
    const capability = SESSION_FALLBACK[genreOf(kind)]?.[action]
    return capability !== undefined && caps.includes(capability)
  }
}

/** L'état d'un geste à griser (désactivé, message au survol) plutôt qu'à masquer : dans les
 * diagrammes, Gael (06/12/2026) veut voir le geste interdit. Combine « pas le droit » et
 * « verrouillé » (ticket fb3e6ee5, qui passe son message dans `locked`) : le verrou l'emporte,
 * il dit pourquoi même une personne qui aurait le droit ne peut pas. */
export interface GestureState {
  disabled: boolean
  /** Le message au survol ; null : le geste est permis. */
  reason: string | null
}

export function gestureState(t: TFunction, { allowed, locked }: { allowed: boolean; locked?: string | null }): GestureState {
  if (locked) return { disabled: true, reason: locked }
  if (!allowed) return { disabled: true, reason: t('kindGestureNoRight') }
  return { disabled: false, reason: null }
}
