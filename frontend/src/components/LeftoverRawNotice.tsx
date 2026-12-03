import { useState } from 'react'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { useTranslation } from 'react-i18next'
import { api, sessionCapabilities } from '../apiClient'
import { errorMessages } from '../errors'
import { useSession } from '../hooks'
import { BusyButton } from './BusyButton'
import { ErrorList } from './ErrorList'

// Raw resté dans un dépôt d'avant l'epic « Raw hors du dépôt de travail » (ticket
// 1e5b3664). Raw vit en base : la collecte n'écrit plus sous `sources/<source>/raw/`,
// et rien ne lit plus ce qui y reste (index, validation, publication). L'avis le dit,
// et propose de le retirer : la suppression de tous ces dossiers va dans le brouillon,
// en un seul enregistrement, puis se publie comme le reste. Le bouton suit le droit
// qui ajoute ou supprime des dossiers de sources (`sources:declare`), comme celui des
// assets orphelins.

export function LeftoverRawNotice({ spaceId, branchId }: { spaceId: string; branchId: string }) {
  const { t } = useTranslation()
  const queryClient = useQueryClient()
  const session = useSession()
  const canWrite = sessionCapabilities(session.data).includes('sources:declare')
  const leftover = useQuery({
    queryKey: ['leftover-raw', spaceId, branchId],
    queryFn: () => api.listLeftoverRaw(spaceId, branchId),
  })
  const [asked, setAsked] = useState(false)
  const [removed, setRemoved] = useState<number | null>(null)
  const remove = useMutation({
    mutationFn: () => api.removeLeftoverRaw(spaceId, branchId),
    onSuccess: async (result) => {
      setAsked(false)
      setRemoved(result.removed)
      await Promise.all(
        ['leftover-raw', 'draft', 'readiness', 'publication-state', 'draftChanges'].map((key) =>
          queryClient.invalidateQueries({ queryKey: [key] }),
        ),
      )
    },
  })
  const files = leftover.data?.files ?? 0
  const sources = leftover.data?.sources ?? []
  if (files === 0) {
    return removed ? (
      <p role="status" className="info-note">
        {t('leftoverRawRemoved', { count: removed })}
      </p>
    ) : null
  }
  return (
    <div className="banner banner-warn stack stack-tight" role="status">
      <strong>{t('leftoverRawTitle', { count: files })}</strong>
      <span className="small">{t('leftoverRawHint')}</span>
      {canWrite && !asked ? (
        <div className="row">
          <button type="button" className="btn btn-sm" onClick={() => setAsked(true)}>
            {t('leftoverRawRemove')}
          </button>
        </div>
      ) : null}
      {asked ? (
        <div className="stack stack-tight" role="alertdialog" aria-label={t('leftoverRawRemove')}>
          <span className="small">{t('leftoverRawConfirm', { count: files })}</span>
          <ul className="list-plain small mono">
            {sources.map((s) => (
              <li key={s.source}>{t('leftoverRawSource', { source: s.source, count: s.files })}</li>
            ))}
          </ul>
          <ErrorList messages={remove.error ? errorMessages(t, remove.error) : []} />
          <div className="row">
            <BusyButton
              type="button"
              className="btn btn-sm btn-danger"
              busy={remove.isPending}
              busyText={t('leftoverRawRemoving')}
              onClick={() => remove.mutate()}
            >
              {t('leftoverRawRemoveConfirm')}
            </BusyButton>
            <button type="button" className="btn btn-sm" onClick={() => setAsked(false)}>
              {t('cancel')}
            </button>
          </div>
        </div>
      ) : null}
    </div>
  )
}
