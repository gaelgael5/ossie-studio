import { useMutation, useQueries, useQueryClient } from '@tanstack/react-query'
import { api } from '../apiClient'
import type { ImportTag, ImportTaggedLine, ImportTrial, ReferentielDetail } from '../apiClient'

// « Ajouter au référentiel » depuis les lignes taguées d'un import (ticket dbec182b,
// Gael : « on ajoute un bouton Ajouter dans le référentiel. […] une fois que la ligne est
// ajoutée, il faut automatiquement rejouer les contraintes sur les lignes en erreur et
// supprimer celles qui ne le sont plus »).
//
// - La valeur part telle qu'écrite dans la ligne, comme nouveau code du référentiel, dans
//   le brouillon ; le référentiel est relu juste avant l'écriture (une valeur ajoutée
//   entre-temps par quelqu'un d'autre n'est pas dupliquée).
// - Rejouer = revérifier chaque étiquette des lignes taguées contre le référentiel : une
//   étiquette dont la valeur est désormais présente tombe, une ligne sans étiquette
//   disparaît. Rien n'est écrit dans les objets (l'import n'est pas relancé).
// - Mêmes règles que « Compléter un référentiel existant » (ticket 63337cf5) : pas de
//   bouton pour une clé composée, un référentiel interne, ou d'autres propriétés
//   obligatoires sans valeur par défaut — la raison est dite.

export type Refusal = 'composite' | 'internal' | 'required' | null

/** Peut-on ajouter la valeur seule à ce référentiel ? La raison sinon. */
export function refusalOf(detail: ReferentielDetail | undefined): Refusal | undefined {
  if (!detail) return undefined
  const model = detail.model as { 'x-key'?: unknown; required?: unknown; properties?: Record<string, { default?: unknown }> }
  const key = Array.isArray(model['x-key']) ? (model['x-key'] as string[]) : []
  if (key.length !== 1) return 'composite'
  if (detail.internal) return 'internal'
  const required = Array.isArray(model.required) ? (model.required as string[]) : []
  if (required.some((r) => r !== key[0] && !(model.properties?.[r] && 'default' in model.properties[r]))) return 'required'
  return null
}

/** Les lignes taguées une fois `added` (référentiel → valeurs) présentes : les étiquettes
 *  satisfaites tombent, les lignes qui n'en ont plus disparaissent. */
export function replay(lines: ImportTaggedLine[], added: Map<string, Set<string>>): ImportTaggedLine[] {
  const present = (tag: ImportTag) => added.get(tag.referentiel)?.has(tag.value) ?? false
  return lines
    .map((line) => ({ ...line, tags: line.tags.filter((tag) => !present(tag)) }))
    .filter((line) => line.tags.length > 0)
}

export function replayTrial(trial: ImportTrial, added: Map<string, Set<string>>): ImportTrial {
  const lines = replay(trial.tagged_lines ?? [], added)
  return { ...trial, tagged_lines: lines, tagged: lines.length }
}

/** Les détails des référentiels cités par les étiquettes (pour savoir si on peut ajouter). */
export function useTagReferentiels(spaceId: string, branchId: string, lines: ImportTaggedLine[], enabled: boolean) {
  const names = [...new Set(lines.flatMap((l) => l.tags.map((t) => t.referentiel)))].sort()
  const results = useQueries({
    queries: names.map((name) => ({
      queryKey: ['referentiel', spaceId, branchId, name],
      queryFn: () => api.getReferentiel(spaceId, branchId, name),
      enabled,
    })),
  })
  return new Map(names.map((name, i) => [name, results[i]?.data]))
}

export function useAddToReferentiel(spaceId: string, branchId: string, onAdded: (referentiel: string, value: string) => void) {
  const queryClient = useQueryClient()
  return useMutation({
    mutationFn: async ({ tag, key }: { tag: ImportTag; key: string }) => {
      const fresh = await api.getReferentielValues(spaceId, branchId, tag.referentiel)
      const exists = fresh.values.some((v) => String(v[key] ?? '') === tag.value)
      if (!exists) {
        await api.saveReferentielValues(spaceId, branchId, tag.referentiel, [...fresh.values, { [key]: tag.value }])
      }
      return tag
    },
    onSuccess: async (tag) => {
      onAdded(tag.referentiel, tag.value)
      await Promise.all(
        ['referentiels', 'referentiel-values', 'draft', 'draftChanges'].map((k) => queryClient.invalidateQueries({ queryKey: [k] })),
      )
    },
  })
}

export function keyOf(detail: ReferentielDetail | undefined): string {
  const key = (detail?.model as { 'x-key'?: unknown } | undefined)?.['x-key']
  return Array.isArray(key) && typeof key[0] === 'string' ? key[0] : ''
}
