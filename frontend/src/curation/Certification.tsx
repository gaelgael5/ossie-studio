import { useMutation, useQueryClient } from '@tanstack/react-query'
import { Link } from 'react-router-dom'
import { useTranslation } from 'react-i18next'
import { api } from '../apiClient'
import type { AssetCertification, CertificationChoice } from '../apiClient'
import { errorMessages } from '../errors'
import { ErrorList } from '../components/ErrorList'

// Certification d'un asset (ticket bee7bfb1, reste de 7f2cd9ef) : un niveau par asset,
// écrit comme tag `certification/…` dans `x-tags`. Un niveau restreint demande
// « Gouvernance : certifier » ; sans elle, sa carte est grisée avec un cadenas.

/** Badge du niveau, vers la page des certifications ; signale deux niveaux portés. */
export function CertificationBadge({ certification, link = true }: { certification: AssetCertification; link?: boolean }) {
  const { t } = useTranslation()
  const title = t('certBadgeTitle', { name: certification.name, rank: certification.rank })
  return (
    <>
      {link ? (
        <Link to="/governance/certifications" className="badge badge-ok" title={title}>
          {certification.name}
        </Link>
      ) : (
        <span className="badge badge-ok" title={title}>
          {certification.name}
        </span>
      )}
      {certification.conflict ? (
        <span className="small text-warn" title={t('certConflictHint')}>
          {t('certConflict')}
        </span>
      ) : null}
    </>
  )
}

export function CertificationPanel({
  spaceId,
  branchId,
  source,
  path,
  current,
  choices,
  canWrite,
  canCertify,
}: {
  spaceId: string
  branchId: string
  source: string
  path: string
  current: AssetCertification | null | undefined
  choices: CertificationChoice[]
  canWrite: boolean
  canCertify: boolean
}) {
  const { t } = useTranslation()
  const queryClient = useQueryClient()
  const assign = useMutation({
    mutationFn: (certification: string) => api.certifyAsset(spaceId, branchId, source, path, certification),
    onSuccess: () =>
      Promise.all(
        ['curationAsset', 'curationAssets', 'enrichment'].map((key) => queryClient.invalidateQueries({ queryKey: [key] })),
      ),
  })
  return (
    <section className="panel stack stack-tight" aria-label={t('certPanelTitle')}>
      <h3>{t('certPanelTitle')}</h3>
      {choices.length === 0 ? (
        <p className="muted">
          {t('certPanelNone')} <Link to="/governance/certifications">{t('certPanelDefine')}</Link>
        </p>
      ) : (
        <div className="row" role="radiogroup" aria-label={t('certPanelTitle')}>
          {choices.map((c) => {
            const locked = c.restricted && !canCertify
            const chosen = current?.id === c.id
            return (
              <button
                key={c.id}
                type="button"
                role="radio"
                aria-checked={chosen}
                className={`btn${chosen ? ' btn-primary' : ''}`}
                disabled={!canWrite || locked || assign.isPending}
                title={locked ? t('certRestrictedHint') : c.description}
                onClick={() => assign.mutate(chosen ? '' : c.id)}
              >
                {locked ? '🔒 ' : ''}
                {c.name} <span className="muted small">#{c.rank}</span>
              </button>
            )
          })}
          {current ? (
            <button type="button" className="btn btn-sm" disabled={!canWrite || assign.isPending} onClick={() => assign.mutate('')}>
              {t('certRemove')}
            </button>
          ) : null}
        </div>
      )}
      <p className="small muted">{t('certPanelHint')}</p>
      {current?.conflict ? <p className="small text-warn">{t('certConflictHint')}</p> : null}
      <ErrorList messages={assign.error ? errorMessages(t, assign.error) : []} />
    </section>
  )
}
