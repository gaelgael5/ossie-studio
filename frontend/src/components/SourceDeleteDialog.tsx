import { useState } from 'react'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { useTranslation } from 'react-i18next'
import { Link } from 'react-router-dom'
import { api, sessionCapabilities } from '../apiClient'
import type { SourceImpacts } from '../apiClient'
import { DATASET, UPDATE, useKindRights } from '../kindRights'
import { useSession } from '../hooks'
import { ApiRequestError, errorMessages, isLostResponse } from '../errors'
import { BusyButton } from './BusyButton'
import { ErrorList } from './ErrorList'
import { IconButton } from './IconButton'

// Supprimer une source : la fenêtre dit d'abord ce qui en dépend (ticket 298a55a5,
// Gael : « à la suppression d'une source il faut faire le tour de l'application pour
// lister les impacts »). Les assets partent avec la source (ticket 74367161). Les
// datasets de domaine tirés d'un asset peuvent devenir des datasets manuels (ticket
// f131a8a5, Gael : « on demande si on veut transformer les asset en dataset ») : une case
// par asset, cochée d'avance — sans elle, le travail du domaine pointerait vers un asset
// absent, en lecture seule. Les cases demandent le droit de modifier les datasets (le
// serveur le vérifie aussi) ; un dataset non transformé est signalé (avertissement). Un
// contrat marqué depuis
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
  const canConvert = useKindRights(spaceId)(DATASET, UPDATE)
  // Les assets décochés : tout est coché d'avance (choix de Gael, 10/12/2026).
  const [kept, setKept] = useState<Set<string>>(() => new Set())
  const queryClient = useQueryClient()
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
      await api.deleteSource(spaceId, branchId, slug, converted)
    },
    onSuccess: async () => {
      // Des domaines ont pu changer : leurs datasets ne sont plus dérivés.
      if (converted.length > 0)
        await Promise.all(['domains', 'domain'].map((key) => queryClient.invalidateQueries({ queryKey: [key] })))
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
  const groups = datasetGroups(data?.datasets ?? [], canConvert)
  const converted = groups.filter((g) => g.convertible && !kept.has(g.asset)).map((g) => g.asset)
  // Seuls les datasets qui restent tirés d'un asset absent seront signalés.
  const blocking = groups.some((g) => !g.convertible || kept.has(g.asset))
  const toggle = (asset: string, on: boolean) =>
    setKept((prev) => {
      const next = new Set(prev)
      if (on) next.delete(asset)
      else next.add(asset)
      return next
    })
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
                {groups.some((g) => g.convertible) ? <p className="small">{t('sourceDeleteConvertIntro')}</p> : null}
                <ul className="list-plain small stack stack-tight">
                  {groups.map((g) => (
                    <li key={`${g.convertible}-${g.asset}`}>
                      {g.convertible ? (
                        <label className="row">
                          <input type="checkbox" checked={!kept.has(g.asset)} onChange={(e) => toggle(g.asset, e.target.checked)} />
                          {t('sourceDeleteConvert', { asset: g.asset })}
                        </label>
                      ) : null}
                      <ul className="list-plain" style={g.convertible ? { paddingLeft: '1.6rem' } : undefined}>
                        {g.datasets.map((d) => (
                          <li key={`${d.domain}-${d.dataset}`}>
                            <Link to={`/domaines/${encodeURIComponent(d.domain)}`}>{d.label}</Link> — {d.dataset}
                          </li>
                        ))}
                      </ul>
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

type ImpactDataset = SourceImpacts['datasets'][number]

interface DatasetGroup {
  asset: string
  /** Une case est proposée : datasets dérivés de cet asset, et droit de les modifier. */
  convertible: boolean
  datasets: ImpactDataset[]
}

/** Les datasets regroupés par asset (Gael : « asset par asset ») : un asset peut
 *  alimenter plusieurs domaines, une seule case les transforme tous. Ceux qu'on ne peut
 *  pas transformer forment un groupe sans case, à la fin. */
function datasetGroups(datasets: ImpactDataset[], canConvert: boolean): DatasetGroup[] {
  const groups = new Map<string, DatasetGroup>()
  const rest: ImpactDataset[] = []
  for (const d of datasets) {
    if (!canConvert || !d.convertible) {
      rest.push(d)
      continue
    }
    const group = groups.get(d.asset) ?? { asset: d.asset, convertible: true, datasets: [] }
    group.datasets.push(d)
    groups.set(d.asset, group)
  }
  const out = [...groups.values()]
  if (rest.length > 0) out.push({ asset: '', convertible: false, datasets: rest })
  return out
}
