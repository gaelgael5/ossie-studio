import { useEffect, useMemo, useRef, useState } from 'react'
import { api } from '../apiClient'
import type { ConditionState } from '../apiClient'
import type { PropertySettings } from './valueKinds'

// L'évaluation des conditions d'affichage dans les grilles (epic « Property grid -
// Affichage conditionnel d'une propriété », ticket b808461a). Le moteur JSLT est en
// Python : au chargement, le serveur transmet les propriétés cachées avec l'objet
// (`conditions`) ; en édition, la grille lui envoie l'objet en cours de saisie après
// 300 ms sans frappe et reçoit les propriétés cachées. Pendant l'appel, l'état précédent
// reste (pas de clignotement) ; seule la réponse la plus récente compte. Une condition
// en erreur laisse la propriété affichée, avec son message ; une route indisponible
// garde l'état précédent, avec un avertissement discret.

/** Ce qu'une grille montre des conditions : les propriétés cachées, les conditions en
 *  erreur (propriété → message) et l'indisponibilité de l'évaluation. */
export interface Visibility {
  hidden: string[]
  errors: Record<string, string>
  unavailable: boolean
}

export const ALWAYS_SHOWN: Visibility = { hidden: [], errors: {}, unavailable: false }

/** Le délai sans frappe avant d'évaluer l'objet en cours de saisie. */
export const CONDITION_DELAY = 300

/** L'expression d'une entrée de réglages ('' : aucune). */
export function conditionOf(entry: PropertySettings | undefined): string {
  const value = entry?.condition
  return typeof value === 'string' ? value : ''
}

/** Les conditions d'un schéma : propriété → expression. */
export function conditionsOf(settings: Record<string, PropertySettings> | undefined): Record<string, string> {
  return Object.fromEntries(
    Object.entries(settings ?? {})
      .map(([name, entry]) => [name, conditionOf(entry)] as const)
      .filter(([, source]) => source.trim() !== ''),
  )
}

interface Evaluated {
  hidden: string[]
  errors: Record<string, string>
  /** L'objet et les conditions évalués (null : rien encore). */
  of: string | null
  /** L'état reçu du serveur avec l'objet, d'où celui-ci est parti. */
  from: string
}

/** La visibilité des propriétés d'un objet selon les conditions de `settings`.
 *  `record` : l'objet tel que le voit la grille (propriétés à la racine, et pour la
 *  carto `cle`, `nom`, `documentation`) ; null : rien à évaluer. `initial` : l'état
 *  transmis par le serveur pour l'objet au chargement ; absent (création), les
 *  propriétés à condition restent cachées jusqu'à la première réponse. */
export function useConditions(
  settings: Record<string, PropertySettings> | undefined,
  record: Record<string, unknown> | null,
  initial?: ConditionState | null,
): Visibility {
  const conditions = useMemo(() => conditionsOf(settings), [settings])
  const conditionsKey = JSON.stringify(conditions)
  const active = conditionsKey !== '{}' && record !== null
  const key = `${conditionsKey}\u0000${JSON.stringify(record)}`
  const initialKey = JSON.stringify(initial ?? null)
  const seed = (): Evaluated =>
    initial
      ? { hidden: initial.cachees, errors: initial.erreurs, of: key, from: initialKey }
      : { hidden: Object.keys(conditions), errors: {}, of: null, from: initialKey }
  const [state, setState] = useState<Evaluated>(seed)
  const [unavailable, setUnavailable] = useState(false)
  // Un nouvel état du serveur (objet rechargé après un enregistrement) : il remplace.
  if (state.from !== initialKey) setState(seed())
  // L'objet affiché maintenant : une réponse pour un autre (arrivée en retard, ou dans le
  // désordre) est ignorée.
  const current = useRef({ conditions, record, key })
  current.current = { conditions, record, key }
  const pending = active && state.of !== key
  const first = state.of === null
  useEffect(() => {
    if (!pending) return
    const handle = setTimeout(
      () => {
        const { conditions: sent, record: objet } = current.current
        api
          .evaluateConditions(sent, objet ?? {})
          .then((answer) => {
            if (current.current.key !== key) return
            setUnavailable(false)
            setState((s) => ({ ...s, hidden: answer.cachees, errors: answer.erreurs, of: key }))
          })
          .catch(() => {
            if (current.current.key !== key) return
            setUnavailable(true)
            // Rien d'évalué encore : tout est montré plutôt que caché à tort.
            setState((s) => (s.of === null ? { ...s, hidden: [], errors: {}, of: key } : { ...s, of: key }))
          })
      },
      first ? 0 : CONDITION_DELAY,
    )
    return () => clearTimeout(handle)
  }, [pending, key, first])
  if (!active) return ALWAYS_SHOWN
  // Une condition retirée du schéma ne cache plus rien.
  return { hidden: state.hidden.filter((name) => name in conditions), errors: state.errors, unavailable }
}
