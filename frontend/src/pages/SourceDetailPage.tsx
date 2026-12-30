import { useEffect, useRef, useState } from 'react'
import { useQuery } from '@tanstack/react-query'
import { useTranslation } from 'react-i18next'
import { Link, Navigate, useNavigate, useParams, useSearchParams } from 'react-router'
import { api } from '../apiClient'
import type { CollectReport, SourceItem } from '../apiClient'
import { ErrorList } from '../components/ErrorList'
import { NoBranchNote } from '../components/NoBranchNote'
import { NoSpaceNote } from '../components/NoSpaceNote'
import { BusyButton } from '../components/BusyButton'
import { useSourceCollect } from '../useSourceCollect'
import { CollectChecklist } from '../components/CollectChecklist'
import { CollectErrorCause, splitScanMessage } from '../components/CollectErrorCause'
import { useWorkspace } from '../workspace'
import { useOpenedDocument } from '../search/recents'
import { exclusionsOf } from '../sourceExclusions'
import { SourceExclusions } from '../components/SourceExclusions'
import { SourceContractsSearch } from '../components/SourceContractsSearch'
import { SourceDiagramsSearch } from '../components/SourceDiagramsSearch'
import { WatchBadge, WatchPanel } from '../components/BranchWatch'
import { SOURCE_TYPES, connectionOutOfSpace } from '../sourceTypes'
import { connectionBlocked, useBlockedMessage } from '../components/PersonalSourceConnection'
import { useSpaceCapabilities } from '../spaceCapabilities'


const LINKABLE_TABS: string[] = ['overview', 'collectes', 'scan', 'manifeste']

type Tab =
  | 'overview'
  | 'collectes'
  | 'scan'
  | 'manifeste'
  | 'raw'

function sourceMeta(s: SourceItem, t: (k: string) => string): string {
  const p = s.parameters ?? {}
  if (s.type === 'git') {
    const excluded = exclusionsOf(p)
    const suffix = excluded.length > 0 ? ` · ${t('excludedDirsShort')} ${excluded.join(', ')}` : ''
    return `${s.slug} · Git · ${s.connection?.label ?? ''} · ${String(p.repository ?? '')} @ ${String(p.branch ?? '')}${suffix}`
  }
  if (s.type === 'dbt-cloud') {
    // Un environnement dbt : tous ses nœuds sont collectés (ticket 8871061f).
    return `${s.slug} · dbt Cloud · ${s.connection?.label ?? ''} · ${t('dbtEnvironmentShort')} ${String(p.environment_id ?? '')}`
  }
  if (s.type === 'salesforce') {
    // Une org n'a pas de base : tous ses objets sont collectés.
    return `${s.slug} · Salesforce · ${s.connection?.label ?? ''} · ${t('salesforceAllObjects')}`
  }
  return `${s.slug} · ${s.type} · ${s.connection?.label ?? ''} · ${String(p.database ?? '')}`
}

