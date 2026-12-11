import { useEffect, useState } from 'react'
import { keepPreviousData, useQuery } from '@tanstack/react-query'
import { useTranslation } from 'react-i18next'
import { api } from '../apiClient'
import type { CartoKeyPreview } from '../apiClient'

// Identifiants générés (epic d7de066e, ticket bf0709ed). Demande de Gael : « choisir des
// clefs automatique pour certains objets, dans ce cas la propriété code est en lecture seule
// puis que la formule va le donner ». À la création d'un objet d'un type à règle active, la
// clé ne se saisit pas : le champ montre ce que donnera la formule (aperçu du ticket 1, avec
// le numéro fictif, sans consommer de numéro), et la création l'envoie vide — le serveur la
// calcule à l'enregistrement, une seule fois, puis la contrôle dans le type.

/** L'objet en cours de saisie, tel que l'aperçu le lit (et tel que la création l'enverra). */
export interface KeyDraft {
  name: string
  documentation?: string
  properties: Record<string, unknown>
  source?: string | null
  target?: string | null
}

// L'aperçu suit la saisie sans la précéder : relu quand la frappe s'arrête.
export const KEY_PREVIEW_DELAY = 400

function useSettled<T>(value: T, delay: number): T {
  const [settled, setSettled] = useState(value)
  const wanted = JSON.stringify(value)
  useEffect(() => {
    const timer = window.setTimeout(() => setSettled(JSON.parse(wanted) as T), delay)
    return () => window.clearTimeout(timer)
  }, [wanted, delay])
  return settled
}

/** La règle d'identifiant du type est-elle active ? La fiche du type (même requête que la
 *  création d'un objet), lue seulement quand un type est choisi. `undefined` : pas encore lue ;
 *  illisible : non (la clé se saisit, le serveur reste juge). */
export function useKeyRuleActive(spaceId: string, branchId: string, typeSlug: string | null | undefined): boolean | undefined {
  const detail = useQuery({
    queryKey: ['carto-type', spaceId, branchId, typeSlug],
    queryFn: () => api.getCartoType(spaceId, branchId, typeSlug!),
    enabled: Boolean(typeSlug),
  })
  if (!typeSlug || detail.isError) return false
  return detail.data ? Boolean(detail.data.identifiant?.actif) : undefined
}

/** L'aperçu de la clé pour l'objet en cours de saisie (numéro fictif, rien de tiré). */
export function useKeyPreview(spaceId: string, branchId: string, typeSlug: string, draft: KeyDraft, enabled: boolean) {
  const settled = useSettled(draft, KEY_PREVIEW_DELAY)
  return useQuery({
    queryKey: ['carto-key-preview', spaceId, branchId, typeSlug, settled],
    queryFn: () => api.previewCartoKeyRule(spaceId, branchId, typeSlug, { object: settled }),
    enabled: enabled && typeSlug !== '',
    placeholderData: keepPreviousData,
    retry: false,
  })
}

/** Le champ de la clé, en lecture seule, d'une création dans un type à règle active. */
export function GeneratedKeyField({
  id,
  spaceId,
  branchId,
  typeSlug,
  draft,
}: {
  id: string
  spaceId: string
  branchId: string
  typeSlug: string
  draft: KeyDraft
}) {
  const { t } = useTranslation()
  const preview = useKeyPreview(spaceId, branchId, typeSlug, draft, true)
  const shown: CartoKeyPreview | undefined = preview.data
  return (
    <>
      <input
        id={id}
        className="input mono"
        value={shown?.key ?? ''}
        readOnly
        aria-readonly="true"
        placeholder={t('cartoComputedValue')}
      />
      {shown?.error ? (
        <span className="field-error text-danger small" role="status">
          {t(`cartoProblem_${shown.error.code}`, { detail: shown.error.detail, defaultValue: shown.error.message })}
        </span>
      ) : shown && !shown.key_valid ? (
        <span className="field-error text-danger small" role="status">
          {t('cartoKeyRuleKeyInvalid')}
        </span>
      ) : null}
      <span className="field-hint">{t('cartoGeneratedKeyHint', { number: shown?.preview_number ?? '0' })}</span>
    </>
  )
}
