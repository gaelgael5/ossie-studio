import { useQueryClient } from '@tanstack/react-query'
import type { TFunction } from 'i18next'
import type { ContratFilesProblem, ContratSpecification, ContratSpecificationWrite } from '../apiClient'
import { translateError } from '../errors'

// Ce que partagent la fiche d'un contrat de fichiers et ses fenêtres de saisie (ticket
// c568a195) : où écrire, l'écriture qui remplace la fiche et le contenu affichés, les
// libellés et les problèmes localisés.

/** Ce que toutes les sections partagent : où écrire et ce qui est affiché. */
export interface SpecContext {
  spaceId: string
  branchId: string
  contractKey: string
  version: string
  spec: ContratSpecification
  /** Écrire : le droit `contrats:write`, sur une version qui n'est pas figée. */
  writable: boolean
}

export function specQueryKey(spaceId: string, branchId: string, key: string, version: string) {
  return ['contrat-specification', spaceId, branchId, key, version]
}

/** Après une écriture : la fiche et le contenu rendus remplacent ceux de l'écran. */
export function useApplyWrite(spaceId: string, branchId: string, contractKey: string) {
  const queryClient = useQueryClient()
  return async (written: ContratSpecificationWrite) => {
    const { specification, ...detail } = written
    queryClient.setQueryData(['contrat', spaceId, branchId, contractKey], detail)
    queryClient.setQueryData(specQueryKey(spaceId, branchId, contractKey, specification.version), specification)
    await Promise.all(['contrats', 'draft', 'draftChanges'].map((key) => queryClient.invalidateQueries({ queryKey: [key] })))
  }
}

export function problemText(t: TFunction, p: ContratFilesProblem): string {
  return translateError(t, { error: p.code, error_args: { detail: p.detail } })
}

/** Les problèmes de l'élément `where` et de ce qu'il contient. */
export function problemsUnder(problems: ContratFilesProblem[], where: string): ContratFilesProblem[] {
  return problems.filter((p) => p.where === where || p.where.startsWith(`${where}.`) || p.where.startsWith(`${where}[`))
}

export function typeLabel(t: TFunction, type: string): string {
  return t(`contratFilesType.${type}`, { defaultValue: type })
}

export function obligationLabel(t: TFunction, obligation: string): string {
  return t(`contratFilesObligation.${obligation}`, { defaultValue: obligation })
}

/** Un séparateur lisible : les caractères invisibles sont nommés. */
export function separatorLabel(t: TFunction, separator: string): string {
  if (separator === '\t') return t('contratFilesTab')
  if (separator === ' ') return t('contratFilesSpace')
  return `« ${separator} »`
}
