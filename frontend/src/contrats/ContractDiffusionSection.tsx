import { useState } from 'react'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { useTranslation } from 'react-i18next'
import { api } from '../apiClient'
import type { ContratDetail, ContratDiffusion } from '../apiClient'
import { errorMessages } from '../errors'
import { formatDateTime } from '../format'
import { CopyButton } from '../components/CopyButton'
import { ErrorList } from '../components/ErrorList'
import { Dialog } from './FilesDialogs'

// Diffusion d'un contrat (ticket docflow a5207031, epic « Diffuser un contrat — PDF et lien
// public ») : Gael diffuse ses contrats à des partenaires sans compte Ossie par un lien.
// Décisions : toute personne qui a le lien l'ouvre sans compte ; un lien par contrat, qui
// ouvre la dernière version publiée (jamais un brouillon) ; désactivable ; réactiver crée
// un nouveau lien (un lien coupé parce qu'il a fuité ne revit jamais) ; créer et désactiver
// demandent « Contrats : diffuser ». Qui lit le contrat voit si un lien est actif, par qui
// et quand ; l'adresse, seulement avec le droit de diffuser.

export function diffusionQueryKey(spaceId: string, branchId: string, key: string) {
  return ['contrat-diffusion', spaceId, branchId, key]
}

export function ContractDiffusionSection({ spaceId, branchId, contract }: { spaceId: string; branchId: string; contract: ContratDetail }) {
  const { t, i18n } = useTranslation()
  const queryClient = useQueryClient()
  const queryKey = diffusionQueryKey(spaceId, branchId, contract.key)
  const state = useQuery({ queryKey, queryFn: () => api.getContratDiffusion(spaceId, branchId, contract.key) })
  const [asking, setAsking] = useState<'share' | 'unshare' | null>(null)
  const done = (next: ContratDiffusion) => {
    queryClient.setQueryData(queryKey, next)
    setAsking(null)
  }
  const share = useMutation({ mutationFn: () => api.shareContrat(spaceId, branchId, contract.key), onSuccess: done })
  const unshare = useMutation({ mutationFn: () => api.unshareContrat(spaceId, branchId, contract.key), onSuccess: done })

  const data = state.data
  const link = data?.link ?? null
  const url = link?.path ? `${window.location.origin}${link.path}` : ''
  return (
    <section className="panel stack stack-tight" aria-label={t('contratDiffusion')}>
      <h2 className="panel-label">{t('contratDiffusion')}</h2>
      <ErrorList messages={state.error ? errorMessages(t, state.error) : []} />
      {data && link ? (
        <p>
          {t('contratDiffusionActive', {
            by: link.created_by || t('contratDiffusionUnknownAuthor'),
            date: formatDateTime(link.created_at, i18n.language) ?? link.created_at,
          })}
        </p>
      ) : null}
      {data && !link ? <p className="muted">{data.published ? t('contratDiffusionNone') : t('contratDiffusionUnpublished')}</p> : null}
      {data?.can_share && link && url ? (
        <div className="row">
          <input className="input mono" readOnly value={url} aria-label={t('contratDiffusionUrl')} onFocus={(e) => e.currentTarget.select()} />
          <CopyButton text={url} />
          <a className="btn btn-sm" href={url} target="_blank" rel="noreferrer">
            {t('contratDiffusionOpen')}
          </a>
          <button type="button" className="btn btn-sm btn-danger" onClick={() => setAsking('unshare')}>
            {t('contratDiffusionUnshare')}
          </button>
        </div>
      ) : null}
      {data?.can_share && !link ? (
        <div className="row">
          <button type="button" className="btn btn-sm" disabled={!data.published} onClick={() => setAsking('share')}>
            {t('contratDiffusionShare')}
          </button>
        </div>
      ) : null}
      {asking === 'share' ? (
        <Dialog
          title={t('contratDiffusionShareTitle')}
          busy={share.isPending}
          canSave
          error={share.error}
          saveLabel={t('contratDiffusionShare')}
          onSave={() => share.mutate()}
          onClose={() => setAsking(null)}
        >
          <p>{t('contratDiffusionShareBody', { name: contract.name || contract.key })}</p>
        </Dialog>
      ) : null}
      {asking === 'unshare' ? (
        <Dialog
          title={t('contratDiffusionUnshareTitle')}
          busy={unshare.isPending}
          canSave
          error={unshare.error}
          saveLabel={t('contratDiffusionUnshare')}
          onSave={() => unshare.mutate()}
          onClose={() => setAsking(null)}
        >
          <p>{t('contratDiffusionUnshareBody')}</p>
        </Dialog>
      ) : null}
    </section>
  )
}
