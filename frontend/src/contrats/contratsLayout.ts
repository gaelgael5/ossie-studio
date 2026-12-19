import { useState } from 'react'
import type { ContratSummary } from '../apiClient'

// Présentation des contrats d'un domaine (Gael, 19/12/2026 : « Fait une vue en liste activable
// par un bouton et un bouton répartir par owner »). Vignettes ou liste, et répartition par
// propriétaire : deux réglages indépendants, retenus pour la personne dans ce navigateur (une
// commodité, pas une donnée partagée), et communs à tous les espaces.

export type ContratsView = 'cards' | 'list'

const LAYOUT_STORE = 'ossie.contrats.layout'

interface Layout {
  view: ContratsView
  byOwner: boolean
}

function readLayout(): Layout {
  try {
    const stored = JSON.parse(window.localStorage.getItem(LAYOUT_STORE) ?? '{}') as Partial<Layout>
    return {
      view: stored.view === 'list' ? 'list' : 'cards',
      byOwner: stored.byOwner === true,
    }
  } catch {
    return { view: 'cards', byOwner: false }
  }
}

export function useContratsLayout(): [Layout, (next: Partial<Layout>) => void] {
  const [layout, setLayout] = useState<Layout>(readLayout)
  const update = (next: Partial<Layout>) => {
    const merged = { ...layout, ...next }
    setLayout(merged)
    try {
      window.localStorage.setItem(LAYOUT_STORE, JSON.stringify(merged))
    } catch {
      // Stockage refusé (navigation privée) : le réglage tient jusqu'au rechargement.
    }
  }
  return [layout, update]
}

export interface OwnerGroup {
  /** `type/CLÉ` du propriétaire ; vide : les contrats sans propriétaire. */
  owner: string
  label: string
  items: ContratSummary[]
}

/** Les contrats répartis par propriétaire, groupes rangés par libellé, ceux sans propriétaire
 * en dernier ; l'ordre des contrats est gardé dans chaque groupe. */
export function groupByOwner(items: ContratSummary[], label: (owner: string) => string): OwnerGroup[] {
  const groups = new Map<string, ContratSummary[]>()
  for (const c of items) {
    const key = c.owner ?? ''
    groups.set(key, [...(groups.get(key) ?? []), c])
  }
  return [...groups.entries()]
    .map(([owner, list]) => ({
      owner,
      label: owner ? label(owner) : '',
      items: list,
    }))
    .sort((a, b) => {
      if (!a.owner !== !b.owner) return a.owner ? -1 : 1
      return a.label.localeCompare(b.label, undefined, { sensitivity: 'base' }) || a.owner.localeCompare(b.owner)
    })
}
