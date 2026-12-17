import { useMemo } from 'react'
import { useQuery } from '@tanstack/react-query'
import { useTranslation } from 'react-i18next'
import { Link, useLocation, useNavigate, useSearchParams } from 'react-router-dom'
import { api } from '../apiClient'
import type { CollectedContract, ContratFormat } from '../apiClient'
import { errorMessages } from '../errors'
import { ErrorList } from '../components/ErrorList'
import { NoBranchNote } from '../components/NoBranchNote'
import { PageHeader, PageMain } from '../components/PageHeader'
import { ExposurePanel } from '../contrats/Exposure'
import { matchesBooleanQuery, parseBooleanQuery } from '../search/booleanQuery'
import { collectedFile } from './RawContractPage'
import { CONTRACT_EXPLORER_PATH, RETURN_PARAM } from './contractExplorerLink'
import { useWorkspace } from '../workspace'

// « Exploration des contrats » (menu Collecte, ticket 5f34499f). Gael, 15/12/2026 : « une
// page qui ne fait qu'explorer les contrats : les contrats trouvés et les contrats
// buildés ». Toutes les sources en un seul appel, exposition comprise : la page ne lance
// pas une requête par source ni par ligne. « Exposer… » est la fenêtre de l'explorateur
// raw, reprise telle quelle (`ExposurePanel`), jamais recopiée.

type Origin = 'all' | CollectedContract['origin']
type Exposed = 'all' | 'yes' | 'no'

/** Le lien vers l'explorateur raw d'une source, sur un contrat ouvert ou non. Un contrat
 * ouvert garde l'adresse de cette page, filtres compris, pour y revenir. */
function explorerHref(source: string, open?: string, back?: string): string {
  const params = new URLSearchParams({ tab: 'raw', source })
  if (open) params.set('open', open)
  if (open && back) params.set(RETURN_PARAM, back)
  return `/sources?${params.toString()}`
}

/** Un filtre de la page, gardé dans l'adresse : le retour depuis un contrat le retrouve. */
function useUrlFilter<T extends string>(key: string, fallback: T): [T, (value: T) => void] {
  const [params, setParams] = useSearchParams()
  const value = (params.get(key) as T | null) ?? fallback
  const set = (next: T) =>
    setParams(
      (current) => {
        const out = new URLSearchParams(current)
        if (next === fallback) out.delete(key)
        else out.set(key, next)
        return out
      },
      { replace: true },
    )
  return [value, set]
}

export function ContractExplorerPage() {
  const { t } = useTranslation()
  const ws = useWorkspace()
  if (!ws.spaceId || !ws.branchId) {
    return (
      <PageMain>
        {ws.spaceId ? <NoBranchNote spaceId={ws.spaceId} /> : <div className="empty-note">{t('noSpaceYet')}</div>}
      </PageMain>
    )
  }
  return <ContractExplorer spaceId={ws.spaceId} branchId={ws.branchId} />
}

