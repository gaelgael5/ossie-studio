import { useQuery } from '@tanstack/react-query'
import type { TFunction } from 'i18next'
import { api } from './apiClient'
import type { KindRightsState } from './apiClient'
import { useSpaceCapabilities } from './spaceCapabilities'

// Droits par genre côté écran (ticket e33f145d), l'équivalent de `authz/kind_rights.py` :
// une clé `<genre>:<type>` (`cartographie-objet:application`) et une action. L'écran ne fait
// que montrer, griser ou masquer : le serveur contrôle chaque écriture.
// Générique par genre (le ticket 6aee9bd6 y ajoute dataset, domaine, diagrammes…) : rien
// ici n'est propre à la cartographie hors `cartoKind` et le repli ci-dessous.

export const VIEW = 'view'
export const CREATE = 'create'
export const UPDATE = 'update'
export const DELETE = 'delete'
// Relire / valider, gérer les règles : propres aux assets (ticket 6aee9bd6).
export const REVIEW = 'review'
export const RULES = 'rules'
export const CARTO_OBJECT = 'cartographie-objet'
export const CARTO_RELATION = 'cartographie-relation'
// Genres du ticket 6aee9bd6 : domaine, dataset et asset se règlent d'un bloc (la clé est le
// genre), les diagrammes par type (`diagramme:bpmn`).
export const DIAGRAM = 'diagramme'
export const DOMAIN = 'domaine'
export const DATASET = 'dataset'
export const ASSET = 'asset'
// Les types de diagramme que l'écran sait ouvrir ; la grille des profils, elle, lit la liste
// du serveur (registre `authz/diagram_types.py`) et n'a besoin d'aucun de ces noms.
export const DIAGRAM_ARCHIMATE = 'archimate'
export const DIAGRAM_BPMN = 'bpmn'
export const DIAGRAM_DMN = 'dmn'
export const DIAGRAM_SEQUENCE = 'sequence'
export const DIAGRAM_CLASSES = 'classes'

/** La clé d'un type de la cartographie : objet ou relation. */
export function cartoKind(typeSlug: string, isRelation: boolean): string {
  return `${isRelation ? CARTO_RELATION : CARTO_OBJECT}:${typeSlug}`
}

/** La clé d'un type de diagramme. */
export function diagramKind(typeSlug: string): string {
  return `${DIAGRAM}:${typeSlug}`
}

export function genreOf(kind: string): string {
  return kind.split(':', 1)[0]
}

// Le repli quand l'état du serveur est illisible (échec de `/kind-rights`) : les capacités
// de la personne DANS l'espace (`/me`), jamais l'union de tous les espaces (ticket
// 86c29891). Tant que `/kind-rights` n'a pas répondu, rien n'est permis : un geste ne
// s'affiche pas pour disparaître ensuite. Copie volontaire de `GENRES[*].fallback` côté
// serveur, limitée à ce cas : dès la réponse, `defaults` fait foi.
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
  [DIAGRAM]: writesBy('cartographie:write'),
  [DOMAIN]: writesBy('curation:write'),
  [DATASET]: writesBy('curation:write'),
  [ASSET]: { ...writesBy('curation:write'), [REVIEW]: 'curation:review', [RULES]: 'curation:rules' },
}
// Un type qui ne suit pas le repli de son genre (`Genre.type_fallback` côté serveur).
const SESSION_TYPE_FALLBACK: Record<string, Record<string, string>> = {
  [diagramKind(DIAGRAM_CLASSES)]: writesBy('curation:write'),
}

function writesBy(capability: string): Record<string, string> {
  return { [CREATE]: capability, [UPDATE]: capability, [DELETE]: capability }
}

/** La règle du serveur : `kinds[clé] ?? type_defaults[clé] ?? defaults[genre]`. */
export function kindAllows(state: KindRightsState, kind: string, action: string): boolean {
  const actions = state.kinds[kind] ?? state.type_defaults?.[kind] ?? state.defaults[genreOf(kind)] ?? []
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
  const space = useSpaceCapabilities(spaceId || null)
  const rights = useQuery({
    queryKey: ['kind-rights', spaceId],
    queryFn: () => api.getKindRights(spaceId),
    enabled: Boolean(spaceId),
    staleTime: 30_000,
  })
  const state = isState(rights.data) ? rights.data : null
  // Sans espace, en chargement : rien. En échec (ou réponse illisible) : le repli sur les
  // capacités de l'espace, vides tant que `/me` n'a pas répondu.
  const fallback = Boolean(spaceId) && (rights.isError || (rights.isSuccess && !state))
  return (kind, action) => {
    if (state) return kindAllows(state, kind, action)
    if (!fallback) return false
    const capability = (SESSION_TYPE_FALLBACK[kind] ?? SESSION_FALLBACK[genreOf(kind)])?.[action]
    return capability !== undefined && space.can(capability)
  }
}

/** L'état du serveur est-il lu (ou en échec, le repli sur l'espace faisant alors foi) ? Pour un
 * éditeur qui fixe sa lecture seule au montage (ticket 6aee9bd6) : sans l'attendre, il serait
 * monté sans droits puis ne suivrait pas le réglage de l'équipe. Même requête que
 * `useKindRights` (même clé, une seule lecture). */
export function useKindRightsReady(spaceId: string): boolean {
  const rights = useQuery({
    queryKey: ['kind-rights', spaceId],
    queryFn: () => api.getKindRights(spaceId),
    enabled: Boolean(spaceId),
    staleTime: 30_000,
  })
  // En échec, le repli lit `/me` : l'attendre aussi, sinon l'éditeur se fixerait en lecture
  // seule avant que les capacités de l'espace ne soient connues.
  const space = useSpaceCapabilities(spaceId || null)
  return !spaceId || (!rights.isPending && !(rights.isError && space.pending))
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
