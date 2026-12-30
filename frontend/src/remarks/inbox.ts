import { useEffect } from 'react'
import { useLocation } from 'react-router'
import { useQuery, useQueryClient } from '@tanstack/react-query'
import { api } from '../apiClient'

// « Mes remarques » et l'enveloppe du menu utilisateur (epic « Remarques », ticket 4). Pas
// d'e-mail : l'enveloppe est un indicateur dans l'application.

/** Les lectures de « Mes remarques » ; invalider ce préfixe relit la liste et l'enveloppe. */
export const MY_REMARKS_KEY = ['my-remarks'] as const
const UNREAD_KEY = [...MY_REMARKS_KEY, 'unread'] as const

/** Le nombre de remarques non lues, tous espaces confondus : une seule lecture pour
 * l'enveloppe du bandeau et l'accueil. */
export const unreadRemarksQuery = { queryKey: UNREAD_KEY, queryFn: api.myUnreadRemarks, retry: false }

/** L'enveloppe se relit à intervalle régulier, au retour sur l'onglet du navigateur et à
 * chaque navigation : une remarque adressée par un autre apparaît sans recharger la page. */
export const UNREAD_REFRESH_MS = 60_000

export const MY_REMARKS_PATH = '/mes-remarques'

/** Le nombre de remarques non lues où l'on est tagué ; 0 sans le droit (`enabled`). */
export function useUnreadRemarks(enabled: boolean): number {
  const queryClient = useQueryClient()
  const { pathname } = useLocation()
  const unread = useQuery({
    ...unreadRemarksQuery,
    enabled,
    refetchInterval: enabled ? UNREAD_REFRESH_MS : false,
    refetchOnWindowFocus: true,
  })
  useEffect(() => {
    if (enabled) void queryClient.invalidateQueries({ queryKey: UNREAD_KEY })
  }, [enabled, pathname, queryClient])
  return enabled ? (unread.data?.count ?? 0) : 0
}

/** Ouvrir une remarque la marque lue pour soi, à chaque lecture réussie de sa conversation
 * (`loadedAt` : l'instant de cette lecture, 0 tant qu'il n'y en a pas). Sans effet côté
 * serveur si l'on n'est pas tagué. */
export function useMarkRead(spaceId: string, remarkId: string, loadedAt: number): void {
  const queryClient = useQueryClient()
  useEffect(() => {
    if (!loadedAt) return
    api
      .markRemarkRead(spaceId, remarkId)
      .then(() => queryClient.invalidateQueries({ queryKey: MY_REMARKS_KEY }))
      .catch(() => {
        // La conversation s'affiche quand même ; l'enveloppe se relira plus tard.
      })
  }, [spaceId, remarkId, loadedAt, queryClient])
}
