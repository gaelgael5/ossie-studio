import { useCallback, useMemo, useRef, useState } from 'react'
import type { SetStateAction } from 'react'

// Les modifications d'un formulaire posées sur la dernière lecture du serveur (cause
// commune n° 4 de la campagne du 24/12/2026, ticket 83b95514).
//
// L'écran relit ses données en arrière-plan : retour sur la fenêtre, invalidation après une
// écriture, action du compagnon. Un formulaire qui recopie la lecture dans son état se
// trompe de deux façons : copiée une fois, « Enregistrer » renvoie des valeurs périmées et
// écrase ce qui a été écrit entre-temps ; recopiée à chaque relecture, la saisie en cours
// est effacée. Ici l'état ne garde que les champs que la personne a modifiés ; un champ
// montre sa modification si elle existe, sinon la dernière valeur lue.
//
// Le pendant, pour les éditeurs de diagramme (un composant tiers chargé une fois), est
// `useEditorContent` (`cartographie/editorContent.ts`) ; pour les valeurs d'un référentiel,
// `referentiels/pendingValues.ts`. Ce module est celui des formulaires à champs.
//
// Écarté : couper les relectures en arrière-plan (d'autres écrans en ont besoin) ; remonter
// le formulaire à chaque relecture (la saisie en cours serait perdue).

/** Égalité de deux valeurs de formulaire : texte, nombre, liste, objet (ordre des clés libre). */
export function sameFormValue(a: unknown, b: unknown): boolean {
  if (Object.is(a, b)) return true
  if (typeof a !== 'object' || typeof b !== 'object' || a === null || b === null) return false
  if (Array.isArray(a) !== Array.isArray(b)) return false
  if (Array.isArray(a) && Array.isArray(b)) {
    return a.length === b.length && a.every((x, i) => sameFormValue(x, b[i]))
  }
  const ra = a as Record<string, unknown>
  const rb = b as Record<string, unknown>
  const ka = Object.keys(ra).filter((k) => ra[k] !== undefined)
  const kb = Object.keys(rb).filter((k) => rb[k] !== undefined)
  return ka.length === kb.length && ka.every((k) => sameFormValue(ra[k], rb[k]))
}

/** L'état d'un formulaire : les champs modifiés, et pour chacun la valeur du serveur dont la
 *  modification est partie (pour savoir si le serveur a bougé depuis). */
export interface Edits<T> {
  edits: Partial<T>
  bases: Partial<T>
}

export function noEdits<T>(): Edits<T> {
  return { edits: {}, bases: {} }
}

function has<T>(record: Partial<T>, field: keyof T): boolean {
  return Object.prototype.hasOwnProperty.call(record, field)
}

/** Les valeurs à afficher : la lecture du serveur, les modifications par-dessus. */
export function mergedValues<T extends object>(server: T, state: Edits<T>): T {
  return { ...server, ...state.edits }
}

/** Une saisie. Revenir à la valeur du serveur retire la modification : le formulaire n'est
 *  « modifié » que si une valeur diffère de la lecture. */
export function withEdit<T extends object, K extends keyof T>(server: T, state: Edits<T>, field: K, value: T[K]): Edits<T> {
  const edits = { ...state.edits }
  const bases = { ...state.bases }
  if (sameFormValue(value, server[field])) {
    delete edits[field]
    delete bases[field]
  } else {
    if (!has(bases, field)) bases[field] = server[field]
    edits[field] = value
  }
  return { edits, bases }
}

/**
 * Au retour d'un enregistrement réussi : `sent` est ce qui est parti (`edits` pris au départ).
 * Seules les modifications envoyées telles quelles sont retirées ; une frappe faite pendant
 * l'envoi reste, et part désormais de la valeur envoyée (celle que le serveur porte), pour
 * que la relecture de ce qu'on vient d'écrire ne passe pas pour un changement venu d'ailleurs.
 */
export function settledEdits<T extends object>(state: Edits<T>, sent: Partial<T>): Edits<T> {
  const edits = { ...state.edits }
  const bases = { ...state.bases }
  for (const field of Object.keys(sent) as (keyof T)[]) {
    if (!has(edits, field)) continue
    if (Object.is(edits[field], sent[field])) {
      delete edits[field]
      delete bases[field]
    } else {
      bases[field] = sent[field]
    }
  }
  return { edits, bases }
}

/** Les champs modifiés par la personne dont la valeur du serveur a changé depuis le début de
 *  la modification : sa saisie reste affichée, l'écran doit le signaler. */
