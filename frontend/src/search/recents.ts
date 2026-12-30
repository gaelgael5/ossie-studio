import { useEffect, useMemo, useState, useSyncExternalStore } from 'react'
import { useLocation } from 'react-router'
import type { TFunction } from 'i18next'
import { useSession } from '../hooks'
import {
  parseRecents,
  rawRecents,
  recentsAvailable,
  rememberOpened,
  rememberRecent,
  subscribeRecents,
  type RecentItem,
} from './globalSearch'

// Les derniers éléments ouverts, côté React : l'accueil les lit, chaque fiche y range
// l'élément qu'elle montre. Une seule liste, celle de la recherche globale.

/** L'adresse mail sous laquelle les récents sont rangés ; undefined tant qu'elle n'est pas lue. */
function usePerson(): string | undefined {
  const session = useSession()
  return session.data?.authenticated ? session.data.user?.email : undefined
}

/** Les derniers éléments ouverts dans cet espace, le plus récent d'abord, tenus à jour ;
 * null : le navigateur ne les garde pas (stockage refusé), ou la personne n'est pas connue. */
export function useRecents(spaceId: string): RecentItem[] | null {
  const person = usePerson()
  const [available] = useState(recentsAvailable)
  const raw = useSyncExternalStore(subscribeRecents, () => rawRecents(person, spaceId))
  const items = useMemo(() => parseRecents(raw), [raw])
  return available && person ? items : null
}

/** Remet en tête un élément choisi dans la liste, comme le fait la fenêtre de recherche. */
export function useRememberRecent(spaceId: string): (item: RecentItem) => void {
  const person = usePerson()
  return (item) => rememberRecent(person, spaceId, item)
}

/** « Type · contexte » d'un élément ouvert, comme la fenêtre de recherche le montre. */
export function recentMeta(t: TFunction, item: RecentItem): string {
  const type = item.kind === 'page' ? t('gsType.page') : t(`gsType.${item.documentType}`, { defaultValue: item.documentType ?? '' })
  return [type, item.context].filter(Boolean).join(' · ')
}

export interface OpenedDocument {
  /** Le type tel que la recherche le nomme (`gsType`). */
  documentType: string
  name: string
  /** L'adresse de la fiche, la même que celle d'un résultat de recherche : c'est par elle
   * qu'un élément ne figure qu'une fois dans la liste. */
  url: string
  /** Ce qui le contient ou le classe (le type d'un objet), comme dans la recherche. */
  context?: string
}

/** Range l'élément montré par une fiche en tête des derniers éléments ouverts, quel que soit
 * le chemin qui y a mené. `null` tant que la fiche n'est pas lue : un élément introuvable ou
 * refusé n'a pas été ouvert. */
export function useOpenedDocument(spaceId: string | null, opened: OpenedDocument | null): void {
  const person = usePerson()
  const { pathname, search } = useLocation()
  // Un lien peut porter son espace (`?espace=`) : il s'applique juste après l'ouverture. D'ici
  // là, l'espace regardé est encore l'ancien.
  const moving = new URLSearchParams(search).has('espace')
  const address = `${pathname}${search}`
  const { documentType, name, url, context } = opened ?? {}
  useEffect(() => {
    if (!spaceId || !person || !documentType || !name || !url || moving) return
    rememberOpened(person, spaceId, { kind: 'document', name, url, documentType, context }, address)
    // L'adresse n'est lue qu'à l'ouverture : changer d'onglet dans la fiche n'est pas une ouverture.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [person, spaceId, documentType, name, url, context, moving])
}
