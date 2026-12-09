import { useCallback, useEffect, useRef, useState } from 'react'
import type { RefObject } from 'react'
import { useTranslation } from 'react-i18next'
import type { TFunction } from 'i18next'
import type { Schema } from '../propertyGrid/controls'

// Les briques de la grille de propriétés d'une décision (`DecisionInspector`, ticket
// dd4e4967) : les écritures vers le composant urban-dmn et les schémas de choix.

export type Values = Record<string, unknown>

/** Le temps de retenue d'une saisie avant de l'écrire au composant (voir `useWriter`). */
export const WRITE_DELAY = 400

/** Le message d'un refus du composant (`valeur_invalide`, `lecture_seule`…). */
function refusal(t: TFunction, error: unknown): string {
  const code = (error as { code?: unknown } | null)?.code
  const message = error instanceof Error ? error.message : String(error)
  return t('cartoDmnPropsRefused', { message: typeof code === 'string' ? `${code} — ${message}` : message })
}

/** Une liste de choix ; la valeur actuelle reste proposée même absente de la liste (un type
 *  écrit par un autre outil), pour être vue et remplacée. */
export function choice(current: string, values: { value: string; label: string; group?: string }[]): Schema {
  const all = [...values]
  if (current && !all.some((v) => v.value === current)) all.unshift({ value: current, label: current })
  if (all.length === 0) return { type: 'string' }
  const schema: Schema = {
    type: 'string',
    enum: all.map((v) => v.value),
    'x-labels': Object.fromEntries(all.map((v) => [v.value, v.label])),
  }
  const groups = Object.fromEntries(all.filter((v) => v.group).map((v) => [v.value, v.group as string]))
  if (Object.keys(groups).length > 0) schema['x-groups'] = groups
  return schema
}

export function text(values: Values, name: string): string {
  const value = values[name]
  return typeof value === 'string' ? value : ''
}

/** Les champs qui ont changé, en chaînes (une chaîne vide efface la propriété). */
export function changed(names: readonly string[], before: Values, after: Values): Record<string, string> {
  const patch: Record<string, string> = {}
  for (const name of names) if (text(before, name) !== text(after, name)) patch[name] = text(after, name)
  return patch
}

type Patch = Record<string, string>

/** Écrit au composant la saisie retenue de la grille ; `false` si le composant l'a refusée. */
export type GridCommit = () => boolean

/** Les écritures de la grille vers le composant. La grille remonte chaque frappe : le texte
 * est donc retenu `WRITE_DELAY` ms avant d'être écrit (et aussitôt écrit si la grille change
 * d'élément). L'écrire à chaque lettre ferait un pas d'annulation (Ctrl+Z) par lettre et
 * passerait par des valeurs que le composant refuse en cours de saisie (nom vide). Un choix
 * dans une liste, lui, est écrit tout de suite. `commitRef` reçoit de quoi écrire la saisie
 * retenue sur demande (avant un enregistrement). */
export function useWriter(commitRef?: RefObject<GridCommit | null>) {
  const { t } = useTranslation()
  const [error, setError] = useState<string | null>(null)
  // Après un refus, le composant n'a rien écrit : la grille est remontée sur ses valeurs
  // (`reset`), sinon elle garderait la saisie refusée comme si elle était posée.
  const [reset, setReset] = useState(0)
  // La saisie retenue, montrée par-dessus les valeurs du composant tant qu'elle n'est pas
  // écrite (une relecture ne doit pas l'effacer sous les doigts).
  const [draft, setDraft] = useState<Patch>({})
  const pending = useRef<{ apply: (patch: Patch) => unknown; patch: Patch } | null>(null)
  const timer = useRef<ReturnType<typeof setTimeout> | undefined>(undefined)
  const run = useRef((action: () => unknown): boolean => {
    try {
      action()
      setError(null)
      return true
    } catch (e) {
      setError(refusal(t, e))
      setReset((n) => n + 1)
      return false
    }
  })
  // Rend `false` si le composant a refusé la saisie retenue (rien n'est écrit).
  const flush = useRef((): boolean => {
    clearTimeout(timer.current)
    const waiting = pending.current
    pending.current = null
    setDraft({})
    return waiting ? run.current(() => waiting.apply(waiting.patch)) : true
  })
  useEffect(() => {
    const write = flush.current
    return () => {
      write()
    }
  }, [])
  // Ticket a4ca4e9f : la page vide la retenue avant de lire le modèle à enregistrer. Sans
  // cela, un Ctrl+S dans les 400 ms partait sans la dernière saisie, puis l'écran se
  // disait enregistré. La retenue reste pour la frappe (un seul pas d'annulation).
  useEffect(() => {
    if (!commitRef) return
    const commit = flush.current
    commitRef.current = commit
    return () => {
      // La grille suivante (autre élément choisi) a pu s'inscrire avant ce démontage.
      if (commitRef.current === commit) commitRef.current = null
    }
  }, [commitRef])
  const later = useCallback((apply: (patch: Patch) => unknown, patch: Patch) => {
    pending.current = { apply, patch: { ...(pending.current?.patch ?? {}), ...patch } }
    setDraft((current) => ({ ...current, ...patch }))
    clearTimeout(timer.current)
    timer.current = setTimeout(flush.current, WRITE_DELAY)
  }, [])
  const now = useCallback((action: () => unknown): boolean => {
    flush.current()
    return run.current(action)
  }, [])
  return { error, reset, draft, later, now }
}
