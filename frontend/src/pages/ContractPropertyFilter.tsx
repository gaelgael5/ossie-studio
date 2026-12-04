import { useState } from 'react'
import { useTranslation } from 'react-i18next'
import type { RawContractObject } from '../apiClient'
import { asciiLower } from '../slug'

// Filtre des propriétés d'un contrat OpenAPI (Gael, 04/12/2026 : « dans la présentation
// d'un contrat OpenAPI je voudrais un champ filtre pour trouver des propriétés
// rapidement »). Cherche, sans casse ni accents, dans le nom et la description de chaque
// propriété de chaque objet du contrat, et dans le nom des objets ; un résultat ouvre
// l'objet dans le panneau de droite. Puis (même jour) : « quand je saisis une valeur, ça
// me trouve le bon objet dans la chaîne, ça clique l'élément, et sur la partie du bas ça
// clique le bon bloc, et ça filtre aussi les propriétés à droite » : la saisie sélectionne
// d'elle-même le premier objet trouvé (`locateMatch`), le panneau ne garde que les
// propriétés qui répondent.

/** Résultats montrés au plus : au-delà, on affine la saisie. */
export const MAX_MATCHES = 50

export interface PropertyMatch {
  object: string
  /** Vide : c'est le nom de l'objet qui correspond. */
  property: string
  description: string
}

export function matchesQuery(text: string, query: string): boolean {
  const wanted = asciiLower(query.trim())
  return wanted !== '' && asciiLower(text).includes(wanted)
}

/** Objets puis propriétés qui correspondent, dans l'ordre des objets ; les objets
 * décrits sur place (corps, réponses) comptent comme les autres. */
export function findProperties(schemas: Record<string, RawContractObject>, query: string): PropertyMatch[] {
  if (!query.trim()) return []
  const out: PropertyMatch[] = []
  for (const [name, schema] of Object.entries(schemas)) {
    if (matchesQuery(schema.title ?? name, query)) out.push({ object: name, property: '', description: schema.description })
    for (const prop of schema.properties) {
      if (matchesQuery(prop.name, query) || matchesQuery(prop.description, query)) {
        out.push({ object: name, property: prop.name, description: prop.description })
      }
    }
  }
  return out
}

/** Profondeur la plus grande du graphe d'une action (le choix « Profondeur »). */
export const MAX_GRAPH_DEPTH = 3

export interface MatchLocation {
  object: string
  /** Action dont le graphe montre l'objet ; null : l'objet n'est dans aucun graphe. */
  opIndex: number | null
  depth: number
}

/** Où montrer le premier objet qui répond à la saisie (Gael, 04/12/2026 : « ça me
 * trouve le bon objet dans la chaîne, ça clique l'élément ») : dans le graphe de l'action
 * ouverte d'abord, à la plus petite profondeur qui le montre ; sinon dans la première
 * autre action qui le montre ; sinon hors graphe. `objectsAt` : les objets du graphe
 * d'une action à une profondeur. */
export function locateMatch(
  matches: PropertyMatch[],
  current: number,
  operations: number,
  objectsAt: (opIndex: number, depth: number) => Set<string>,
): MatchLocation | null {
  if (matches.length === 0) return null
  const wanted = [...new Set(matches.map((m) => m.object))]
  const order = [current, ...Array.from({ length: operations }, (_, i) => i).filter((i) => i !== current)]
  for (const opIndex of order.filter((i) => i >= 0 && i < operations)) {
    for (let depth = 0; depth <= MAX_GRAPH_DEPTH; depth += 1) {
      const shown = objectsAt(opIndex, depth)
      const object = wanted.find((name) => shown.has(name))
      if (object) return { object, opIndex, depth }
    }
  }
  return { object: wanted[0], opIndex: null, depth: 0 }
}

export function ContractPropertyFilter({
  schemas,
  query,
  onQuery,
  onPick,
  titleOf,
}: {
  schemas: Record<string, RawContractObject>
  query: string
  onQuery: (q: string) => void
  onPick: (object: string) => void
  titleOf: (name: string) => string
}) {
  const { t } = useTranslation()
  const [open, setOpen] = useState(true)
  const matches = findProperties(schemas, query)
  const shown = matches.slice(0, MAX_MATCHES)
  return (
    <div className="oas-filter stack stack-tight">
      <input
        className="input"
        type="search"
        aria-label={t('rawContract.filterLabel')}
        placeholder={t('rawContract.filterPlaceholder')}
        value={query}
        onChange={(e) => {
          onQuery(e.target.value)
          setOpen(true)
        }}
      />
      {query.trim() && open ? (
        <div className="oas-filter-results" role="region" aria-label={t('rawContract.filterResults')}>
          <p className="small muted">
            {matches.length === 0
              ? t('rawContract.filterNone')
              : matches.length > MAX_MATCHES
                ? t('rawContract.filterMore', { shown: MAX_MATCHES, count: matches.length })
                : t('rawContract.filterCount', { count: matches.length })}
          </p>
          <ul className="list-plain">
            {shown.map((m) => (
              <li key={`${m.object}/${m.property}`}>
                <button
                  type="button"
                  className="link-button oas-filter-hit"
                  onClick={() => {
                    onPick(m.object)
                    setOpen(false)
                  }}
                >
                  <span>{titleOf(m.object)}</span>
                  {m.property ? (
                    <>
                      {' › '}
                      <strong className="mono">{m.property}</strong>
                    </>
                  ) : null}
                </button>
                {m.description ? <span className="small muted"> — {m.description}</span> : null}
              </li>
            ))}
          </ul>
        </div>
      ) : null}
    </div>
  )
}
