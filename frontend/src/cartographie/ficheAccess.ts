import type { MouseEvent } from 'react'
import { useTranslation } from 'react-i18next'
import { showToast } from '../components/Toast'
import { VIEW } from '../kindRights'
import { ApiRequestError } from '../errors'

// Fiche d'un objet refusée sans droit « voir » sur son type (ticket 11e4a372). Gael
// (06/12/2026) : « ce qui est interdit c'est de consulter la fiche, pas de le voir dans une
// liste. À la tentative d'entrée on met un message dans un toast ». L'objet reste donc
// affiché partout ; seul le geste qui ouvre sa fiche est arrêté ici, avant la navigation.
// Le serveur refuse de toute façon (403 `kind_forbidden`) : la fiche elle-même rattrape les
// entrées que ce garde ne couvre pas (lien d'un autre écran, adresse tapée).

/** Ce que l'écran sait de l'objet visé : `viewable`, calculé par le serveur avec la règle
 * du ticket e33f145d (`load_kind_rights(...).allows(..., VIEW)`). Volontairement pas
 * `useKindRights` ici : une relation n'a pas de « voir » propre, elle suit ses extrémités,
 * que l'écran ne connaît pas toujours ; refaire la règle côté écran en ferait une seconde.
 * Absent (serveur d'avant, écran qui ne le transmet pas) : rien n'est arrêté ici, la fiche
 * rattrape le refus du serveur. */
export interface FicheTarget {
  viewable?: boolean
}

/** Une ligne de la liste des objets. */
export function ficheTargetOf(o: { viewable?: boolean }): FicheTarget {
  return { viewable: o.viewable }
}

export function isFicheForbidden(error: unknown): boolean {
  return error instanceof ApiRequestError && error.body.error === 'kind_forbidden' && error.body.error_args?.action === VIEW
}

export function useFicheRefused(): () => void {
  const { t } = useTranslation()
  return () => showToast(t('cartoFicheForbidden'))
}

/** `canOpen(cible)` dit si la fiche s'ouvre ; `guard(cible)` donne le `onClick` d'un lien
 * qui, sans droit, annule la navigation et montre le toast. */
export function useFicheGuard() {
  const refused = useFicheRefused()
  const canOpen = (target: FicheTarget): boolean => target.viewable !== false
  /** Pour un clic qui navigue lui-même : vrai si la navigation peut avoir lieu. */
  const attempt = (target: FicheTarget): boolean => {
    if (canOpen(target)) return true
    refused()
    return false
  }
  const guard = (target: FicheTarget) => (e: MouseEvent) => {
    if (canOpen(target)) return
    e.preventDefault()
    e.stopPropagation()
    refused()
  }
  return { canOpen, attempt, guard }
}
