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
  const [text, setText] = useState('')
  const [error, setError] = useState<unknown>(null)
  // Saisie pas encore enregistrée ; null : le champ suit le serveur.
  const unsaved = useRef<string | null>(null)
  const timer = useRef<number | undefined>(undefined)
  const server = draft?.commit_message
  const hasDraft = (draft?.count ?? 0) > 0

  useEffect(() => {
    if (server !== undefined && unsaved.current === null) setText(server)
  }, [server])

  /** Enregistre la saisie en attente, tout de suite. */
  const flush = useCallback(async () => {
    window.clearTimeout(timer.current)
    const value = unsaved.current
    if (value === null) return
    try {
      const saved = await api.setCommitMessage(spaceId, branchId, value)
      setError(null)
      if (unsaved.current === value) unsaved.current = null
      // Une lecture du brouillon partie avant ce PUT a lu l'ancien commentaire : revenue
      // après, elle vidait le champ, qui suit de nouveau le serveur (ticket 0bea232e). On
      // l'annule avant d'écrire le cache, puis on relit : la pastille de l'en-tête garde
      // des données à jour, et un texte de l'agent écrit depuis arrive quand même.
      const key = ['draft', spaceId, branchId]
      await queryClient.cancelQueries({ queryKey: key, exact: true })
      queryClient.setQueryData<DraftSummary>(key, (old) =>
        old ? { ...old, commit_message: saved.commit_message } : old,
      )
      void queryClient.invalidateQueries({ queryKey: key, exact: true })
    } catch (err) {
      // Le texte reste dans le champ ; la frappe suivante réessaie.
      setError(err)
    }
  }, [spaceId, branchId, queryClient])

  // Quitter la page (ou changer de branche) n'emporte pas la dernière frappe.
  useEffect(() => {
    return () => {
      void flush()
    }
  }, [flush])

  const change = (value: string) => {
    setText(value)
    if (!hasDraft) return
    unsaved.current = value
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
    setText('')
  }

  return { text, error, change, flush, hold, reset, max: draft?.limits?.commit_message }
}