export function conflictingFields<T extends object>(server: T, state: Edits<T>): (keyof T)[] {
  return (Object.keys(state.edits) as (keyof T)[]).filter((field) => !sameFormValue(server[field], state.bases[field]))
}

export interface FormEdits<T extends object> {
  /** Ce que le formulaire montre : la dernière lecture, les modifications par-dessus. */
  values: T
  /** Les seuls champs modifiés : à envoyer quand la route accepte un envoi partiel. */
  edits: Partial<T>
  /** Au moins un champ diffère de la lecture : la garde de sortie lit ceci. */
  dirty: boolean
  edited: (field: keyof T) => boolean
  /** La valeur dont part le champ : celle d'avant la modification, ou la lecture. Sert de clé
   *  à un éditeur non contrôlé, remonté seulement si le serveur change un champ non modifié. */
  base: <K extends keyof T>(field: K) => T[K]
  set: <K extends keyof T>(field: K, value: SetStateAction<T[K]>) => void
  /** Champs modifiés que le serveur a aussi changés depuis (voir `conflictingFields`). */
  changedElsewhere: (keyof T)[]
  /** Au départ d'un enregistrement : ce qui part, à rendre à `settle`. */
  sending: () => Partial<T>
  /** Au retour d'un enregistrement réussi, une fois la lecture refaite (voir `settledEdits`). */
  settle: (sent: Partial<T>) => void
  /** « Annuler », « Recharger » : toutes les modifications sont abandonnées. */
  discard: () => void
}

/**
 * `server` : la dernière lecture, sous la forme des champs du formulaire. Elle peut changer à
 * chaque rendu : rien n'est recopié, seules les modifications de la personne sont gardées.
 */
export function useFormEdits<T extends object>(server: T): FormEdits<T> {
  const [state, setState] = useState<Edits<T>>(noEdits)
  // La lecture du rendu courant, pour les saisies qui partent de la valeur précédente.
  const latest = useRef(server)
  latest.current = server
  // Lu au départ d'un enregistrement, hors du rendu : la frappe la plus récente.
  const current = useRef(state)
  current.current = state

  const set = useCallback(<K extends keyof T>(field: K, value: SetStateAction<T[K]>) => {
    setState((prev) => {
      const read = latest.current
      const before = has(prev.edits, field) ? (prev.edits[field] as T[K]) : read[field]
      const next = typeof value === 'function' ? (value as (v: T[K]) => T[K])(before) : value
      const updated = withEdit(read, prev, field, next)
      current.current = updated
      return updated
    })
  }, [])
  const settle = useCallback((sent: Partial<T>) => setState((prev) => settledEdits(prev, sent)), [])
  const discard = useCallback(() => setState(noEdits<T>()), [])
  const sending = useCallback(() => current.current.edits, [])

  const values = useMemo(() => mergedValues(server, state), [server, state])
  return {
    values,
    edits: state.edits,
    dirty: Object.keys(state.edits).length > 0,
    edited: (field) => has(state.edits, field),
    base: (field) => (has(state.bases, field) ? (state.bases[field] as T[typeof field]) : server[field]),
    set,
    changedElsewhere: conflictingFields(server, state),
    sending,
    settle,
    discard,
  }
}

export interface FieldEdit<V> {
  /** Ce que le champ montre : la modification, sinon la dernière lecture. */
  value: V
  /** La personne a changé le champ : « Enregistrer » se propose. */
  dirty: boolean
  set: (value: V) => void
  /** Au départ d'un enregistrement : la valeur qui part, à rendre à `settle`. */
  sending: () => { value: V }
  /** Au retour d'un enregistrement réussi, une fois la lecture refaite. */
  settle: (sent: { value: V }) => void
  /** « Annuler » : le champ reprend la dernière lecture. */
  discard: () => void
}

/**
 * Un formulaire d'un seul champ (un libellé, un choix dans une liste) : la règle de
 * `useFormEdits`, sans le nom du champ. Tant que la personne n'y a pas touché, le champ montre
 * la dernière lecture (cause C de l'epic « Ne jamais perdre une saisie », ticket 133374a1).
 */
export function useFieldEdit<V>(server: V): FieldEdit<V> {
  const form = useFormEdits({ value: server })
  return {
    value: form.values.value,
    dirty: form.dirty,
    set: (value) => form.set('value', value),
    sending: () => ({ value: server, ...form.sending() }),
    settle: form.settle,
    discard: form.discard,
  }
}
