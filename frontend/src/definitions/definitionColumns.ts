import { useQuery } from '@tanstack/react-query'
import { api } from '../apiClient'
import type { DefinitionSummary } from '../apiClient'
import { type Condition, asCondition, matches } from '../cartographie/objectFilters'
import { DEFINITIONS_QUERY } from './paths'

// Colonnes et filtres de la liste du glossaire (ticket ab5251cb, epic b4ec4298). Gael,
// 15/12/2026 : les propriétés ajoutées aux définitions (ticket 9e8b6b9c) apparaissent sur
// la fiche et dans la liste. Le ticket demande de suivre la liste des objets de la
// cartographie plutôt qu'un mécanisme nouveau : mêmes conditions (`objectFilters`), mêmes
// fenêtres (`ObjectFilters`), choix retenus de la même façon (stockage du navigateur).
// Le filtre se fait dans le navigateur, sur la liste que le serveur a déjà réduite par la
// recherche et le domaine : ces deux-là restent inchangés.

/** Les propriétés du modèle et, par clé de définition, leurs valeurs non vides. */
export function useDefinitionColumns(spaceId: string, branchId: string) {
  return useQuery({
    // Sous la clé de la liste : enregistrer une définition ou le modèle relit déjà
    // `DEFINITIONS_QUERY`, les valeurs et les colonnes suivent sans invalidation de plus.
    queryKey: [DEFINITIONS_QUERY, spaceId, branchId, 'columns'],
    queryFn: () => api.getDefinitionColumns(spaceId, branchId),
    // Une réponse incomplète (ancien serveur) vaut « aucune propriété » : la liste reste
    // celle d'avant le ticket, sans erreur.
    select: (d) => ({ properties: d.properties ?? [], values: d.values ?? {} }),
  })
}

export interface DefinitionsView {
  columns: string[]
  filters: Condition[]
}

const VIEW_KEY = 'ossie.definitions.view'

export function readDefinitionsView(): DefinitionsView {
  try {
    const raw = JSON.parse(window.localStorage.getItem(VIEW_KEY) ?? '{}') as Record<string, unknown>
    return {
      columns: Array.isArray(raw.columns) ? raw.columns.filter((c): c is string => typeof c === 'string') : [],
      filters: Array.isArray(raw.filters) ? raw.filters.map(asCondition).filter((c): c is Condition => c !== null) : [],
    }
  } catch {
    // Stockage indisponible (navigation privée…) : aucune colonne ni filtre, sans erreur.
    return { columns: [], filters: [] }
  }
}

export function writeDefinitionsView(view: DefinitionsView): void {
  try {
    window.localStorage.setItem(VIEW_KEY, JSON.stringify(view))
  } catch {
    // Rien à faire : le choix vaut pour la visite en cours.
  }
}

/** Les définitions qui remplissent toutes les conditions (ET, comme pour les objets) ;
 *  une définition sans valeur n'est gardée par aucune condition sur une valeur. */
export function filterDefinitions(
  definitions: DefinitionSummary[],
  conditions: Condition[],
  values: Record<string, Record<string, unknown>>,
): DefinitionSummary[] {
  if (conditions.length === 0) return definitions
  return definitions.filter((d) => conditions.every((c) => matches(values[d.key]?.[c.prop], c)))
}

/** Les valeurs distinctes déjà présentes d'une propriété (complétion du champ valeur). */
export function knownDefinitionValues(prop: string, values: Record<string, Record<string, unknown>>): string[] {
  const seen = new Set<string>()
  for (const own of Object.values(values)) {
    const raw = own[prop]
    for (const item of Array.isArray(raw) ? raw : [raw]) {
      if (item !== undefined && item !== null && item !== '') seen.add(String(item))
    }
  }
  return [...seen].sort((a, b) => a.localeCompare(b))
}
