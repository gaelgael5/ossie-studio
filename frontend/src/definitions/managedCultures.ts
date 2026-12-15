import { createContext, useContext } from 'react'
import { useQuery } from '@tanstack/react-query'
import { api } from '../apiClient'

// Les cultures gérées par l'application (Réglages, section « Cultures », ticket 01e335eb).
// Gael, 15/12/2026 : « Dans les réglages ajoute une section pour selectionner les cultures
// que l'on veut gérer dans l'application. apres ca dans la liste n'affiche que ce qui est
// déclaré comme géré. le choix des cultures est à mettre dans le git. » La liste est lue
// par la fiche d'une définition et transmise aux menus de culture (`CultureSelect`) par un
// contexte : sans fournisseur, ou sans réglage, tous les menus proposent toutes les cultures.

export const MANAGED_CULTURES_QUERY = 'managed-cultures'

export function useManagedCultures(spaceId: string, branchId: string) {
  return useQuery({
    queryKey: [MANAGED_CULTURES_QUERY, spaceId, branchId],
    queryFn: () => api.getManagedCultures(spaceId, branchId),
  })
}

/** Les cultures gérées ; `null` : aucune restriction. */
const ManagedCulturesContext = createContext<readonly string[] | null>(null)

export const ManagedCulturesProvider = ManagedCulturesContext.Provider

/** Les cultures que les menus proposent : les gérées, sinon `all`. */
export function useProposedCultures(all: readonly string[]): readonly string[] {
  const managed = useContext(ManagedCulturesContext)
  return managed && managed.length > 0 ? managed : all
}

/** La culture proposée par défaut dans la fiche (voir `defaultCulture`). */
export function useDefaultCulture(mine: string): string {
  return defaultCulture(mine, useContext(ManagedCulturesContext))
}

/** Une liste vide (pas de réglage) devient `null` : aucune restriction. */
export function managedOrNull(cultures: readonly string[] | undefined): readonly string[] | null {
  return cultures && cultures.length > 0 ? cultures : null
}

/** La culture proposée par défaut : celle de la personne si elle est gérée, sinon une
 *  culture gérée de la même langue, sinon la première gérée ; sans réglage, la sienne. */
export function defaultCulture(mine: string, managed: readonly string[] | null): string {
  if (!managed || managed.length === 0) return mine
  const lower = mine.toLowerCase()
  const language = lower.split('-')[0]
  return (
    managed.find((code) => code.toLowerCase() === lower) ??
    managed.find((code) => code.toLowerCase().split('-')[0] === language) ??
    managed[0]
  )
}