export function ContractExplorer({ spaceId, branchId }: { spaceId: string; branchId: string }) {
  const { t } = useTranslation()
  const navigate = useNavigate()
  const location = useLocation()
  const [search, setSearch] = useUrlFilter<string>('q', '')
  const [origin, setOrigin] = useUrlFilter<Origin>('origine', 'all')
  const [format, setFormat] = useUrlFilter<ContratFormat | 'all'>('format', 'all')
  const [exposed, setExposed] = useUrlFilter<Exposed>('expose', 'all')
  const here = `${CONTRACT_EXPLORER_PATH}${location.search}`
  const list = useQuery({
    queryKey: ['raw-contracts-all', spaceId, branchId],
    queryFn: () => api.listCollectedContracts(spaceId, branchId),
    retry: false,
  })
  const contracts = useMemo(() => list.data?.contracts ?? [], [list.data])
  const formats = useMemo(() => [...new Set(contracts.map((c) => c.format))].sort(), [contracts])
  const showExposure = list.data?.exposures_visible ?? false
  // Opérateurs « & », « | », « ! » (ticket 8e48b01c) : la même lecture que la recherche
  // globale. Sans opérateur, chaque mot doit être présent, dans n'importe quel champ et
  // n'importe quel ordre : plus large que l'ancienne saisie lue d'un seul tenant, comme
  // le ticket l'accepte ; les guillemets redonnent la phrase exacte.
  const wanted = useMemo(() => parseBooleanQuery(search), [search])
  const shown = contracts.filter(
    (c) =>
      (origin === 'all' || c.origin === origin) &&
      (format === 'all' || c.format === format) &&
      (exposed === 'all' || (exposed === 'yes') === (c.exposures ?? []).length > 0) &&
      (!wanted ||
        matchesBooleanQuery(wanted, [c.source, c.source_label, c.exposure_path, c.origin_file, c.name])),
  )
  return (
    <PageMain>
      <PageHeader title={t('navContractExplorer')} subtitle={t('contractExplorerSubtitle')} />
      <ErrorList messages={list.error ? errorMessages(t, list.error) : []} />
      {list.isLoading ? (
        <p aria-busy="true">
          <span className="spinner" aria-hidden="true" /> {t('contractExplorerLoading')}
        </p>
      ) : list.isSuccess && contracts.length === 0 ? (
        <p className="empty-note">{t('contractExplorerEmpty')}</p>
      ) : list.isSuccess ? (
        <>
          <div className="panel carto-filters carto-object-filters">
            <div className="carto-filter-row">
              <input
                type="search"
                className="input carto-object-search"
                aria-label={t('contractExplorerSearch')}
                placeholder={t('contractExplorerSearch')}
                title={t('searchSyntaxHint')}
                value={search}
                onChange={(e) => setSearch(e.target.value)}
              />
              <Chips
                label={t('contractExplorerOrigin')}
                value={origin}
                options={['all', 'found', 'code'] as const}
                text={(v) => t(`contractExplorerOrigin_${v}`)}
                onChange={setOrigin}
              />
              <Chips
                label={t('contratFormat')}
                value={format}
                options={['all', ...formats] as const}
                text={(v) => (v === 'all' ? t('contratsAllFormats') : t(`contratFormatLabel.${v}`))}
                onChange={setFormat}
              />
              {showExposure ? (
                <Chips
                  label={t('contractExplorerExposed')}
                  value={exposed}
                  options={['all', 'yes', 'no'] as const}
                  text={(v) => t(`contractExplorerExposed_${v}`)}
                  onChange={setExposed}
                />
              ) : null}
              <span className="carto-object-count">{t('contractExplorerCount', { count: shown.length })}</span>
            </div>
          </div>
          {shown.length === 0 ? (
            <p className="empty-note">{t('contractExplorerNoMatch')}</p>
          ) : (
            // Un chemin de contrat est un seul mot très long : sans césure, il élargit le tableau
            // au-delà de l'écran et toute la page défile de côté (Gael, 17/12/2026, sur un portable).
            // Les chemins se coupent n'importe où ; ce qui reste trop large défile dans le cadre.
            <div className="table-wrap">
              <table className="table">
                <thead>
                  <tr>
                    <th>{t('contractExplorerColSource')}</th>
                    <th>{t('contractExplorerColName')}</th>
                    <th>{t('contractExplorerColPath')}</th>
                    <th>{t('contractExplorerOrigin')}</th>
                    <th>{t('contratFormat')}</th>
                    {showExposure ? <th>{t('contractExplorerExposed')}</th> : null}
                  </tr>
                </thead>
                <tbody>
                  {shown.map((c) => (
                    <tr
                      key={`${c.source}/${c.path}`}
                      className="row-clickable"
                      onClick={() => navigate(explorerHref(c.source, c.path, here))}
                    >
                      <td>
                        <Link to={explorerHref(c.source)} onClick={(e) => e.stopPropagation()}>
                          {c.source_label}
                        </Link>
                      </td>
                      <td>{c.name}</td>
                      <td className="contract-explorer-path">
                        <span className="mono small">{c.exposure_path}</span>
                        {c.origin === 'code' && c.origin_file ? (
                          <div className="muted small mono">{c.origin_file}</div>
                        ) : null}
                      </td>
                      <td>{t(`contractExplorerOrigin_${c.origin}`)}</td>
                      <td>{t(`contratFormatLabel.${c.format}`)}</td>
                      {showExposure ? (
                        // Les clics du panneau (badge, actions, fenêtre d'exposition rendue
                        // dans la cellule) n'ouvrent pas la ligne.
                        <td onClick={(e) => e.stopPropagation()}>
                          {(c.exposures ?? []).length === 0 ? (
                            <span className="muted small">{t('contractExplorerExposed_no')}</span>
                          ) : null}
                          <ExposurePanel
                            spaceId={spaceId}
                            branchId={branchId}
                            source={c.source}
                            path={c.exposure_path}
                            exposures={c.exposures ?? []}
                            target={{ kind: 'version', format: c.format, title: c.name, file: collectedFile(c.path) }}
                          />
                        </td>
                      ) : null}
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}
        </>
      ) : null}
    </PageMain>
  )
}

function Chips<T extends string>({
  label,
  value,
  options,
  text,
  onChange,
}: {
  label: string
  value: T
  options: readonly T[]
  text: (v: T) => string
  onChange: (v: T) => void
}) {
  return (
    <div className="carto-filter-group" role="group" aria-label={label}>
      {options.map((v) => (
        <button
          key={v}
          type="button"
          className={`curation-chip${value === v ? ' active' : ''}`}
          aria-pressed={value === v}
          onClick={() => onChange(v)}
        >
          {text(v)}
        </button>
      ))}
    </div>
  )
}
