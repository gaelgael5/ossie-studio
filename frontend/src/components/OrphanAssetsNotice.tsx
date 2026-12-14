import { useState } from 'react'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { useTranslation } from 'react-i18next'
import { api, sessionCapabilities } from '../apiClient'
import { errorMessages } from '../errors'
import { useSession } from '../hooks'
import { BusyButton } from './BusyButton'
import { ErrorList } from './ErrorList'

// Assets restés sous une source qui n'existe plus (ticket 014d0d80) : avant le ticket
// 74367161, supprimer une source gardait ses assets, et rien ne permettait de les
// retirer (Gael, une source Snowflake supprimée). Un bandeau par source, avec confirmation qui
// liste les fichiers ; la suppression va dans le brouillon. Affiché sur la page
// Publier et dans la Curation. Un asset dont seul le raw manque, sous une source qui
// existe encore, n'est pas concerné (il peut retrouver son raw à la recollecte).

export function OrphanAssetsNotice({ spaceId, branchId }: { spaceId: string; branchId: string }) {
  const { t } = useTranslation()
  const queryClient = useQueryClient()
  const session = useSession()
  const canWrite = sessionCapabilities(session.data).includes('sources:declare')
  const orphans = useQuery({
    queryKey: ['orphan-assets', spaceId, branchId],
    queryFn: () => api.listOrphanAssets(spaceId, branchId),
  })
  const [asked, setAsked] = useState<string | null>(null)
  const remove = useMutation({
    mutationFn: (slug: string) => api.deleteOrphanAssets(spaceId, branchId, slug),
    onSuccess: async () => {
      setAsked(null)
      await Promise.all(
        ['orphan-assets', 'draft', 'readiness', 'publication-state', 'curationAssets', 'sources'].map((key) =>
          queryClient.invalidateQueries({ queryKey: [key] }),
        ),
      )
    },
  })
  const sources = orphans.data?.sources ?? []
  if (sources.length === 0) return null
  return (
    <>
      {sources.map((o) => (
        <div key={o.source} className="banner banner-warn stack stack-tight" role="status">
          <strong>{t('orphanAssetsTitle', { source: o.source, count: o.files.length })}</strong>
          <span className="small">{t('orphanAssetsHint')}</span>
          {canWrite && asked !== o.source ? (
            <div className="row">
              <button type="button" className="btn btn-sm" onClick={() => setAsked(o.source)}>
                {t('orphanAssetsRemove')}
              </button>
            </div>
          ) : null}
          {asked === o.source ? (
            <div className="stack stack-tight" role="alertdialog" aria-label={t('orphanAssetsRemove')}>
              <span className="small">{t('orphanAssetsConfirm', { count: o.files.length })}</span>
              <ul className="list-plain small mono">
                {o.files.map((f) => (
                  <li key={f}>{f}</li>
                ))}
              </ul>
              <ErrorList messages={remove.error ? errorMessages(t, remove.error) : []} />
              <div className="row">
                <BusyButton
                  type="button"
                  className="btn btn-sm btn-danger"
                  busy={remove.isPending}
                  busyText={t('orphanAssetsRemoving')}
                  onClick={() => remove.mutate(o.source)}
                >
                  {t('orphanAssetsRemoveConfirm')}
                </BusyButton>
                <button type="button" className="btn btn-sm" onClick={() => setAsked(null)}>
                  {t('cancel')}
                </button>
              </div>
            </div>
          ) : null}
        </div>
      ))}
    </>
  )
}
