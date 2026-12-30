import { useCallback, useEffect, useRef, useState } from 'react'
import { useQueryClient } from '@tanstack/react-query'
import { api } from '../apiClient'
import type { DraftSummary } from '../apiClient'

// Commentaire du commit de la page de publication, gardé avec le brouillon. Gael : « une
// primitive mcp pour que l'agent puisse lire et ecrire dans le commentaire du commit ».
// La page et l'agent (get_commit_message / set_commit_message) lisent le même texte :
// - la saisie s'enregistre peu après la dernière frappe, et en quittant la page ;
// - un texte écrit par l'agent arrive avec la relecture du brouillon (fin du tour du
//   compagnon) et remplace le champ, sauf saisie pas encore enregistrée : la personne ne
//   perd jamais ce qu'elle tape.
// Sans brouillon, rien à publier : rien ne s'enregistre.

const SAVE_DELAY_MS = 600

export function useCommitMessage(spaceId: string, branchId: string, draft: DraftSummary | undefined) {
  const queryClient = useQueryClient()
  // Le texte appartient à une branche (ticket E10) : la page reste montée quand seule la
  // branche de l'adresse change, et le texte de la branche quittée ne doit pas y rester.
  // Texte d'une autre branche : le champ montre le commentaire de la branche affichée.
  const owner = `${spaceId}/${branchId}`
  const [typed, setTyped] = useState<{ owner: string; value: string } | null>(null)
  // L'échec d'enregistrement suit aussi sa branche.
  const [failure, setFailure] = useState<{ owner: string; error: unknown } | null>(null)
  // Saisie pas encore enregistrée, avec sa branche ; null : le champ suit le serveur.
  const unsaved = useRef<{ owner: string; value: string } | null>(null)
  const timer = useRef<number | undefined>(undefined)
  const server = draft?.commit_message
  const hasDraft = (draft?.count ?? 0) > 0
  const text = typed?.owner === owner ? typed.value : (server ?? '')
  const error = failure?.owner === owner ? failure.error : null

  useEffect(() => {
    // Retour sur une branche dont l'enregistrement a échoué : sa saisie revient au champ.
    if (unsaved.current?.owner === owner) setTyped(unsaved.current)
    else if (server !== undefined) setTyped({ owner, value: server })
  }, [server, owner])

  /** Enregistre la saisie en attente, tout de suite. */
  const flush = useCallback(async () => {
    window.clearTimeout(timer.current)
    const pending = unsaved.current
    // Une saisie d'une autre branche n'est jamais envoyée à celle-ci : elle est partie
    // avec le `flush` de sa branche, au changement de branche.
    if (pending === null || pending.owner !== owner) return
    try {
      const saved = await api.setCommitMessage(spaceId, branchId, pending.value)
      setFailure(null)
      if (unsaved.current === pending) unsaved.current = null
      // Une lecture du brouillon partie avant ce PUT a lu l'ancien commentaire : revenue
      // après, elle vidait le champ, qui suit de nouveau le serveur (ticket 0bea232e). On
      // l'annule avant d'écrire le cache, puis on relit : « Publier (N) » dans la barre garde
      // des données à jour, et un texte de l'agent écrit depuis arrive quand même.
      const key = ['draft', spaceId, branchId]
      await queryClient.cancelQueries({ queryKey: key, exact: true })
      queryClient.setQueryData<DraftSummary>(key, (old) =>
        old ? { ...old, commit_message: saved.commit_message } : old,
      )
      void queryClient.invalidateQueries({ queryKey: key, exact: true })
    } catch (err) {
      // Le texte reste dans le champ ; la frappe suivante réessaie.
      setFailure({ owner, error: err })
    }
  }, [spaceId, branchId, owner, queryClient])

  // Quitter la page (ou changer de branche) n'emporte pas la dernière frappe.
  useEffect(() => {
    return () => {
      void flush()
    }
  }, [flush])

  const change = (value: string) => {
    setTyped({ owner, value })
    if (!hasDraft) return
    unsaved.current = { owner, value }
    window.clearTimeout(timer.current)
    timer.current = window.setTimeout(() => {
      void flush()
    }, SAVE_DELAY_MS)
  }

  /** Publication en cours : l'enregistrement différé attend (il réécrirait le commentaire
   *  que le serveur vient d'effacer). Après un échec, `flush` reprend la saisie. */
  const hold = () => window.clearTimeout(timer.current)

  /** Publication faite : la publication garde le commentaire, le champ repart à vide. */
  const reset = () => {
    window.clearTimeout(timer.current)
    unsaved.current = null
    setTyped({ owner, value: '' })
  }

  return { text, error, change, flush, hold, reset, max: draft?.limits?.commit_message }
}