export function SourceDetailPage() {
  const { t } = useTranslation()
  const { slug = '' } = useParams()
  const navigate = useNavigate()
  // L'explorateur raw est un onglet de la page « Sources » : on l'ouvre sur
  // cette source plutôt que de dupliquer l'écran ici.
  const rawExplorerHref = `/sources?tab=raw&source=${encodeURIComponent(slug)}`
  const ws = useWorkspace()
  // L'onglet peut venir de l'adresse (?tab=scan…). Les anciens onglets Curation
  // et Revue n'existent plus : la curation se fait dans l'explorateur raw
  // (epic « Curation dans l'explorateur raw ») ; leurs liens y sont redirigés.
  const [searchParams] = useSearchParams()
  // Lien de l'indicateur « À mettre à jour » (ticket ccb505f1) : la source vit dans
  // l'espace nommé par ?espace=, qui devient l'espace de travail.
  // Appliqué une fois : changer ensuite d'espace dans l'en-tête reste possible.
  const askedSpace = searchParams.get('espace')
  const appliedSpace = useRef<string | null>(null)
  useEffect(() => {
    if (!askedSpace || appliedSpace.current === askedSpace) return
    if (!ws.spaces.some((s) => s.id === askedSpace)) return
    appliedSpace.current = askedSpace
    if (askedSpace !== ws.spaceId) ws.setSpace(askedSpace)
  }, [askedSpace, ws])
  const [tab, setTab] = useState<Tab | null>(() => {
    const asked = searchParams.get('tab')
    return asked && LINKABLE_TABS.includes(asked as Tab) ? (asked as Tab) : null
  })
  const [force, setForce] = useState(false)
  const [messages, setMessages] = useState<string[]>([])
  const [notice, setNotice] = useState('')

  const ready = !!ws.spaceId && !!ws.branchId
  const sources = useQuery({
    queryKey: ['sources', ws.spaceId, ws.branchId],
    queryFn: () => api.listSources(ws.spaceId as string, ws.branchId as string),
    enabled: ready,
    retry: false,
  })
  const source = sources.data?.sources.find((s) => s.slug === slug)
  useOpenedDocument(
    ws.spaceId,
    source ? { documentType: 'source', name: source.label || slug, url: `/sources/${encodeURIComponent(slug)}` } : null,
  )
  // Types que le serveur sait collecter (sources/manifest.py : git, DB_TYPES).
  // Les bases en étaient absentes : leur bouton restait grisé (917102e5).
  // Ticket 7fb154f5 : une connexion hors de l'espace est dite dès l'ouverture, et
  // « Collecter » reste grisé (le serveur la refuserait).
  const outOfSpace = !!source && connectionOutOfSpace(source)
  // Ticket 7ed258bb : connexion personnelle dont les paramètres ont changé hors d'Ossie, ou
  // dont le propriétaire n'a plus de droit sur l'espace : refusée à la collecte aussi.
  const blocked = connectionBlocked(source)
  const blockedMessage = useBlockedMessage()
  const collectable = !!source?.type && SOURCE_TYPES.includes(source.type) && !outOfSpace && !blocked
  const tabList: Tab[] = ['overview', 'collectes', 'scan', 'manifeste', 'raw']
  const effectiveTab: Tab = tab ?? 'collectes'

  // Collecte en tâche de fond : suivie par le serveur, elle survit à un rechargement.
  const collect = useSourceCollect(ws.spaceId, ws.branchId, slug)
  // Droits dans CET espace (ticket 86c29891), ceux des routes appelées : collecter et
  // arrêter, `sources:collect` ; modifier la source, `sources:declare`.
  const space = useSpaceCapabilities(ws.spaceId)
  const canCollect = space.can('sources:collect')
  const canDeclare = space.can('sources:declare')
  const report = collect.report

  const legacyTab = searchParams.get('tab')
  if (legacyTab === 'curation' || legacyTab === 'revue') {
    const target = new URLSearchParams({ tab: 'raw', source: slug })
    const object = searchParams.get('object')
    if (legacyTab === 'curation' && object) target.set('sel', object)
    return <Navigate to={`/sources?${target.toString()}`} replace />
  }

  if (!ready) {
    return (
      <main>
        {ws.spaceId ? <NoBranchNote spaceId={ws.spaceId} /> : <NoSpaceNote />}
      </main>
    )
  }

  return (
    <main>
      <div className="breadcrumb">
        {/* Gael, 15/12/2026 : « quand on est dans une source on n'a pas de bouton pour
            revenir en arrière dans la liste des sources ». */}
        {ws.spaces.find((s) => s.id === ws.spaceId)?.name} › <Link to="/sources">{t('navSources')}</Link> › {slug}
      </div>
      <div className="page-head">
        <div>
          <h1 className="page-title">
            {source?.ok ? source.label : slug} <WatchBadge watch={source?.watch} />
          </h1>
          {source?.ok ? <p className="page-sub mono">{sourceMeta(source, t)}</p> : null}
        </div>
        <div className="page-actions">
          {/* La case règle la collecte qui suit : elle va avec « Collecter » (route
              `collect`, `sources:collect`). */}
          {canCollect ? (
            <label className="row" style={{ gap: 6 }}>
              <input type="checkbox" checked={force} onChange={(e) => setForce(e.target.checked)} />
              {t('forceFullCollect')}
            </label>
          ) : null}
          {canDeclare && !source?.edit_locked ? (
            <Link to="/sources" className="btn">
              {t('editSource')}
            </Link>
          ) : null}
          {canCollect ? (
          <BusyButton
            type="button"
            className="btn btn-primary"
            busy={collect.running}
            busyText={
              collect.startedAt
                ? t('collectRunningSince', { time: new Date(collect.startedAt).toLocaleTimeString() })
                : t('collectRunning')
            }
            disabled={!collectable}
            onClick={() => {
              setMessages([])
              setNotice('')
              setTab('collectes')
              collect.start(force)
            }}
          >
            {t('collect')}
          </BusyButton>
          ) : null}
          {/* Décision de Gael (ticket 3abe7ca7) : une collecte figée (forge muette) ne bloque
              plus la source ; même droit que « Collecter ». Rien n'est inscrit. */}
          {canCollect && collect.running ? (
            <BusyButton
              type="button"
              className="btn"
              busy={collect.stopping}
              busyText={t('collectStopping')}
              onClick={() => collect.stop()}
            >
              {t('collectStop')}
            </BusyButton>
          ) : null}
        </div>
      </div>

      <div className="tabs">
        {tabList.map((id) => (
          <button
            key={id}
            type="button"
            className={`tab${effectiveTab === id ? ' active' : ''}`}
            onClick={() => (id === 'raw' ? navigate(rawExplorerHref) : setTab(id))}
          >
            {t(
              id === 'overview'
                ? 'sourceOverview'
                : id === 'collectes'
                  ? 'tabCollectes'
                  : id === 'scan'
                    ? 'tabScan'
                    : id === 'manifeste'
                      ? 'tabManifeste'
                      : 'tabRawExplorer',
            )}
          </button>
        ))}
      </div>

      {/* Sans doublon : une collecte déjà refusée pour la même raison (état gardé par le
          serveur) redirait le motif affiché d'emblée. */}
      {source?.edit_locked ? (
        <p className="info-note" role="status">
          {t('errors.source_personal_connection_locked', { owner: source.connection?.owner_label ?? '' })}
        </p>
      ) : null}
      <ErrorList
        messages={[
          ...new Set([
            ...(outOfSpace ? [t('errors.source_connection_not_in_space', { connection: source?.connection?.slug })] : []),
            ...(source && blocked ? [blockedMessage(source)] : []),
            ...messages,
            ...collect.messages,
          ]),
        ]}
      />
      {collect.progress && (collect.running || collect.state === 'failed' || collect.state === 'stopped') ? (
        <div className="page-section">
          <CollectChecklist
            steps={
              source?.type === 'git'
                ? ['download', 'scan', 'process', 'resolve', 'write']
                : ['download', 'process', 'resolve', 'write']
            }
            progress={collect.progress}
            sourceType={source?.type ?? ''}
          />
        </div>
      ) : null}
      {notice ? <p role="status">{notice}</p> : null}
      {collect.state === 'stopped' ? <p role="status">{t('collectStopped')}</p> : null}

      {effectiveTab === 'overview' ? (
        <div className="panel">
          <p className="panel-label">{t('sourceOverview')}</p>
          {source?.ok ? (
            <p className="mono">{sourceMeta(source, t)}</p>
          ) : (
            <p className="muted">{t('sourceInError')}</p>
          )}
        </div>
      ) : null}
      {effectiveTab === 'overview' && source?.ok && source.type === 'git' ? (
        <SourceExclusions
          spaceId={ws.spaceId as string}
          branchId={ws.branchId as string}
          source={source}
          onRecollect={() => {
            setTab('collectes')
            collect.start(false)
          }}
        />
      ) : null}
      {effectiveTab === 'overview' && source?.ok && source.type === 'git' ? (
        <WatchPanel
          target={{ kind: 'source', spaceId: ws.spaceId as string, branchId: ws.branchId as string, slug }}
        />
      ) : null}
      {effectiveTab === 'overview' && source?.ok && source.type === 'git' ? (
        <SourceContractsSearch
          spaceId={ws.spaceId as string}
          branchId={ws.branchId as string}
          source={source}
        />
      ) : null}
      {/* « Rechercher les diagrammes » (ticket ee2949c2), comme les contrats. */}
      {effectiveTab === 'overview' && source?.ok && source.type === 'git' ? (
        <SourceDiagramsSearch
          spaceId={ws.spaceId as string}
          branchId={ws.branchId as string}
          source={source}
        />
      ) : null}

      {effectiveTab === 'scan' ? (
        <ScanPanel spaceId={ws.spaceId as string} branchId={ws.branchId as string} slug={slug} />
      ) : null}

      {effectiveTab === 'manifeste' ? (
        <div className="panel">
          <p className="panel-label">{t('manifestTechTitle')}</p>
          <p className="muted">{t('manifestTechNote')}</p>
          {report ? (
            <p className="mono">
              {t('manifestEntries', { count: report.retained })}
            </p>
          ) : null}
        </div>
      ) : null}

      {/* Pas de panneau « Historique des collectes » (décision de Gael, ticket 26d6e7a4) : il
          lisait Git, où les collectes ne s'écrivent plus ; la base ne garde que la dernière. */}
      {effectiveTab === 'collectes' ? (
        <div className="stack">
          {report ? <ReportCard report={report} rawExplorerHref={rawExplorerHref} /> : null}
          {!report ? <div className="empty-note">{t('collectHint')}</div> : null}
        </div>
      ) : null}
    </main>
  )
}

