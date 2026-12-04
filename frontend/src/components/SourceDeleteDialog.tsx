import { useState } from 'react'
import { useMutation, useQuery } from '@tanstack/react-query'
import { useTranslation } from 'react-i18next'
import { Link } from 'react-router-dom'
import { api, sessionCapabilities } from '../apiClient'
import { useSession } from '../hooks'
import { ApiRequestError, errorMessages, isLostResponse } from '../errors'
import { BusyButton } from './BusyButton'
import { ErrorList } from './ErrorList'
import { IconButton } from './IconButton'

// Supprimer une source : la fenêtre dit d'abord ce qui en dépend (ticket 298a55a5,
// Gael : « à la suppression d'une source il faut faire le tour de l'application pour
// lister les impacts »). Les assets partent avec la source (ticket 74367161) ; les
// domaines qui s'y réfèrent seront signalés (avertissements). Un contrat marqué depuis
// cette source bloquerait la publication (ticket 8557af9d) : la case « Migrer les
// contrats liés », cochée par défaut, les copie d'abord dans l'espace Contrats — choix :
// cochée, car c'est le seul geste qui garde le contenu et laisse publier ; décochée, la
// publication sera refusée jusqu'à la migration ou au retrait de la version. La
// suppression va dans le brouillon ; le raw de la source, lui, quitte la base tout de
// suite, pour tout l'espace, et son code descendu est effacé (ticket 1e5b3664, décision
// de Gael) : annuler la suppression rend la source, qu'il faut alors recollecter. La
// fenêtre le dit.

export function SourceDeleteDialog({
  spaceId,
  branchId,
  slug,
  label,
  onClose,
  onDeleted,
  onRefresh,
}: {
  spaceId: string
  branchId: string
  slug: string
  label: string
  onClose: () => void
  onDeleted: () => void | Promise<void>
  /** Relit la liste des sources sans fermer la fenêtre (issue incertaine, ticket 00e3c301). */
  onRefresh?: () => void | Promise<void>
}) {
  const { t } = useTranslation()
  const session = useSession()
  const canMigrate = sessionCapabilities(session.data).includes('contrats:write')
  const [migrateFirst, setMigrateFirst] = useState(true)
  const impacts = useQuery({
    queryKey: ['source-impacts', spaceId, branchId, slug],
    queryFn: () => api.sourceImpacts(spaceId, branchId, slug),
  })
  const remove = useMutation({
    mutationFn: async () => {
      // Migrer avant de supprimer : le contenu raw est encore en base.
      for (const c of canMigrate && migrateFirst ? (impacts.data?.contracts ?? []) : []) {
        if (c.kind === 'version') await api.migrateContratVersion(spaceId, branchId, c.contract, c.item)
        else await api.migrateContratDocument(spaceId, branchId, c.contract, c.item)
      }
      await api.deleteSource(spaceId, branchId, slug)
    },
    onSuccess: async () => {
      await onDeleted()
      onClose()
    },
    // Ticket 00e3c301 : une réponse illisible (délai du proxy dépassé) ou une coupure
    // ne dit pas si la suppression a abouti, et une source déjà supprimée (second
    // essai) répond « introuvable » : dans ces cas, la liste est relue pour montrer
    // l'état réel au lieu de laisser recommencer sur une source qui n'existe plus.
    onError: async (error) => {
      const gone = error instanceof ApiRequestError && error.body.error === 'source_not_found'
      if (isLostResponse(error) || gone) await onRefresh?.()
    },
  })
  const data = impacts.data
  const enriched = data?.assets.filter((a) => a.enriched).length ?? 0
  const blocking = (data?.datasets.length ?? 0) > 0
  return (
    <div role="dialog" aria-label={t('sourceDeleteTitle', { name: label })} className="dialog-backdrop">
      <div className="panel dialog-panel stack">
        <div className="row dialog-head">
          <h2>{t('sourceDeleteTitle', { name: label })}</h2>
          <IconButton icon="close" label={t('close')} onClick={onClose} />
        </div>
        <ErrorList
          messages={impacts.error ? errorMessages(t, impacts.error) : remove.error ? errorMessages(t, remove.error) : []}
        />
        {impacts.isPending ? <p className="muted">{t('sourceDeleteLoading')}</p> : null}
        {data ? (
          <div className="stack">
            <p>{t('sourceDeleteIntro')}</p>
            {data.assets.length > 0 ? (
              <section className="stack stack-tight" aria-label={t('sourceDeleteAssets', { count: data.assets.length })}>
                <h3 className="carto-detail-title">
                  {t('sourceDeleteAssets', { count: data.assets.length })}
                  {enriched > 0 ? ` — ${t('sourceDeleteEnriched', { count: enriched })}` : ''}
                </h3>
                <ul className="list-plain small">
                  {data.assets.map((a) => (
                    <li key={a.path}>
                      <Link to={`/curation?source=${encodeURIComponent(slug)}&path=${encodeURIComponent(a.path)}`}>{a.path}</Link>
                      {a.enriched ? <span className="badge badge-warn"> {t('sourceDeleteEnrichedBadge')}</span> : null}
                    </li>
                  ))}
                </ul>
              </section>
            ) : null}
            {data.contracts.length > 0 ? (
              <section className="stack stack-tight" aria-label={t('sourceDeleteContracts', { count: data.contracts.length })}>
                <h3 className="carto-detail-title">{t('sourceDeleteContracts', { count: data.contracts.length })}</h3>
                <ul className="list-plain small">
                  {data.contracts.map((c) => (
                    <li key={`${c.contract}-${c.kind}-${c.item}`}>
                      <Link to={`/contrats/${encodeURIComponent(c.contract)}`}>{c.name}</Link> —{' '}
                      {t(`sourceDeleteContract_${c.kind}`, { item: c.item })}
                    </li>
                  ))}
                </ul>
                {canMigrate ? (
                  <label className="row small">
                    <input type="checkbox" checked={migrateFirst} onChange={(e) => setMigrateFirst(e.target.checked)} />
                    {t('sourceDeleteMigrate')}
                  </label>
                ) : null}
                {!canMigrate || !migrateFirst ? <p className="text-warn small">{t('sourceDeleteContractsBlock')}</p> : null}
              </section>
            ) : null}
            {data.datasets.length > 0 ? (
              <section className="stack stack-tight" aria-label={t('sourceDeleteDatasets', { count: data.datasets.length })}>
                <h3 className="carto-detail-title">{t('sourceDeleteDatasets', { count: data.datasets.length })}</h3>
                <ul className="list-plain small">
                  {data.datasets.map((d) => (
                    <li key={`${d.domain}-${d.dataset}`}>
                      <Link to={`/domaines/${encodeURIComponent(d.domain)}`}>{d.label}</Link> — {d.dataset}
                    </li>
                  ))}
                </ul>
              </section>
            ) : null}
            {blocking ? <p className="text-warn">{t('sourceDeleteBlockingHint')}</p> : null}
            <p className="muted small">{t('sourceDeleteDraftHint')}</p>
            <div className="row">
              <BusyButton
                type="button"
                className="btn btn-danger"
                busy={remove.isPending}
                busyText={t('sourceDeleteBusy')}
                onClick={() => remove.mutate()}
              >
                {t('sourceDeleteConfirm')}
              </BusyButton>
              <button type="button" className="btn" onClick={onClose}>
                {t('cancel')}
              </button>
            </div>
          </div>
        ) : null}
      </div>
    </div>
  )
}
