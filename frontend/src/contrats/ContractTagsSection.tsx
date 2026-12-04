import { useState } from 'react'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { useTranslation } from 'react-i18next'
import { api } from '../apiClient'
import type { ContratDetail } from '../apiClient'
import { errorMessages } from '../errors'
import { BusyButton } from '../components/BusyButton'
import { ErrorList } from '../components/ErrorList'

// Tags gouvernés d'un contrat (epic 7eb448d6, ticket c4377242). Gael, 04/12/2026 :
// « dans les contrats je voudrais pouvoir gérer des tags ». Décisions : tags gouvernés
// seulement (vocabulaire de la Gouvernance) ; ceux que les règles posent sur le fichier
// raw des versions s'affichent à part, en lecture. Un tag sorti du vocabulaire depuis est
// signalé, pas retiré d'office.

export const INHERITED_TAGS_KEY = 'contrat-tags-herites'

export function ContractTagsSection({
  spaceId,
  branchId,
  contract,
  editable,
}: {
  spaceId: string
  branchId: string
  contract: ContratDetail
  editable: boolean
}) {
  const { t } = useTranslation()
  const queryClient = useQueryClient()
  const [adding, setAdding] = useState('')
  const inherited = useQuery({
    queryKey: [INHERITED_TAGS_KEY, spaceId, branchId, contract.key],
    queryFn: () => api.getContratInheritedTags(spaceId, branchId, contract.key),
  })
  const save = useMutation({
    mutationFn: (tags: string[]) => api.saveContratTags(spaceId, branchId, contract.key, tags),
    onSuccess: async (saved) => {
      setAdding('')
      queryClient.setQueryData(['contrat', spaceId, branchId, contract.key], saved)
      await Promise.all(
        ['contrats', 'draft', 'draftChanges'].map((key) => queryClient.invalidateQueries({ queryKey: [key] })),
      )
    },
  })
  // Une fiche sans ces champs (serveur d'avant le ticket c4377242) : aucun tag, rien à proposer.
  const tags = contract.tags ?? []
  const vocabulary = contract.tag_vocabulary ?? []
  const placed = tags.map((x) => x.tag)
  const choices = vocabulary.filter((tag) => !placed.includes(tag))
  const inheritedTags = inherited.data?.tags ?? []
  const errors = [
    ...(save.error ? errorMessages(t, save.error) : []),
    ...(inherited.error ? errorMessages(t, inherited.error) : []),
  ]

  return (
    <section className="panel stack stack-tight" aria-label={t('contratTags')}>
      <h2 className="panel-label">{t('contratTags')}</h2>
      <ErrorList messages={errors} />
      {tags.length === 0 ? <p className="muted">{t('contratTagsNone')}</p> : null}
      {tags.length > 0 ? (
        <ul className="list-plain row" aria-label={t('contratTagsPlaced')}>
          {tags.map((x) => (
            <li key={x.tag} className="row">
              <span
                className={`raw-tag${x.known ? '' : ' raw-tag-unknown'}`}
                title={x.known ? undefined : t('contratTagUnknown')}
              >
                {x.tag}
                {x.known ? null : ' ⚠'}
              </span>
              {editable ? (
                <button
                  type="button"
                  className="btn-link small"
                  aria-label={t('contratTagRemove', { tag: x.tag })}
                  disabled={save.isPending}
                  onClick={() => save.mutate(placed.filter((tag) => tag !== x.tag))}
                >
                  ×
                </button>
              ) : null}
            </li>
          ))}
        </ul>
      ) : null}
      {editable ? (
        choices.length > 0 ? (
          <div className="row">
            <select
              className="select"
              aria-label={t('contratTagChoose')}
              value={adding}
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
              busyText={t('contratSaving')}
              disabled={!adding}
              onClick={() => save.mutate([...placed, adding])}
            >
              {t('contratTagAdd')}
            </BusyButton>
          </div>
        ) : (
          <p className="muted small">{vocabulary.length === 0 ? t('contratTagVocabularyEmpty') : t('contratTagAllPlaced')}</p>
        )
      ) : null}
      {inheritedTags.length > 0 ? (
        <div className="stack stack-tight">
          <h3 className="panel-label">{t('contratTagsInherited')}</h3>
          <p className="muted small">{t('contratTagsInheritedHint')}</p>
          <ul className="list-plain row" aria-label={t('contratTagsInherited')}>
            {inheritedTags.map((x) => (
              <li key={x.tag}>
                <span className="raw-tag inherited">{x.tag}</span>{' '}
                <span className="muted small">{t('contratTagFromVersions', { versions: x.versions.join(', ') })}</span>
              </li>
            ))}
          </ul>
        </div>
      ) : null}
    </section>
  )
}