/** Causes d'un arrêt imprévu (parseur, étape après les parseurs), ticket d9de1dd8. */
const CRASH_CAUSES = new Set(['plugin_crashed', 'step_crashed'])

export function ReportCard({
  report,
  rawExplorerHref,
}: {
  report: CollectReport
  rawExplorerHref: string
}) {
  const { t } = useTranslation()
  const notes = report.notes ?? []
  const usage = report.api_usage ?? null
  // Décision de Gael du 11/12/2026 (ticket 80ff1256) : un parseur ou une étape arrêté
  // sur une erreur imprévue rend la collecte « réussie avec erreurs » (le reste est
  // inscrit) ; les fichiers en erreur ordinaires ne comptent pas.
  const crashed = report.errors.some((e) => CRASH_CAUSES.has(e.cause))
  const step = (label: string, detail: string) => (
    <div style={{ marginBottom: 8 }}>
      <strong>{'✓ '}{label}</strong>
      <div className="muted small">
        {detail}
      </div>
    </div>
  )
  const counter = (n: number, label: string, danger = false) => (
    <div className={`pill${danger && n > 0 ? ' text-danger' : ''}`} style={{ padding: '8px 12px' }}>
      <strong style={{ fontSize: '1.1rem' }}>{n}</strong> {label}
    </div>
  )
  return (
    <div className="panel">
      <p className="panel-label">
        {t('latestCollection')}
        {crashed ? (
          <>
            {' '}
            <span className="pill text-danger" title={t('collectPartialHint')}>
              {t('collectPartial')}
            </span>
          </>
        ) : null}
      </p>
      {step(t('stepBranchUpToDate'), t('stepBranchUpToDateDetail'))}
      {/* Org Salesforce (ticket 8ee7db0e) : pas de commit, mais des appels d'API
          comptés sur le quota quotidien de l'org. */}
      {usage
        ? step(
            t('stepOrgRead'),
            usage.remaining === null || usage.limit === null
              ? t('stepOrgReadDetailUnknown', { count: usage.calls })
              : t('stepOrgReadDetail', { count: usage.calls, remaining: usage.remaining, limit: usage.limit }),
          )
        : step(t('stepSourceDescended'), t('stepSourceDescendedDetail', { commit: report.source_commit.slice(0, 7) }))}
      {step(
        t('stepRead'),
        t('stepReadDetail', { retained: report.retained, unchanged: report.unchanged, read: report.read }),
      )}
      {/* La collecte n'écrit que dans la base, jamais dans le brouillon (ticket 1e5b3664). */}
      {step(
        t('stepStored'),
        report.added + report.modified + report.deleted > 0 ? t('stepStoredDetail') : t('collectNoChange'),
      )}
      {usage?.stopped ? (
        <div className="info-note" role="status" style={{ margin: '12px 0' }}>
          <strong>
            {usage.refused
              ? t('collectQuotaRefused')
              : t('collectQuotaStopped', { percent: usage.reserve_percent })}
          </strong>{' '}
          {t('collectQuotaPending', { count: usage.pending })}
        </div>
      ) : null}
      <div className="row" style={{ margin: '12px 0' }}>
        {counter(report.added, t('cAdded'))}
        {counter(report.modified, t('cModified'))}
        {counter(report.deleted, t('cDeleted'))}
        {counter(report.unchanged, t('cUnchanged'))}
        {counter(report.errors.length, t('cErrors'), true)}
      </div>
      {report.errors.length > 0 ? (
        <table className="table">
          <thead>
            <tr>
              <th>{t('collectErrorFile')}</th>
              <th>{t('colCause')}</th>
            </tr>
          </thead>
          <tbody>
            {report.errors.map((e) => (
              <tr key={e.source}>
                <td className="mono">{e.source}</td>
                <td>
                  <CollectErrorCause cause={e.cause} detail={e.detail} />
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      ) : null}
      {notes.length > 0 ? (
        <section className="stack stack-tight" aria-label={t('collectNotesTitle')}>
          <p className="panel-label">{t('collectNotesTitle')}</p>
          <p className="muted small">{t('collectNotesIntro')}</p>
          <table className="table">
            <thead>
              <tr>
                <th>{t('collectErrorFile')}</th>
                <th>{t('colCause')}</th>
              </tr>
            </thead>
            <tbody>
              {notes.map((n, i) => (
                <tr key={`${n.source}-${n.cause}-${n.detail ?? ''}-${i}`}>
                  <td className="mono">{n.source}</td>
                  <td>
                    <CollectErrorCause cause={n.cause} detail={n.detail} />
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </section>
      ) : null}
      <div className="row" style={{ marginTop: 12 }}>
        <span className="btn btn-sm" aria-disabled="true" title={t('rawExplorerSoon')}>
          {t('viewDiff')}
        </span>
        <Link to={rawExplorerHref} className="btn btn-sm">
          {t('openRawExplorer')}
        </Link>
      </div>
    </div>
  )
}

const _STATUT_KEY: Record<string, string> = {
  'traité': 'statutTraite',
  'inchangé': 'statutInchange',
  erreur: 'statutErreur',
  'ignoré': 'statutIgnore',
  en_attente: 'statutEnAttente',
}

function ScanPanel({
  spaceId,
  branchId,
  slug,
}: {
  spaceId: string
  branchId: string
  slug: string
}) {
  const { t } = useTranslation()
  const scan = useQuery({
    queryKey: ['scan', spaceId, branchId, slug],
    queryFn: () => api.listSourceScan(spaceId, branchId, slug),
    retry: false,
  })
  const rows = scan.data?.fichiers ?? []
  return (
    <div className="panel">
      <p className="muted small">
        {t('scanIntro')}
      </p>
      {rows.length > 0 ? (
        <table className="table">
          <thead>
            <tr>
              <th>{t('colFile')}</th>
              <th>{t('colCible')}</th>
              <th>{t('colStatut')}</th>
              <th>{t('colCrc')}</th>
            </tr>
          </thead>
          <tbody>
            {rows.map((row) => (
              <tr key={row.path}>
                <td className="mono">{row.path}</td>
                <td className="mono">{row.cible}</td>
                <td>
                  {t(_STATUT_KEY[row.statut] ?? 'statutEnAttente')}
                  {row.message ? <CollectErrorCause {...splitScanMessage(row.message)} /> : null}
                </td>
                <td className="mono muted small">
                  {row.crc.slice(0, 10)}
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      ) : (
        <div className="empty-note">{t('noScan')}</div>
      )}
    </div>
  )
}
