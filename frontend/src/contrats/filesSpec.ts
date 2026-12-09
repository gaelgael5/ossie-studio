import { useQueryClient } from '@tanstack/react-query'
import type { TFunction } from 'i18next'
import type { ContratDetail, ContratFilesProblem, ContratFilesSpec, ContratSpecification, ContratSpecificationWrite } from '../apiClient'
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
  const applyDetail = useApplyDetail(spaceId, branchId, contractKey)
  return async (written: ContratSpecificationWrite) => {
    const { specification, ...detail } = written
    queryClient.setQueryData(specQueryKey(spaceId, branchId, contractKey, specification.version), specification)
    await applyDetail(detail)
  }
}

/** Après une nouvelle version ou un retrait, une autre version change d'état (figée ou
 * modifiable) : son contenu en cache est relu, pour ne jamais afficher l'ancien état. */
export function useRefreshSpec(spaceId: string, branchId: string, contractKey: string) {
  const queryClient = useQueryClient()
  return (version: string) => queryClient.resetQueries({ queryKey: specQueryKey(spaceId, branchId, contractKey, version), exact: true })
}

/** Après une écriture qui ne rend que la fiche (retrait d'une version) : elle remplace celle
 * de l'écran. */
export function useApplyDetail(spaceId: string, branchId: string, contractKey: string) {
  const queryClient = useQueryClient()
  return async (detail: ContratDetail) => {
    queryClient.setQueryData(['contrat', spaceId, branchId, contractKey], detail)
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

/** Ce qu'une écriture de liste retire des règles quand la liste ne garde que `kept` : le
 * serveur retire la règle d'une valeur sortie de la liste d'une colonne qui commande, et la
 * valeur permise d'une case. L'écran le dit avant d'écrire (ticket ec7c80e2, critère 6). */
export interface ListLoss {
  file: string
  value: string
  /** Vide : toute la règle de la valeur ; sinon la case de cette colonne. */
  column: string
  removed: string[]
}

export function listLosses(spec: ContratFilesSpec, listKey: string, kept: Set<string>): ListLoss[] {
  const losses: ListLoss[] = []
  for (const file of spec.files) {
    const listed = new Set(file.columns.filter((c) => c.list_key === listKey).map((c) => c.name))
    if (listed.size === 0) continue
    const name = file.name || file.key
    for (const rule of file.rules) {
      if (listed.has(file.controlled_by) && !kept.has(rule.value)) {
        losses.push({ file: name, value: rule.value, column: '', removed: [] })
        continue
      }
      for (const cell of rule.cells) {
        const removed = listed.has(cell.column) ? cell.values.filter((v) => !kept.has(v)) : []
        if (removed.length > 0) losses.push({ file: name, value: rule.value, column: cell.column, removed })
      }
    }
  }
  return losses
}
