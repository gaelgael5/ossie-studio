import { useMutation, useQuery } from '@tanstack/react-query'
import { useTranslation } from 'react-i18next'
import { api } from '../apiClient'
import type { ContratVersionItem } from '../apiClient'
import { errorMessages } from '../errors'
import { BusyButton } from '../components/BusyButton'
import { useInvalidateContrats as useInvalidate } from './ContratDocumentView'
import { OPENABLE, OpenUrlLink, errorCode } from './UrlVersionDialog'

// Une version par URL dans la liste des versions (ticket 88b24cc4) : son URL, la date de
// la dernière récupération, un indicateur quand le contrat a changé sur le serveur, et
// « Rafraîchir » — pas de mise à jour automatique (décision de Gael).

// L'état de la copie se demande au serveur, qui relit l'URL : pas plus d'une fois par
// quart d'heure et par version, pour ne pas solliciter le serveur distant à chaque rendu.
const URL_STATE_STALE_MS = 15 * 60 * 1000

export function UrlOrigin({
  spaceId,
  branchId,
  contractKey,
  version,
}: {
  spaceId: string
  branchId: string
  contractKey: string
  version: ContratVersionItem
}) {
  const { t } = useTranslation()
  const state = useQuery({
    queryKey: ['contrat-url-state', spaceId, branchId, contractKey, version.name, version.fetched_at],
    queryFn: () => api.contratUrlState(spaceId, branchId, contractKey, version.name),
    staleTime: URL_STATE_STALE_MS,
    retry: false,
  })
  return (
    <div className="stack stack-tight">
      <span>
        {t('contratOriginUrl')}{' '}
        <a className="mono small" href={version.url} target="_blank" rel="noopener noreferrer">
          {version.url}
        </a>
      </span>
      {version.fetched_at ? (
        <span className="muted small">{t('contratUrlFetchedAt', { date: new Date(version.fetched_at).toLocaleString() })}</span>
      ) : null}
      {state.data?.state === 'changed' ? <span className="badge">{t('contratUrlChanged')}</span> : null}
      {state.data?.state === 'unreadable' ? <span className="muted small">{t('contratUrlNotDirect')}</span> : null}
    </div>
  )
}

export function RefreshUrlVersion({
  spaceId,
  branchId,
  contractKey,
  version,
  onDepositFile,
}: {
  spaceId: string
  branchId: string
  contractKey: string
  version: ContratVersionItem
  /** Contrat protégé : la personne dépose le fichier récupéré sur cette version. */
  onDepositFile: () => void
}) {
  const { t } = useTranslation()
  const invalidate = useInvalidate()
  const refresh = useMutation({
    mutationFn: () => api.refreshContratVersion(spaceId, branchId, contractKey, version.name),
    onSuccess: async (result) => {
      if (result.changed) await invalidate()
    },
  })
  const code = errorCode(refresh.error)
  return (
    <span className="stack stack-tight">
      <BusyButton type="button" className="btn btn-sm" busy={refresh.isPending} busyText={t('contratUrlRefreshing')} onClick={() => refresh.mutate()}>
        {t('contratUrlRefresh')}
      </BusyButton>
      {refresh.data ? (
        <span className="muted small" role="status">
          {refresh.data.changed ? t('contratUrlRefreshed') : t('contratUrlUnchanged')}
        </span>
      ) : null}
      {refresh.error ? <span className="text-danger small">{errorMessages(t, refresh.error).join(' ')}</span> : null}
      {code !== null && OPENABLE.includes(code) && version.url ? (
        <span className="row">
          <OpenUrlLink url={version.url} />
          <button type="button" className="btn btn-sm" onClick={onDepositFile}>
            {t('contratUrlDepositFile')}
          </button>
        </span>
      ) : null}
    </span>
  )
}
