import { useState } from 'react'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { useTranslation } from 'react-i18next'
import { api } from '../apiClient'
import type { CartoRef } from '../apiClient'
import { errorMessages } from '../errors'
import { BusyButton } from '../components/BusyButton'
import { ErrorList } from '../components/ErrorList'

// Tags gouvernés d'un objet de la cartographie (epic 34d2d753, ticket 77a27410). Gael,
// 04/12/2026 : « il me faudrait un système de tag dans la partie carto ». Même vocabulaire et
// même présentation que les tags d'un contrat (`contrats/ContractTagsSection.tsx`) : tags
// gouvernés seulement ; un tag sorti du vocabulaire depuis est signalé, pas retiré d'office.

export const OBJECT_TAGS_KEY = 'carto-object-tags'

export function ObjectTagsSection({
  spaceId,
  branchId,
  objectRef,
  readOnly,
  lockedHint = null,
}: {
  spaceId: string
  branchId: string
  objectRef: CartoRef
  /** Pas le droit d'écrire : ni retrait ni ajout affichés. */
  readOnly: boolean
  /** Objet verrouillé (ticket fb3e6ee5) : retrait et ajout visibles, désactivés, raison au survol. */
  lockedHint?: string | null
}) {
  const { t } = useTranslation()
  const queryClient = useQueryClient()
  const [adding, setAdding] = useState('')
  const key = [OBJECT_TAGS_KEY, spaceId, branchId, objectRef]
  const current = useQuery({ queryKey: key, queryFn: () => api.getCartoObjectTags(spaceId, branchId, objectRef) })
  const save = useMutation({
    mutationFn: (tags: string[]) => api.saveCartoObjectTags(spaceId, branchId, objectRef, tags),
    onSuccess: async (saved) => {
      setAdding('')
      queryClient.setQueryData(key, saved)
      // La liste des objets (badges, filtre), la fiche (état « non publié ») et le brouillon.
      await Promise.all(
        ['carto-objects', 'carto-object', 'draft', 'draftChanges'].map((k) => queryClient.invalidateQueries({ queryKey: [k] })),
      )
    },
  })
  const tags = current.data?.tags ?? []
  const vocabulary = current.data?.vocabulary ?? []
  const placed = tags.map((x) => x.tag)
  const choices = vocabulary.filter((tag) => !placed.includes(tag))
  const errors = [
    ...(save.error ? errorMessages(t, save.error) : []),
    ...(current.error ? errorMessages(t, current.error) : []),
  ]

  return (
    <section className="panel carto-section stack stack-tight" aria-label={t('cartoObjectTags')}>
      <h2 className="panel-label">{t('cartoObjectTags')}</h2>
      <ErrorList messages={errors} />
      {current.isPending ? <span className="spinner" aria-label={t('loading')} /> : null}
      {current.data && tags.length === 0 ? <p className="muted">{t('cartoObjectTagsNone')}</p> : null}
      {tags.length > 0 ? (
        <ul className="list-plain row" aria-label={t('cartoObjectTagsPlaced')}>
          {tags.map((x) => (
            <li key={x.tag} className="row">
              <span className={`raw-tag${x.known ? '' : ' raw-tag-unknown'}`} title={x.known ? undefined : t('contratTagUnknown')}>
                {x.tag}
                {x.known ? null : ' ⚠'}
              </span>
              {readOnly ? null : (
                <button
                  type="button"
                  className="btn-link small"
                  aria-label={t('contratTagRemove', { tag: x.tag })}
                  title={lockedHint ?? undefined}
                  disabled={save.isPending || lockedHint !== null}
                  onClick={() => save.mutate(placed.filter((tag) => tag !== x.tag))}
                >
                  ×
                </button>
              )}
            </li>
          ))}
        </ul>
      ) : null}
      {!readOnly && current.data ? (
        choices.length > 0 ? (
          <div className="row">
            <select
              className="select"
              aria-label={t('contratTagChoose')}
              value={adding}
              disabled={lockedHint !== null}
              title={lockedHint ?? undefined}
              onChange={(e) => setAdding(e.target.value)}
            >
              <option value="">{t('contratTagChooseNone')}</option>
              {choices.map((tag) => (
                <option key={tag} value={tag}>
                  {tag}
                </option>
              ))}
            </select>
            <BusyButton
              type="button"
              className="btn btn-sm"
              busy={save.isPending}
              busyText={t('refSaveBusy')}
              disabled={!adding || lockedHint !== null}
              title={lockedHint ?? undefined}
              onClick={() => save.mutate([...placed, adding])}
            >
              {t('contratTagAdd')}
            </BusyButton>
          </div>
        ) : (
          <p className="muted small">{vocabulary.length === 0 ? t('contratTagVocabularyEmpty') : t('contratTagAllPlaced')}</p>
        )
      ) : null}
    </section>
  )
}

/** Les tags d'un objet sur une vignette ou une ligne de la liste (ticket 77a27410). */
export function ObjectTagBadges({ tags }: { tags: string[] | undefined }) {
  if (!tags || tags.length === 0) return null
  return (
    <span className="carto-chips">
      {tags.map((tag) => (
        <span key={tag} className="raw-tag">
          {tag}
        </span>
      ))}
    </span>
  )
}
