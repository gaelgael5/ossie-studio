import { type ReactNode, useEffect, useMemo, useRef, useState } from 'react'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { useTranslation } from 'react-i18next'
import type { TFunction } from 'i18next'
import { Link, useNavigate, useSearchParams } from 'react-router'
import { api } from '../apiClient'
import type { SourceInput, SourceItem, SourceOwnedContract } from '../apiClient'
import { errorMessages, translateError } from '../errors'
import { ErrorList } from '../components/ErrorList'
import { SourceDeleteDialog } from '../components/SourceDeleteDialog'
import { LabelSlugFields, useLabelSlug } from '../components/LabelSlugFields'
import { NoBranchNote } from '../components/NoBranchNote'
import { NoSpaceNote } from '../components/NoSpaceNote'
import { Combobox } from '../components/Combobox'
import { useWorkspace } from '../workspace'
import { ASSET, RULES, useKindRights } from '../kindRights'
import { useSpaceCapabilities } from '../spaceCapabilities'
import { RawExplorer } from './RawExplorer'
import { exclusionsOf, parseExclusionInput } from '../sourceExclusions'
import { SchemaPicker } from '../components/SchemaPicker'
import { TriRulesEditor, useTriRules } from '../components/TriRulesEditor'
import { ContractNamingTab, namingDraftOf, namingInManifest, namingOf } from '../components/ContractNamingTab'
import { OwnerField } from '../contrats/ContractOwnerSection'
import { SourceOwnerContracts } from '../contrats/SourceOwnerContracts'
import { ClassBadges } from '../components/ClassBadges'
import { useReadingMode } from '../readingMode'
import { IconButton } from '../components/IconButton'
import { WatchBadge } from '../components/BranchWatch'
import { ConnectionPlaces } from '../components/ConnectionPlaces'
import { OutsideSpaceNote, connectionOutsideSpace } from '../components/OutsideSpaceConnection'
import {
  connectionBlocked,
  explorable,
  sourceConnectionChoices,
  useBlockedMessage,
  useChoiceLabel,
} from '../components/PersonalSourceConnection'
import { refreshAfterDraftWrite } from '../draftRefresh'
import { SOURCE_TYPES, connectionOutOfSpace } from '../sourceTypes'

// Choix « liste propre à cette source » d'une source d'avant les profils de parsing.
const OWN_PARSERS = '__own__'

function asList(value: unknown): string[] {
  return Array.isArray(value) ? value.filter((v): v is string => typeof v === 'string') : []
}

function whatIsRead(source: SourceItem, t: TFunction): string {
  const read = whatIsReadBase(source, t)
  const rules = source.triage_count ?? 0
  const withRules = rules > 0 ? `${read} · ${t('triageCountShort', { count: rules })}` : read
  // Préréglage de nommage supprimé à la main : signalé sur la source (ticket 369cfbd2).
  const withNaming = source.naming_preset_missing ? `${withRules} · ${t('namingPresetMissingShort')}` : withRules
  // Propriétaire disparu ou d'un type décoché depuis : signalé, jamais retiré (ticket 83d5fc46).
  return source.owner_problem ? `${withNaming} · ${t(`sourceOwnerProblemShort_${source.owner_problem}`)}` : withNaming
}

function whatIsReadBase(source: SourceItem, t: (k: string) => string): string {
  const p = source.parameters ?? {}
  if (source.type === 'git') {
    const dirs = asList(p.directories)
    const where = dirs.length > 0 ? dirs.join(', ') : t('wholeRepo')
    const excluded = exclusionsOf(p)
    const suffix = excluded.length > 0 ? ` · ${t('excludedDirsShort')} ${excluded.join(', ')}` : ''
    return `${String(p.repository ?? '')} @ ${String(p.branch ?? '')} · ${where}${suffix}`
  }
  if (source.type === 'salesforce') {
    // Une org est collectée en entier : le tri se fait en curation.
    return t('salesforceAllObjects')
  }
  if (source.type === DBT_CLOUD) {
    // Un environnement dbt est collecté en entier (ticket 8871061f).
    return `${t('dbtEnvironmentShort')} ${String(p.environment_id ?? '')} · ${t('dbtAllNodes')}`
  }
  const schemas = asList(p.schemas)
  return schemas.length > 0 ? `${String(p.database ?? '')} · ${schemas.join(', ')}` : String(p.database ?? '')
}

type SourceKind = 'git' | 'sql' | 'salesforce' | 'dbt'
type Editing = { kind: SourceKind; source?: SourceItem } | null

function kindOf(source: SourceItem): SourceKind {
  if (source.type === 'git') return 'git'
  if (source.type === DBT_CLOUD) return 'dbt'
  return source.type === 'salesforce' ? 'salesforce' : 'sql'
}

const DBT_CLOUD = 'dbt-cloud'
// Les moteurs qui ne sont pas des bases SQL : leurs connexions ne servent pas à une source SQL.
const NOT_SQL = new Set(['salesforce', DBT_CLOUD])

// Réserve de quota par défaut d'une source Salesforce (sources/salesforce_org.py).
const DEFAULT_QUOTA_RESERVE = 10

export function SourcesPage() {
  const { t } = useTranslation()
  const ws = useWorkspace()
  const navigate = useNavigate()
  const queryClient = useQueryClient()
  const [menuOpen, setMenuOpen] = useState(false)
  const [editing, setEditing] = useState<Editing>(null)
  // Boutons d'écriture selon les droits dans CET espace (ticket 86c29891), comme le serveur :
  // déclarer, modifier, supprimer une source demandent `sources:declare`, la collecter
  // `sources:collect`. Masqués tant que les droits de l'espace ne sont pas lus.
  const space = useSpaceCapabilities(ws.spaceId)
  const canDeclare = space.can('sources:declare')
  const canCollect = space.can('sources:collect')
  const blockedMessage = useBlockedMessage()
  // L'onglet vit dans l'adresse (?tab=raw) : un lien vers l'explorateur, ouvert
  // sur une source et un dossier, se partage et se rouvre tel quel.
  const [searchParams, setSearchParams] = useSearchParams()
  const rawTab = searchParams.get('tab') === 'raw'
  // Mode lecture (4e287004) : sur l'explorateur, l'en-tête et les onglets se
  // replient ; l'explorateur garde sa barre (fil d'Ariane, vues, « Déplier »).
  const folded = useReadingMode() && rawTab

  const key = ['sources', ws.spaceId, ws.branchId]
  const sources = useQuery({
    queryKey: key,
    queryFn: () => api.listSources(ws.spaceId as string, ws.branchId as string),
    enabled: !!ws.spaceId && !!ws.branchId,
    retry: false,
  })
  // Déclarer ou modifier écrit le manifeste dans le brouillon : son compteur aussi (ticket aa63e0f2).
  const invalidate = () => refreshAfterDraftWrite(queryClient, ['sources'])
  // « Déclarer et collecter » (popups Git et SQL) : la collecte part en tâche de
  // fond côté serveur ; la page de la source suit son état à l'ouverture.
  const declaredCollect = async (slug: string) => {
    setEditing(null)
    await invalidate()
    void api
      .collectSource(ws.spaceId as string, ws.branchId as string, slug, false)
      .catch(() => undefined)
      .finally(() => void queryClient.invalidateQueries({ queryKey: ['collect-status'] }))
    await queryClient.invalidateQueries({ queryKey: ['collect-status'] })
    navigate(`/sources/${slug}`)
  }
  // Schémas de classification, pour colorer le niveau de chaque source (ticket
  // 5e8680d7). Sans droit de lecture de la gouvernance, le niveau s'affiche en texte.
  const hasClassification = (sources.data?.sources ?? []).some((s) => (s.classification ?? []).length > 0)
  const schemes = useQuery({
    queryKey: ['schemes'],
    queryFn: api.listSchemes,
    enabled: hasClassification,
    retry: false,
  })

  // Suppression par la fenêtre qui liste ce qui dépend de la source (ticket 298a55a5).
  const [deleting, setDeleting] = useState<{ slug: string; label: string } | null>(null)
  const afterDelete = async () => {
    await Promise.all(
      ['sources', 'draft', 'curationAssets', 'orphan-assets', 'publication-state'].map((k) =>
        queryClient.invalidateQueries({ queryKey: [k] }),
      ),
    )
  }

  if (ws.spaces.length === 0) {
    return (
      <Frame>
        <NoSpaceNote />
      </Frame>
    )
  }
  if (!ws.branchId) {
    return (
      <Frame>
        <NoBranchNote spaceId={ws.spaceId} />
      </Frame>
    )
  }

  const list = sources.data?.sources ?? []

  return (
    <Frame>
      {folded ? null : (
      <>
      <div className="page-head">
        <div>
          <div className="breadcrumb">
            {ws.spaces.find((s) => s.id === ws.spaceId)?.name} ›{' '}
            {ws.branches.find((b) => b.id === ws.branchId)?.label}
          </div>
          <h1 className="page-title">{t('navSources')}</h1>
          <p className="page-sub">{t('sourcesSubtitle')}</p>
        </div>
        <div className="page-actions">
          {canDeclare ? (
            <div className="topnav-dropdown">
              <button
                type="button"
                className="btn btn-primary"
                onClick={() => setMenuOpen((v) => !v)}
                aria-haspopup="true"
                aria-expanded={menuOpen}
              >
                {t('sourcesDeclare')}
                {' ▾'}
              </button>
              {menuOpen ? (
                <div className="topnav-dropdown-menu" role="menu" style={{ left: 'auto', right: 0, minWidth: 260 }}>
                  <button
                    type="button"
                    className="btn btn-sm"
                    style={{ margin: 4, textAlign: 'left' }}
                    onClick={() => {
                      setMenuOpen(false)
                      setEditing({ kind: 'git' })
                    }}
                  >
                    {t('sourceTypeGit')}
                  </button>
                  <button
                    type="button"
                    className="btn btn-sm"
                    style={{ margin: 4, textAlign: 'left' }}
                    onClick={() => {
                      setMenuOpen(false)
                      setEditing({ kind: 'sql' })
                    }}
                  >
                    {t('sourceTypeSql')}
                  </button>
                  <button
                    type="button"
                    className="btn btn-sm"
                    style={{ margin: 4, textAlign: 'left' }}
                    onClick={() => {
                      setMenuOpen(false)
                      setEditing({ kind: 'salesforce' })
                    }}
                  >
                    {t('sourceTypeSalesforce')}
                  </button>
                  <button
                    type="button"
                    className="btn btn-sm"
                    style={{ margin: 4, textAlign: 'left' }}
                    onClick={() => {
                      setMenuOpen(false)
                      setEditing({ kind: 'dbt' })
                    }}
                  >
                    {t('sourceTypeDbtCloud')}
                  </button>
                </div>
              ) : null}
            </div>
          ) : null}
        </div>
      </div>

      <div className="tabs" role="tablist">
        <button
          type="button"
          role="tab"
          aria-selected={!rawTab}
          className={`tab${rawTab ? '' : ' active'}`}
          onClick={() => setSearchParams({})}
        >
          {t('tabSourcesDeclared')}
        </button>
        <button
          type="button"
          role="tab"
          aria-selected={rawTab}
          className={`tab${rawTab ? ' active' : ''}`}
          onClick={() => setSearchParams({ tab: 'raw' })}
        >
          {t('tabRawExplorer')}
        </button>
      </div>
      </>
      )}


      {rawTab ? (
        <RawExplorer
          spaceId={ws.spaceId as string}
          branchId={ws.branchId as string}
          spaceName={ws.spaces.find((s) => s.id === ws.spaceId)?.name ?? ''}
        />
      ) : (
        <>
          <div className="panel">
            {list.length > 0 ? (
              <table className="table">
                <thead>
                  <tr>
                    <th>{t('colSource')}</th>
                    <th>{t('colTypeConnexion')}</th>
                    <th>{t('colWhatRead')}</th>
                    <th>{t('colState')}</th>
                    <th aria-label={t('colActions')} />
                  </tr>
                </thead>
                <tbody>
                  {list.map((source) => (
                    // Toute la ligne ouvre la source (demande de Gael du 24/11) ; les
                    // liens et boutons de la ligne gardent leur propre action.
                    <tr
                      key={source.slug}
                      className={source.ok ? 'row-clickable' : undefined}
                      onClick={(e) => {
                        if (!source.ok || (e.target as HTMLElement).closest('a, button, input, select')) return
                        navigate(`/sources/${source.slug}`)
                      }}
                    >
                      <td>
                        {source.ok ? (
                          <>
                            <Link to={`/sources/${source.slug}`} className="link-strong">
                              {source.label}
                            </Link>
                            <div className="muted mono small">
                              {source.slug}
                            </div>
                            {(source.classification ?? []).map((c) => {
                              const scheme = schemes.data?.schemes.find((sc) => sc.id === c.scheme)
                              return scheme ? (
                                <ClassBadges key={c.scheme} scheme={scheme} values={c.values} declared={false} />
                              ) : (
                                <span key={c.scheme} className="pill">
                                  {c.values.join(', ')}
                                </span>
                              )
                            })}
                          </>
                        ) : (
                          <span className="mono">{source.slug}</span>
                        )}
                      </td>
                      <td>
                        {source.ok ? (
                          <>
                            {source.type}
                            <div className={connectionOutOfSpace(source) ? 'muted small mono' : 'muted small'}>
                              {/* Ticket afb659c1 : une connexion personnelle se dit avec son
                                  propriétaire. */}
                              {connectionOutOfSpace(source)
                                ? source.connection?.slug
                                : source.connection?.personal
                                  ? [t('connectionPersonalMark'), source.connection.owner_label]
                                      .filter(Boolean)
                                      .join(' · ')
                                  : source.connection?.label}
                            </div>
                          </>
                        ) : (
                          <span className="muted">—</span>
                        )}
                      </td>
                      <td className="muted">{source.ok ? whatIsRead(source, t) : ''}</td>
                      <td>
                        {/* Ticket 7fb154f5 : une connexion hors de l'espace rend la source
                            impossible à collecter ; elle n'est pas « Valide ». */}
                        {connectionOutOfSpace(source) ? (
                          <span className="text-danger">
                            {t('sourceConnectionNotInSpace', { slug: source.connection?.slug })}
                          </span>
                        ) : connectionBlocked(source) ? (
                          <span className="text-danger">{blockedMessage(source)}</span>
                        ) : source.ok ? (
                          <div className="row">
                            <span className="pill text-ok">
                              {t('sourceValid')}
                            </span>
                            <WatchBadge watch={source.watch} />
                          </div>
                        ) : (
                          <span className="text-danger">
                            {t(`fields.${source.error}`, {
                              defaultValue: t('sourceInError'),
                            })}
                          </span>
                        )}
                      </td>
                      <td>
                        <div className="row">
                          {canCollect &&
                          source.ok &&
                          !connectionOutOfSpace(source) &&
                          !connectionBlocked(source) &&
                          SOURCE_TYPES.includes(source.type ?? '') ? (
                            <Link to={`/sources/${source.slug}`} className="btn btn-sm btn-primary">
                              {t('collect')}
                            </Link>
                          ) : null}
                          {/* Ticket 7ed258bb : la connexion personnelle d'une autre personne ;
                              seuls elle et les administrateurs modifient la source. */}
                          {canDeclare && source.edit_locked ? (
                            <span
                              className="muted small"
                              title={t('errors.source_personal_connection_locked', {
                                owner: source.connection?.owner_label ?? '',
                              })}
                            >
                              {t('sourceReadOnly')}
                            </span>
                          ) : null}
                          {canDeclare && source.ok && !source.edit_locked ? (
                            <button
                              type="button"
                              className="btn btn-sm"
                              onClick={() => setEditing({ kind: kindOf(source), source })}
                            >
                              {t('editSource')}
                            </button>
                          ) : null}
                          {canDeclare && !source.edit_locked ? (
                            <button
                              type="button"
                              className="btn btn-sm btn-danger"
                              onClick={() => setDeleting({ slug: source.slug, label: source.label || source.slug })}
                            >
                              {t('delete')}
                            </button>
                          ) : null}
                        </div>
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            ) : (
              <div className="empty-note">{t('noSources')}</div>
            )}
          </div>

          <div className="info-note" style={{ marginTop: 16 }}>
            {t('sourceSecretNote')}
          </div>
        </>
      )}

      {deleting && ws.spaceId && ws.branchId ? (
        <SourceDeleteDialog
          spaceId={ws.spaceId}
          branchId={ws.branchId}
          slug={deleting.slug}
          label={deleting.label}
          onClose={() => setDeleting(null)}
          onDeleted={afterDelete}
          onRefresh={invalidate}
        />
      ) : null}
      {editing?.kind === 'git' ? (
        <GitSourceModal
          spaceId={ws.spaceId as string}
          branchId={ws.branchId as string}
          source={editing.source}
          orgs={(sources.data?.sources ?? []).filter((s) => s.type === 'salesforce')}
          onClose={() => setEditing(null)}
          onSaved={async () => {
            setEditing(null)
            await invalidate()
          }}
          onDeclaredCollect={declaredCollect}
        />
      ) : null}
      {editing?.kind === 'sql' ? (
        <SqlSourceModal
          spaceId={ws.spaceId as string}
          branchId={ws.branchId as string}
          source={editing.source}
          onClose={() => setEditing(null)}
          onSaved={async () => {
            setEditing(null)
            await invalidate()
          }}
          onDeclaredCollect={declaredCollect}
        />
      ) : null}
      {editing?.kind === 'dbt' ? (
        <DbtSourceModal
          spaceId={ws.spaceId as string}
          branchId={ws.branchId as string}
          source={editing.source}
          onClose={() => setEditing(null)}
          onSaved={async () => {
            setEditing(null)
            await invalidate()
          }}
          onDeclaredCollect={declaredCollect}
        />
      ) : null}
      {editing?.kind === 'salesforce' ? (
        <SalesforceSourceModal
          spaceId={ws.spaceId as string}
          branchId={ws.branchId as string}
          source={editing.source}
          onClose={() => setEditing(null)}
          onSaved={async () => {
            setEditing(null)
            await invalidate()
          }}
          onDeclaredCollect={declaredCollect}
        />
      ) : null}
    </Frame>
  )
}

function Frame({ children }: { children: ReactNode }) {
  return <main>{children}</main>
}

function Modal({
  title,
  onClose,
  children,
  footer,
}: {
  title: string
  onClose: () => void
  children: ReactNode
  footer: ReactNode
}) {
  return (
    <div
      role="dialog"
      aria-label={title}
      style={{
        position: 'fixed',
        inset: 0,
        background: 'rgba(15,27,45,0.5)',
        display: 'flex',
        alignItems: 'flex-start',
        justifyContent: 'center',
        padding: 24,
        zIndex: 50,
        overflow: 'auto',
      }}
    >
      <div className="panel" style={{ width: 'min(960px, 100%)', marginTop: 24 }}>
        <div className="row" style={{ justifyContent: 'space-between', marginBottom: 12 }}>
          <h2 style={{ margin: 0 }}>{title}</h2>
          <IconButton icon="close" label="close" onClick={onClose} />
        </div>
        {children}
        <div className="row" style={{ justifyContent: 'flex-end', marginTop: 16 }}>
          {footer}
        </div>
      </div>
    </div>
  )
}

function ManifestPreview({ manifest }: { manifest: Record<string, unknown> }) {
  const { t } = useTranslation()
  const lines = Object.entries(manifest).map(([k, v]) => {
    if (v && typeof v === 'object') {
      const inner = Object.entries(v as Record<string, unknown>)
        .map(([ik, iv]) => `  ${ik}: ${Array.isArray(iv) ? `[${iv.join(', ')}]` : String(iv)}`)
        .join('\n')
      return `${k}:\n${inner}`
    }
    return `${k}: ${String(v)}`
  })
  return (
    <div>
      <p className="panel-label">{t('manifestPreview')}</p>
      <pre
        className="mono"
        style={{
          background: 'var(--ink-bg)',
          color: 'var(--ink-fg-soft)',
          padding: 14,
          borderRadius: 'var(--radius)',
          overflow: 'auto',
          // Revient à la ligne : une longue liste de parseurs ne doit pas
          // élargir la colonne au-delà de la fenêtre.
          whiteSpace: 'pre-wrap',
          overflowWrap: 'anywhere',
          fontSize: '0.82rem',
        }}
      >
        {`version: 2\n${lines.join('\n')}`}
      </pre>
    </div>
  )
}

/** Le domaine des contrats exposés depuis la source (Gael, 19/12/2026 : « ajoute un paramètre
 * dans la configuration pour associer un domaine ») : un des domaines de l'espace Contrats,
 * présélectionné par la fenêtre d'exposition. Choisi dans la liste plutôt que saisi : un
 * domaine se crée dans l'espace Contrats, pas depuis une source. Une valeur qui n'y est plus
 * (domaine vidé de ses contrats) reste montrée, pour ne pas l'effacer sans le dire. */
function ContractDomainField({
  spaceId,
  branchId,
  value,
  onChange,
}: {
  spaceId: string
  branchId: string
  value: string
  onChange: (next: string) => void
}) {
  const { t } = useTranslation()
  const readable = useSpaceCapabilities(spaceId).can('contrats:read')
  const contracts = useQuery({
    queryKey: ['contrats', spaceId, branchId],
    queryFn: () => api.listContrats(spaceId, branchId),
    enabled: readable,
  })
  const domains = contracts.data?.domains ?? []
  return (
    <div className="field">
      <label className="field-label" htmlFor="g-contract-domain">
        {t('sourceContractDomain')}
      </label>
      <select id="g-contract-domain" className="input" value={value} onChange={(e) => onChange(e.target.value)}>
        <option value="">{t('sourceContractDomainNone')}</option>
        {value && !domains.some((d) => d.slug === value) ? <option value={value}>{value}</option> : null}
        {domains.map((d) => (
          <option key={d.slug} value={d.slug}>
            {d.label}
          </option>
        ))}
      </select>
      <span className="field-hint">{t('sourceContractDomainHint')}</span>
    </div>
  )
}

function GitSourceModal({
  spaceId,
  branchId,
  source,
  orgs,
  onClose,
  onSaved,
  onDeclaredCollect,
}: {
  spaceId: string
  branchId: string
  source?: SourceItem
  /** Les orgs Salesforce déclarées sur la branche : cibles possibles du code Apex (590c6db9). */
  orgs: SourceItem[]
  onClose: () => void
  onSaved: () => void
  onDeclaredCollect: (slug: string) => void
}) {
  const { t } = useTranslation()
  const editMode = source !== undefined
  const p = source?.parameters ?? {}
  // Paire libellé/slug : règle commune (components/LabelSlugFields).
  const pair = useLabelSlug({ label: source?.label, slug: source?.slug })
  const { label } = pair
  const slug = pair.finalSlug
  // Org Salesforce à laquelle relier le code Apex (590c6db9). Vide : l'org unique de
  // l'espace, s'il n'y en a qu'une ; le choix s'applique à la prochaine collecte.
  const savedOrg = typeof p.salesforce_org === 'string' ? p.salesforce_org : ''
  const [salesforceOrg, setSalesforceOrg] = useState(savedOrg)
  // On garde l'id de la connexion dans l'état (pour lister dépôts et branches) ;
  // le manifeste, lui, reçoit le slug.
  const [connectionId, setConnectionId] = useState('')
  const [repository, setRepository] = useState(String(p.repository ?? ''))
  const [branchChoice, setBranch] = useState(String(p.branch ?? ''))
  const [dirs, setDirs] = useState(asList(p.directories).join(', '))
  const [excludedDirs, setExcludedDirs] = useState(exclusionsOf(p).join(', '))
  const [messages, setMessages] = useState<string[]>([])
  // Onglet « Nommage des contrats » (ticket 02db8d37) : seule la fenêtre Git l'a, les
  // contrats collectés venant du code et des fichiers d'un dépôt.
  const [tab, setTab] = useState<'source' | 'naming'>('source')
  // Zone de la fenêtre où l'onglet « Nommage des contrats » pose son aperçu (pleine largeur).
  const [namingPreviewSlot, setNamingPreviewSlot] = useState<HTMLDivElement | null>(null)
  const [naming, setNaming] = useState(() => namingDraftOf(source?.contract_naming))
  const namingRule = namingOf(naming)
  // Omise du manifeste sans règle ni préréglage (critère du ticket 02db8d37).
  const namingShown = namingInManifest(naming)
  // Propriétaire de la source (ticket 83d5fc46) : « type/CLÉ », vide sans propriétaire.
  const [owner, setOwner] = useState(source?.owner ?? '')
  // Domaine des contrats exposés (Gael, 19/12/2026) : présélectionné à l'exposition ; vide : aucun.
  const [contractDomain, setContractDomain] = useState(source?.contract_domain ?? '')
  // Propriétaire changé (posé, remplacé ou retiré, ticket a7e882d1) : avant d'écrire, la
  // fenêtre propose de reporter le nouveau sur les contrats exposés depuis la source. Seulement
  // à la modification : une source qu'on déclare n'a encore exposé aucun contrat.
  const previousOwner = source?.owner ?? ''
  const ownerChanged = editMode && owner !== previousOwner
  const canWriteContracts = useSpaceCapabilities(spaceId).can('contrats:write')
  const [review, setReview] = useState<{ contracts: SourceOwnedContract[]; checked: Set<string> } | null>(null)
  // Source écrite mais des contrats refusés : la fenêtre reste ouverte pour le dire, et
  // n'offre plus que « Fermer » (réenregistrer rouvrirait la liste sur une source déjà écrite).
  const [written, setWritten] = useState(false)
  const queryClient = useQueryClient()
  const tri = useTriRules(spaceId, branchId, source?.slug)
  // Écriture en deux temps (ticket 86c29891) : la source (`sources:declare`), puis ses règles
  // de tri (droit `rules` des assets). Sans ce second droit, l'éditeur des règles n'est pas
  // montré : l'enregistrement finirait sur un 403 après avoir écrit la source.
  const canRules = useKindRights(spaceId)(ASSET, RULES)

  // Ticket d6c0e8f2 : une source ne cite qu'une connexion de son espace.
  const connections = useQuery({
    queryKey: ['space-connections', spaceId],
    queryFn: () => api.listSpaceConnections(spaceId),
  })
  const repos = useQuery({
    queryKey: ['space-repos', spaceId, connectionId],
    queryFn: () => api.listSpaceForgeRepositories(spaceId, connectionId),
    // La connexion personnelle d'une autre personne, gardée par un administrateur, ne se
    // parcourt pas (ticket 7ed258bb) : le dépôt et la branche restent ceux de la source.
    enabled: explorable(connectionId),
    retry: false,
  })
  const branches = useQuery({
    queryKey: ['space-forge-branches', spaceId, connectionId, repository],
    queryFn: () => api.listSpaceForgeBranches(spaceId, connectionId, repository),
    enabled: explorable(connectionId) && !!repository,
    retry: false,
  })
  // Sans choix explicite, la branche par défaut du dépôt (déclarée par la forge,
  // sinon main / master / root) : dérivée au rendu, jamais recopiée en état.
  const branch = branchChoice || (branches.data?.default ?? '')

  // Les forges de l'espace et les connexions personnelles de la personne (ticket 7ed258bb).
  const forges = useMemo(
    () => sourceConnectionChoices(connections.data, 'forges', () => true, source),
    [connections.data, source],
  )
  const choiceLabel = useChoiceLabel()

  const codePlugins = useQuery({ queryKey: ['code-plugins'], queryFn: api.listCodePlugins })
  const plugins = useMemo(() => codePlugins.data?.plugins ?? [], [codePlugins.data])
  // Profil de parsing (Gael, 08/12/2026 : « Le nombre de parseurs est encore trop grand
  // […] À la fin de l'écran de configuration on choisit le profil et ça affiche en
  // dessous la liste des parseurs sélectionnés ») : la source suit son profil, la liste
  // n'est pas modifiable ici. Une source d'avant les profils garde sa liste propre tant
  // qu'on ne lui choisit pas de profil.
  const profilesQuery = useQuery({ queryKey: ['parsing-profiles'], queryFn: api.listParsingProfiles })
  const profiles = useMemo(() => profilesQuery.data?.profiles ?? [], [profilesQuery.data])
  const ownParsers = asList(p.parsers)
  const savedProfile = typeof p.parsing_profile === 'string' ? p.parsing_profile : ''
  const [profileChoice, setProfileChoice] = useState<string | null>(
    savedProfile || (ownParsers.length > 0 ? OWN_PARSERS : null),
  )
  // Sans choix, un profil unique est pris d'office (dérivé au rendu, pas recopié).
  const profile = profileChoice ?? (profiles.length === 1 ? profiles[0].slug : '')
  const chosenProfile = profiles.find((pr) => pr.slug === profile)
  const profileMissing = profile !== '' && profile !== OWN_PARSERS && profilesQuery.isSuccess && !chosenProfile
  const parsers = profile === OWN_PARSERS ? ownParsers : (chosenProfile?.parsers ?? [])


  // Édition : retrouver l'id de la connexion à partir du slug mémorisé.
  useEffect(() => {
    if (editMode && !connectionId && source?.connection?.slug) {
      const match = forges.find((c) => c.slug === source.connection?.slug)
      if (match) setConnectionId(match.id)
    }
  }, [editMode, connectionId, forges, source])

  const parameters: Record<string, unknown> = {
    repository,
    branch,
    ...(profile === OWN_PARSERS ? { parsers: ownParsers } : profile ? { parsing_profile: profile } : {}),
    ...(dirs.trim()
      ? { directories: dirs.split(',').map((d) => d.trim()).filter(Boolean) }
      : {}),
    ...(parseExclusionInput(excludedDirs).length > 0
      ? { exclusions: parseExclusionInput(excludedDirs) }
      : {}),
    ...(salesforceOrg ? { salesforce_org: salesforceOrg } : {}),
  }
  // Connexion citée qui n'est pas de l'espace (ticket d6c0e8f2) : refusée par le serveur,
  // l'écran fait choisir une forge de l'espace avant d'enregistrer.
  const outside = connectionOutsideSpace(source, connections.data ? forges : undefined)
  const connSlug = forges.find((c) => c.id === connectionId)?.slug ?? ''
  // Le manifeste montré porte la règle telle qu'elle sera écrite (critère du ticket).
  const preview = {
    slug,
    label,
    type: 'git',
    connection: connSlug,
    parameters,
    ...(namingShown ? { contract_naming: namingShown } : {}),
    // Omise sans propriétaire, comme le manifeste écrit (critère 1 du ticket 83d5fc46).
    ...(owner ? { owner } : {}),
    ...(contractDomain ? { contract_domain: contractDomain } : {}),
  }

  const collectAfter = useRef(false)
  const save = useMutation({
    mutationFn: () => {
      const body: SourceInput = {
        slug,
        label,
        type: 'git',
        connection: connSlug,
        parameters,
        ...(namingShown ? { contract_naming: namingShown } : {}),
        ...(owner ? { owner } : {}),
        ...(contractDomain ? { contract_domain: contractDomain } : {}),
      }
      return editMode
        ? api
            .updateSource(spaceId, branchId, source!.slug, {
              label,
              connection: connSlug,
              parameters,
              // Toujours envoyée : un gabarit vidé retire la règle.
              contract_naming: namingRule,
              // Toujours envoyé aussi : vide, il retire le propriétaire.
              owner,
              contract_domain: contractDomain,
            })
            .then(async (saved) => {
              await tri.persist()
              return { saved, failures: await updateContracts() }
            })
        : api.declareSource(spaceId, branchId, body).then((saved) => ({ saved, failures: [] }))
    },
    onSuccess: ({ saved, failures }) => {
      if (failures.length > 0) {
        setWritten(true)
        setMessages([t('sourceOwnerContractsSavedWithErrors'), ...failures])
        return
      }
      if (collectAfter.current) onDeclaredCollect(source?.slug ?? saved.slug)
      else onSaved()
    },
    onError: (err) => setMessages(errorMessages(t, err)),
  })

  /** Après la source, le propriétaire des contrats cochés, contrat par contrat (critère 4) :
   * rend un message par contrat refusé. La source reste écrite quoi qu'il arrive ici, donc un
   * refus d'ensemble (réseau, droit) est rapporté de même au lieu de faire échouer la fenêtre. */
  async function updateContracts(): Promise<string[]> {
    const keys = review ? [...review.checked] : []
    if (keys.length === 0 || !source) return []
    try {
      const done = await api.saveSourceOwnedContracts(spaceId, branchId, source.slug, owner, keys)
      await refreshAfterDraftWrite(queryClient, ['contrats', 'contrat'])
      return done.contracts
        .filter((c) => c.error)
        .map((c) =>
          t('sourceOwnerContractFailed', {
            key: c.key,
            reason: translateError(t, { error: c.error as string, error_args: { detail: c.detail ?? '' } }),
          }),
        )
    } catch (err) {
      return errorMessages(t, err)
    }
  }

  const listing = useMutation({
    mutationFn: () => api.listSourceOwnedContracts(spaceId, branchId, source!.slug, previousOwner),
    onSuccess: ({ contracts }) => {
      // Aucun contrat concerné : enregistrement direct, comme avant le ticket.
      if (contracts.length === 0) save.mutate()
      else setReview({ contracts, checked: new Set(contracts.filter((c) => c.checked).map((c) => c.key)) })
    },
    onError: (err) => setMessages(errorMessages(t, err)),
  })

  function submit(collect: boolean) {
    setMessages([])
    collectAfter.current = collect
    // Sans le droit de modifier les contrats, ni liste ni case : la source s'enregistre seule
    // (le message sous le propriétaire le dit). La liste déjà montrée n'est pas relue.
    if (ownerChanged && canWriteContracts && review === null) listing.mutate()
    else save.mutate()
  }

  const disabled =
    save.isPending ||
    listing.isPending ||
    !label ||
    !slug ||
    !connSlug ||
    !repository ||
    !branch ||
    parsers.length === 0

  return (
    <Modal
      title={editMode ? t('editGitSource') : t('newGitSource')}
      onClose={onClose}
      footer={
        written ? (
          <button
            type="button"
            className="btn btn-primary"
            onClick={() => (collectAfter.current && source ? onDeclaredCollect(source.slug) : onSaved())}
          >
            {t('close')}
          </button>
        ) : (
          <>
            <button type="button" className="btn" onClick={onClose}>
              {t('cancelEdit')}
            </button>
            {/* En modification aussi (0d85e746) : enregistrer puis collecter
                dans la foulée, sans repasser par la page de la source. */}
            <button type="button" className="btn" disabled={disabled} onClick={() => submit(true)}>
              {editMode ? t('saveAndCollect') : t('declareAndCollect')}
            </button>
            <button type="button" className="btn btn-primary" disabled={disabled} onClick={() => submit(false)}>
              {editMode ? t('save') : t('declare')}
            </button>
          </>
        )
      }
    >
      <ErrorList messages={messages} />
      {review && !written ? (
        <SourceOwnerContracts
          spaceId={spaceId}
          branchId={branchId}
          owner={owner}
          contracts={review.contracts}
          checked={review.checked}
          onToggle={(key, next) =>
            setReview((r) => {
              if (!r) return r
              const checked = new Set(r.checked)
              if (next) checked.add(key)
              else checked.delete(key)
              return { ...r, checked }
            })
          }
          onBack={() => setReview(null)}
        />
      ) : null}
      {/* La liste des contrats remplace le formulaire, masqué plutôt que retiré : « Retour »
          retrouve la saisie telle quelle. */}
      <div className="stack" style={review || written ? { display: 'none' } : undefined}>
      <div className="tabs" role="tablist">
        <button
          type="button"
          role="tab"
          aria-selected={tab === 'source'}
          className={`tab${tab === 'source' ? ' active' : ''}`}
          onClick={() => setTab('source')}
        >
          {t('sourceTabSettings')}
        </button>
        <button
          type="button"
          role="tab"
          aria-selected={tab === 'naming'}
          className={`tab${tab === 'naming' ? ' active' : ''}`}
          onClick={() => setTab('naming')}
        >
          {t('sourceTabNaming')}
        </button>
      </div>
      <div className="master-detail">
        {tab === 'naming' ? (
          <ContractNamingTab
            spaceId={spaceId}
            branchId={branchId}
            slug={slug}
            label={label}
            draft={naming}
            onChange={setNaming}
            previewSlot={namingPreviewSlot}
          />
        ) : null}
        {/* Masqué plutôt que retiré : les champs gardent leur saisie (et les listes déjà
            chargées) quand on passe d'un onglet à l'autre. */}
        <div className="stack" style={tab === 'source' ? undefined : { display: 'none' }}>
          <div className="form-grid">
            <LabelSlugFields
              idPrefix="g"
              state={pair}
              labelText={t('fieldLabel')}
              slugText={t('fieldSlug')}
              slugLocked={editMode}
            />
          </div>
          <div className="field">
            <label className="field-label" htmlFor="g-conn">
              {t('fieldConnection')}
            </label>
            {forges.length > 0 ? (
              <select
                id="g-conn"
                className="select"
                value={connectionId}
                onChange={(e) => {
                  setConnectionId(e.target.value)
                  // Remplacer une connexion hors de l'espace garde le dépôt et la branche de
                  // la source : la forge de l'espace les lit peut-être aussi.
                  if (!outside) {
                    setRepository('')
                    setBranch('')
                  }
                }}
              >
                <option value="">{t('chooseConnection')}</option>
                {forges.map((c) => (
                  <option key={c.id} value={c.id}>
                    {choiceLabel(c, c.identity)}
                  </option>
                ))}
              </select>
            ) : (
              <span className="muted">
                <span>{t('noForgeConnections')}</span>
                {/* La note d'une connexion inutilisable dit déjà où en créer une. */}
                {outside ? null : (
                  <>
                    {' '}
                    <ConnectionPlaces spaceId={spaceId} />
                  </>
                )}
              </span>
            )}
            {outside && !connectionId ? <OutsideSpaceNote slug={outside} spaceId={spaceId} /> : null}
          </div>
          {/* Listes filtrables : un dépôt Azure en compte des centaines. */}
          <div className="field">
            <label className="field-label" htmlFor="g-repo">
              {t('fieldRepo')}
            </label>
            <Combobox
              id="g-repo"
              disabled={!connectionId}
              options={(repos.data?.repositories ?? []).map((r) => ({ value: r.full_name, label: r.full_name }))}
              value={repository}
              onChange={(value) => {
                setRepository(value)
                setBranch('')
              }}
              placeholder={t('chooseRepo')}
              filterPlaceholder={t('filterRepos')}
              emptyText={t('repoNoMatch')}
              moreText={(count) => t('repoMoreRefine', { count })}
              busy={repos.isFetching}
              busyText={t('repoLoading')}
              status={repos.isError ? <span className="text-danger">{errorMessages(t, repos.error).join(' ')}</span> : null}
            />
          </div>
          <div className="field">
            <label className="field-label" htmlFor="g-branch">
              {t('fieldBranch')}
            </label>
            <Combobox
              id="g-branch"
              disabled={!repository}
              options={(branches.data?.branches ?? []).map((b) => ({ value: b, label: b }))}
              value={branch}
              onChange={setBranch}
              placeholder={t('chooseBranch')}
              filterPlaceholder={t('filterBranches')}
              emptyText={t('noOtherBranch')}
              moreText={(count) => t('repoMoreRefine', { count })}
              busy={branches.isFetching}
              busyText={t('branchesLoading')}
              status={
                branches.isError ? <span className="text-danger">{errorMessages(t, branches.error).join(' ')}</span> : null
              }
            />
          </div>
          <div className="field">
            <label className="field-label" htmlFor="g-dirs">
              {t('fieldDirs')}
            </label>
            <input id="g-dirs" className="input" value={dirs} onChange={(e) => setDirs(e.target.value)} />
            <span className="field-hint">{t('dirsHint')}</span>
          </div>
          <div className="field">
            <label className="field-label" htmlFor="g-excl">
              {t('fieldExcludedDirs')}
            </label>
            <input
              id="g-excl"
              className="input"
              value={excludedDirs}
              onChange={(e) => setExcludedDirs(e.target.value)}
            />
            <span className="field-hint">{t('excludedDirsHint')}</span>
          </div>
          {/* Onglet « Source » plutôt que « Nommage des contrats » : le propriétaire est un
              réglage de la source (rangé dans son manifeste), même s'il sert aux contrats.
              Avant les règles de tri, qui s'allongent. */}
          <OwnerField
            spaceId={spaceId}
            branchId={branchId}
            value={owner}
            onChange={setOwner}
            label={t('contratOwner')}
            hint={t('sourceOwnerHint')}
          />
          <ContractDomainField spaceId={spaceId} branchId={branchId} value={contractDomain} onChange={setContractDomain} />
          {/* Critère 5 : sans le droit de modifier les contrats, la source s'enregistre seule. */}
          {ownerChanged && !canWriteContracts ? (
            <p className="muted" role="status">
              {t('sourceOwnerContractsKept')}
            </p>
          ) : null}
          {editMode && canRules ? <TriRulesEditor state={tri} /> : null}
          {orgs.length > 0 || salesforceOrg ? (
            <div className="field">
              <label className="field-label" htmlFor="g-org">
                {t('fieldSalesforceOrg')}
              </label>
              <select
                id="g-org"
                className="input"
                value={salesforceOrg}
                onChange={(e) => setSalesforceOrg(e.target.value)}
              >
                <option value="">{t('salesforceOrgAuto')}</option>
                {/* Une org déclarée puis retirée reste affichée : le serveur refusera
                    l'enregistrement tant qu'on ne la change pas. */}
                {salesforceOrg && !orgs.some((o) => o.slug === salesforceOrg) ? (
                  <option value={salesforceOrg}>{salesforceOrg}</option>
                ) : null}
                {orgs.map((o) => (
                  <option key={o.slug} value={o.slug}>
                    {o.label ?? o.slug}
                  </option>
                ))}
              </select>
              <span className="field-hint">{t('salesforceOrgHint')}</span>
            </div>
          ) : null}
          <div className="field">
            <label className="field-label" htmlFor="g-profile">
              {t('fieldParsingProfile')}
            </label>
            <select
              id="g-profile"
              className="input"
              value={profile}
              onChange={(e) => setProfileChoice(e.target.value)}
            >
              {profile === '' || profileMissing ? (
                <option value={profile}>{profileMissing ? profile : t('parsingProfileChoose')}</option>
              ) : null}
              {profiles.map((pr) => (
                <option key={pr.slug} value={pr.slug}>
                  {pr.label}
                </option>
              ))}
              {ownParsers.length > 0 ? <option value={OWN_PARSERS}>{t('parsingProfileLegacy')}</option> : null}
            </select>
            {profileMissing ? (
              <span className="field-error">{t('parsingProfileMissing', { slug: profile })}</span>
            ) : null}
            {profilesQuery.isSuccess && profiles.length === 0 ? (
              <span className="field-hint">
                <Link to="/reglages?section=profils-parsing">{t('parsingProfileNoneYet')}</Link>
              </span>
            ) : (
              <span className="field-hint">{t('parsingProfileHint')}</span>
            )}
          </div>
          {parsers.length > 0 ? (
            <div className="field">
              <span className="field-label" id="g-parsers">
                {t('fieldParsers')}
              </span>
              {/* Lecture seule (décision de Gael) : on change de profil pour changer de jeu. */}
              <ul className="parser-grid parser-list" aria-labelledby="g-parsers">
                {parsers.map((id) => {
                  const plugin = plugins.find((pl) => pl.id === id)
                  return (
                    <li key={id} className="parser-option">
                      <span>
                        {plugin?.label ?? id}
                        {plugin ? (
                          <span className="parser-globs muted mono small">{plugin.globs.join(', ')}</span>
                        ) : null}
                      </span>
                    </li>
                  )
                })}
              </ul>
            </div>
          ) : null}
        </div>
        <div className="stack">
          <ManifestPreview manifest={preview} />
          <div className="info-note">{t('sourceSecretNote')}</div>
        </div>
      </div>
      {/* L'aperçu du nommage, sous les deux colonnes et sur toute la largeur de la fenêtre. */}
      <div ref={setNamingPreviewSlot} style={tab === 'naming' ? undefined : { display: 'none' }} />
      </div>
    </Modal>
  )
}

function SqlSourceModal({
  spaceId,
  branchId,
  source,
  onClose,
  onSaved,
  onDeclaredCollect,
}: {
  spaceId: string
  branchId: string
  source?: SourceItem
  onClose: () => void
  onSaved: () => void
  onDeclaredCollect: (slug: string) => void
}) {
  const { t } = useTranslation()
  const editMode = source !== undefined
  const p = source?.parameters ?? {}
  // Paire libellé/slug : règle commune (components/LabelSlugFields).
  const pair = useLabelSlug({ label: source?.label, slug: source?.slug })
  const { label } = pair
  const slug = pair.finalSlug
  const [connectionId, setConnectionId] = useState('')
  const [database, setDatabase] = useState(String(p.database ?? ''))
  const [schemas, setSchemas] = useState<string[]>(asList(p.schemas).map(String))
  const [exclusions, setExclusions] = useState(asList(p.exclusions).join(', '))
  // Profils de relations virtuelles choisis (ticket b5f333b4). Sans droit de
  // lecture de la gouvernance, la liste ne se charge pas et le choix est masqué.
  const [relationProfiles, setRelationProfiles] = useState<string[]>(asList(p.relation_profiles).map(String))
  const profilesQuery = useQuery({ queryKey: ['relation-profiles'], queryFn: api.listRelationProfiles, retry: false })
  const profileChoices = (profilesQuery.data?.profiles ?? []).filter((f) => f.profile)
  const [messages, setMessages] = useState<string[]>([])
  const tri = useTriRules(spaceId, branchId, source?.slug)
  // Écriture en deux temps (ticket 86c29891) : la source (`sources:declare`), puis ses règles
  // de tri (droit `rules` des assets). Sans ce second droit, l'éditeur des règles n'est pas
  // montré : l'enregistrement finirait sur un 403 après avoir écrit la source.
  const canRules = useKindRights(spaceId)(ASSET, RULES)

  // Ticket d6c0e8f2 : une source ne cite qu'une connexion de son espace.
  const connections = useQuery({
    queryKey: ['space-connections', spaceId],
    queryFn: () => api.listSpaceConnections(spaceId),
  })
  // Une connexion Salesforce n'est pas une base SQL : elle ne se propose pas ici. En
  // modification, le moteur de la source est fixé : seules ses connexions se proposent.
  const dbs = useMemo(
    () =>
      sourceConnectionChoices(
        connections.data,
        'databases',
        (c) => (source?.type ? c.engine === source.type : !NOT_SQL.has(c.engine ?? '')),
        source,
      ),
    [connections.data, source],
  )
  const choiceLabel = useChoiceLabel()

  useEffect(() => {
    if (editMode && !connectionId && source?.connection?.slug) {
      const match = dbs.find((c) => c.slug === source.connection?.slug)
      if (match) setConnectionId(match.id)
    }
  }, [editMode, connectionId, dbs, source])

  const chosen = dbs.find((c) => c.id === connectionId)
  const engine = source?.type ?? chosen?.engine ?? ''
  // Connexion citée qui n'est pas de l'espace (ticket d6c0e8f2) : à remplacer.
  const outside = connectionOutsideSpace(source, connections.data ? dbs : undefined)
  const connSlug = chosen?.slug ?? ''
  const parameters: Record<string, unknown> = {
    database,
    ...(schemas.length > 0 ? { schemas } : {}),
    ...(relationProfiles.length > 0 ? { relation_profiles: relationProfiles } : {}),
    ...(exclusions.trim()
      ? { exclusions: exclusions.split(',').map((s) => s.trim()).filter(Boolean) }
      : {}),
  }
  const preview = { slug, label, type: engine || 'postgres', connection: connSlug, parameters }

  const collectAfter = useRef(false)
  const save = useMutation({
    mutationFn: () => {
      const body: SourceInput = { slug, label, type: engine, connection: connSlug, parameters }
      return editMode
        ? api
            .updateSource(spaceId, branchId, source!.slug, { label, connection: connSlug, parameters })
            .then(async (saved) => {
              await tri.persist()
              return saved
            })
        : api.declareSource(spaceId, branchId, body)
    },
    onSuccess: (saved) => (collectAfter.current ? onDeclaredCollect(source?.slug ?? saved.slug) : onSaved()),
    onError: (err) => setMessages(errorMessages(t, err)),
  })

  const sqlDisabled = save.isPending || !label || !slug || !connSlug || !database
  return (
    <Modal
      title={editMode ? t('editSqlSource') : t('newSqlSource')}
      onClose={onClose}
      footer={
        <>
          <button type="button" className="btn" onClick={onClose}>
            {t('cancelEdit')}
          </button>
          {/* En modification aussi (0d85e746) : enregistrer puis collecter
              dans la foulée, sans repasser par la page de la source. */}
          <button
            type="button"
            className="btn"
            disabled={sqlDisabled}
            onClick={() => {
              setMessages([])
              collectAfter.current = true
              save.mutate()
            }}
          >
            {editMode ? t('saveAndCollect') : t('declareAndCollect')}
          </button>
          <button
            type="button"
            className="btn btn-primary"
            disabled={sqlDisabled}
            onClick={() => {
              setMessages([])
              collectAfter.current = false
              save.mutate()
            }}
          >
            {editMode ? t('save') : t('declare')}
          </button>
        </>
      }
    >
      <ErrorList messages={messages} />
      <div className="master-detail">
        <div className="stack">
          <div className="form-grid">
            <LabelSlugFields
              idPrefix="s"
              state={pair}
              labelText={t('fieldLabel')}
              slugText={t('fieldSlug')}
              slugLocked={editMode}
            />
          </div>
          <div className="field">
            <label className="field-label" htmlFor="s-conn">
              {t('fieldConnection')}
            </label>
            {dbs.length > 0 ? (
              <select
                id="s-conn"
                className="select"
                value={connectionId}
                onChange={(e) => setConnectionId(e.target.value)}
                // En modification, la connexion ne change que pour remplacer une connexion
                // qui n'est pas de l'espace, ou une connexion personnelle (ticket 7ed258bb).
                disabled={editMode && !outside && !source?.connection?.personal}
              >
                <option value="">{t('chooseConnection')}</option>
                {dbs.map((c) => (
                  <option key={c.id} value={c.id}>
                    {choiceLabel(c, c.engine)}
                  </option>
                ))}
              </select>
            ) : (
              <span className="muted">
                <span>{t('noDbConnections')}</span>
                {/* La note d'une connexion inutilisable dit déjà où en créer une. */}
                {outside ? null : (
                  <>
                    {' '}
                    <ConnectionPlaces spaceId={spaceId} />
                  </>
                )}
              </span>
            )}
            {outside && !connectionId ? <OutsideSpaceNote slug={outside} spaceId={spaceId} /> : null}
          </div>
          <div className="field">
            <label className="field-label" htmlFor="s-database">
              {t('fieldBase')}
            </label>
            <input id="s-database" className="input" value={database} onChange={(e) => setDatabase(e.target.value)} />
          </div>
          <div className="form-grid">
            <div className="field">
              <label className="field-label" htmlFor="s-schemas">
                {t('fieldSchemas')}
              </label>
              <SchemaPicker spaceId={spaceId} connectionId={explorable(connectionId) ? connectionId : ''} database={database} value={schemas} onChange={setSchemas} autoLoad={editMode} />
            </div>
            <div className="field">
              <label className="field-label" htmlFor="s-excl">
                {t('fieldExclusions')}
              </label>
              <input id="s-excl" className="input" value={exclusions} onChange={(e) => setExclusions(e.target.value)} />
            </div>
          </div>
          {profileChoices.length > 0 ? (
            <fieldset className="field">
              <legend className="field-label">{t('sourceRelationProfiles')}</legend>
              <div className="row">
                {profileChoices.map((f) => (
                  <label key={f.id}>
                    <input
                      type="checkbox"
                      checked={relationProfiles.includes(f.id)}
                      onChange={(e) =>
                        setRelationProfiles((cur) =>
                          e.target.checked ? [...cur, f.id] : cur.filter((x) => x !== f.id),
                        )
                      }
                    />{' '}
                    {f.profile?.name ?? f.id}
                  </label>
                ))}
              </div>
              <span className="field-hint">{t('sourceRelationProfilesHint')}</span>
            </fieldset>
          ) : null}
          {editMode && canRules ? <TriRulesEditor state={tri} /> : null}
        </div>
        <div className="stack">
          <ManifestPreview manifest={preview} />
          <div className="info-note">{t('sourceSecretNote')}</div>
        </div>
      </div>
    </Modal>
  )
}

// Source « org Salesforce » (ticket 8ee7db0e) : une connexion Salesforce, et deux
// réglages de quota. Aucun choix d'objets : l'org est collectée en entier.
function SalesforceSourceModal({
  spaceId,
  branchId,
  source,
  onClose,
  onSaved,
  onDeclaredCollect,
}: {
  spaceId: string
  branchId: string
  source?: SourceItem
  onClose: () => void
  onSaved: () => void
  onDeclaredCollect: (slug: string) => void
}) {
  const { t } = useTranslation()
  const editMode = source !== undefined
  const p = source?.parameters ?? {}
  const pair = useLabelSlug({ label: source?.label, slug: source?.slug })
  const { label } = pair
  const slug = pair.finalSlug
  const [connectionId, setConnectionId] = useState('')
  const [reserve, setReserve] = useState(
    String(typeof p.quota_reserve_percent === 'number' ? p.quota_reserve_percent : DEFAULT_QUOTA_RESERVE),
  )
  const [recordTypeValues, setRecordTypeValues] = useState(p.record_type_values !== false)
  const [messages, setMessages] = useState<string[]>([])
  const tri = useTriRules(spaceId, branchId, source?.slug)
  // Écriture en deux temps (ticket 86c29891) : la source (`sources:declare`), puis ses règles
  // de tri (droit `rules` des assets). Sans ce second droit, l'éditeur des règles n'est pas
  // montré : l'enregistrement finirait sur un 403 après avoir écrit la source.
  const canRules = useKindRights(spaceId)(ASSET, RULES)

  // Ticket d6c0e8f2 : une source ne cite qu'une connexion de son espace.
  const connections = useQuery({
    queryKey: ['space-connections', spaceId],
    queryFn: () => api.listSpaceConnections(spaceId),
  })
  const orgs = useMemo(
    () => sourceConnectionChoices(connections.data, 'databases', (c) => c.engine === 'salesforce', source),
    [connections.data, source],
  )
  const choiceLabel = useChoiceLabel()

  useEffect(() => {
    if (editMode && !connectionId && source?.connection?.slug) {
      const match = orgs.find((c) => c.slug === source.connection?.slug)
      if (match) setConnectionId(match.id)
    }
  }, [editMode, connectionId, orgs, source])

  // Connexion citée qui n'est pas de l'espace (ticket d6c0e8f2) : à remplacer.
  const outside = connectionOutsideSpace(source, connections.data ? orgs : undefined)
  const connSlug = orgs.find((c) => c.id === connectionId)?.slug ?? ''
  const reserveValue = Number(reserve)
  const reserveValid = reserve.trim() !== '' && Number.isInteger(reserveValue) && reserveValue >= 0 && reserveValue <= 100
  // Le manifeste ne porte que ce qui s'écarte du réglage par défaut.
  const parameters: Record<string, unknown> = {
    ...(reserveValid && reserveValue !== DEFAULT_QUOTA_RESERVE ? { quota_reserve_percent: reserveValue } : {}),
    ...(recordTypeValues ? {} : { record_type_values: false }),
  }
  const preview = { slug, label, type: 'salesforce', connection: connSlug, parameters }

  const collectAfter = useRef(false)
  const save = useMutation({
    mutationFn: () => {
      const body: SourceInput = { slug, label, type: 'salesforce', connection: connSlug, parameters }
      return editMode
        ? api
            .updateSource(spaceId, branchId, source!.slug, { label, connection: connSlug, parameters })
            .then(async (saved) => {
              await tri.persist()
              return saved
            })
        : api.declareSource(spaceId, branchId, body)
    },
    onSuccess: (saved) => (collectAfter.current ? onDeclaredCollect(source?.slug ?? saved.slug) : onSaved()),
    onError: (err) => setMessages(errorMessages(t, err)),
  })

  const disabled = save.isPending || !label || !slug || !connSlug || !reserveValid
  const submit = (thenCollect: boolean) => {
    setMessages([])
    collectAfter.current = thenCollect
    save.mutate()
  }
  return (
    <Modal
      title={editMode ? t('editSalesforceSource') : t('newSalesforceSource')}
      onClose={onClose}
      footer={
        <>
          <button type="button" className="btn" onClick={onClose}>
            {t('cancelEdit')}
          </button>
          <button type="button" className="btn" disabled={disabled} onClick={() => submit(true)}>
            {editMode ? t('saveAndCollect') : t('declareAndCollect')}
          </button>
          <button type="button" className="btn btn-primary" disabled={disabled} onClick={() => submit(false)}>
            {editMode ? t('save') : t('declare')}
          </button>
        </>
      }
    >
      <ErrorList messages={messages} />
      <div className="master-detail">
        <div className="stack">
          <div className="form-grid">
            <LabelSlugFields
              idPrefix="sf"
              state={pair}
              labelText={t('fieldLabel')}
              slugText={t('fieldSlug')}
              slugLocked={editMode}
            />
          </div>
          <div className="field">
            <label className="field-label" htmlFor="sf-conn">
              {t('fieldConnection')}
            </label>
            {orgs.length > 0 ? (
              <select
                id="sf-conn"
                className="select"
                value={connectionId}
                onChange={(e) => setConnectionId(e.target.value)}
                // En modification, la connexion ne change que pour remplacer une connexion
                // qui n'est pas de l'espace, ou une connexion personnelle (ticket 7ed258bb).
                disabled={editMode && !outside && !source?.connection?.personal}
              >
                <option value="">{t('chooseConnection')}</option>
                {orgs.map((c) => (
                  <option key={c.id} value={c.id}>
                    {choiceLabel(c, undefined)}
                  </option>
                ))}
              </select>
            ) : (
              <span className="muted">
                <span>{t('noSalesforceConnections')}</span>
                {/* La note d'une connexion inutilisable dit déjà où en créer une. */}
                {outside ? null : (
                  <>
                    {' '}
                    <ConnectionPlaces spaceId={spaceId} />
                  </>
                )}
              </span>
            )}
            {outside && !connectionId ? <OutsideSpaceNote slug={outside} spaceId={spaceId} /> : null}
          </div>
          <div className="info-note">{t('salesforceSourceScope')}</div>
          <div className="field">
            <label className="field-label" htmlFor="sf-reserve">
              {t('fieldQuotaReserve')}
            </label>
            <input
              id="sf-reserve"
              className="input"
              type="number"
              min={0}
              max={100}
              step={1}
              value={reserve}
              onChange={(e) => setReserve(e.target.value)}
              aria-invalid={!reserveValid}
              style={{ maxWidth: 120 }}
            />
            <span className="field-hint">{t('fieldQuotaReserveHint')}</span>
          </div>
          <div className="field">
            <label>
              <input
                type="checkbox"
                checked={recordTypeValues}
                onChange={(e) => setRecordTypeValues(e.target.checked)}
              />{' '}
              {t('fieldRecordTypeValues')}
            </label>
            <span className="field-hint">{t('fieldRecordTypeValuesHint')}</span>
          </div>
          {editMode && canRules ? <TriRulesEditor state={tri} /> : null}
        </div>
        <div className="stack">
          <ManifestPreview manifest={preview} />
          <div className="info-note">{t('sourceSecretNote')}</div>
        </div>
      </div>
    </Modal>
  )
}

/** Une source dbt Cloud (ticket 8871061f) : un environnement de déploiement d'un compte dbt
 *  de l'espace, choisi dans la liste que rend la connexion ; tous ses nœuds sont collectés. */
function DbtSourceModal({
  spaceId,
  branchId,
  source,
  onClose,
  onSaved,
  onDeclaredCollect,
}: {
  spaceId: string
  branchId: string
  source?: SourceItem
  onClose: () => void
  onSaved: () => void
  onDeclaredCollect: (slug: string) => void
}) {
  const { t } = useTranslation()
  const editMode = source !== undefined
  const pair = useLabelSlug({ label: source?.label, slug: source?.slug })
  const { label } = pair
  const slug = pair.finalSlug
  const [connectionId, setConnectionId] = useState('')
  const [environmentId, setEnvironmentId] = useState(String(source?.parameters?.environment_id ?? ''))
  const [messages, setMessages] = useState<string[]>([])
  const tri = useTriRules(spaceId, branchId, source?.slug)
  const canRules = useKindRights(spaceId)(ASSET, RULES)

  const connections = useQuery({
    queryKey: ['space-connections', spaceId],
    queryFn: () => api.listSpaceConnections(spaceId),
  })
  const accounts = useMemo(
    () => sourceConnectionChoices(connections.data, 'databases', (c) => c.engine === DBT_CLOUD, source),
    [connections.data, source],
  )
  const choiceLabel = useChoiceLabel()
  useEffect(() => {
    if (editMode && !connectionId && source?.connection?.slug) {
      const match = accounts.find((c) => c.slug === source.connection?.slug)
      if (match) setConnectionId(match.id)
    }
  }, [editMode, connectionId, accounts, source])
  const environments = useQuery({
    queryKey: ['dbt-environments', spaceId, connectionId],
    queryFn: () => api.listSpaceDbtEnvironments(spaceId, connectionId),
    enabled: explorable(connectionId),
    retry: false,
  })

  const outside = connectionOutsideSpace(source, connections.data ? accounts : undefined)
  const connSlug = accounts.find((c) => c.id === connectionId)?.slug ?? ''
  const parameters: Record<string, unknown> = environmentId ? { environment_id: environmentId } : {}
  const preview = { slug, label, type: DBT_CLOUD, connection: connSlug, parameters }
  const listed = environments.data?.environments ?? []

  const collectAfter = useRef(false)
  const save = useMutation({
    mutationFn: () => {
      const body: SourceInput = { slug, label, type: DBT_CLOUD, connection: connSlug, parameters }
      return editMode
        ? api
            .updateSource(spaceId, branchId, source!.slug, { label, connection: connSlug, parameters })
            .then(async (saved) => {
              await tri.persist()
              return saved
            })
        : api.declareSource(spaceId, branchId, body)
    },
    onSuccess: (saved) => (collectAfter.current ? onDeclaredCollect(source?.slug ?? saved.slug) : onSaved()),
    onError: (err) => setMessages(errorMessages(t, err)),
  })

  const disabled = save.isPending || !label || !slug || !connSlug || !environmentId
  const submit = (thenCollect: boolean) => {
    setMessages([])
    collectAfter.current = thenCollect
    save.mutate()
  }
  return (
    <Modal
      title={editMode ? t('editDbtSource') : t('newDbtSource')}
      onClose={onClose}
      footer={
        <>
          <button type="button" className="btn" onClick={onClose}>
            {t('cancelEdit')}
          </button>
          <button type="button" className="btn" disabled={disabled} onClick={() => submit(true)}>
            {editMode ? t('saveAndCollect') : t('declareAndCollect')}
          </button>
          <button type="button" className="btn btn-primary" disabled={disabled} onClick={() => submit(false)}>
            {editMode ? t('save') : t('declare')}
          </button>
        </>
      }
    >
      <ErrorList messages={messages} />
      <div className="master-detail">
        <div className="stack">
          <div className="form-grid">
            <LabelSlugFields
              idPrefix="dbt"
              state={pair}
              labelText={t('fieldLabel')}
              slugText={t('fieldSlug')}
              slugLocked={editMode}
            />
          </div>
          <div className="field">
            <label className="field-label" htmlFor="dbt-conn">
              {t('fieldConnection')}
            </label>
            {accounts.length > 0 ? (
              <select
                id="dbt-conn"
                className="select"
                value={connectionId}
                onChange={(e) => {
                  setConnectionId(e.target.value)
                  setEnvironmentId('')
                }}
                disabled={editMode && !outside && !source?.connection?.personal}
              >
                <option value="">{t('chooseConnection')}</option>
                {accounts.map((c) => (
                  <option key={c.id} value={c.id}>
                    {choiceLabel(c, undefined)}
                  </option>
                ))}
              </select>
            ) : (
              <span className="muted">
                <span>{t('noDbtConnections')}</span>
                {/* La note d'une connexion inutilisable dit déjà où en créer une. */}
                {outside ? null : (
                  <>
                    {' '}
                    <ConnectionPlaces spaceId={spaceId} />
                  </>
                )}
              </span>
            )}
            {outside && !connectionId ? <OutsideSpaceNote slug={outside} spaceId={spaceId} /> : null}
          </div>
          <div className="field">
            <label className="field-label" htmlFor="dbt-env">
              {t('fieldDbtEnvironment')}
            </label>
            <select
              id="dbt-env"
              className="select"
              value={environmentId}
              onChange={(e) => setEnvironmentId(e.target.value)}
              disabled={!connectionId || environments.isLoading}
            >
              <option value="">{t('chooseDbtEnvironment')}</option>
              {listed.map((e) => (
                <option key={e.id} value={e.id}>
                  {`${e.project_name || e.project_id} › ${e.name}${e.deployment_type ? ` (${e.deployment_type})` : ''}`}
                </option>
              ))}
              {/* Un environnement que la liste ne rend plus reste visible, pour être remplacé. */}
              {environmentId && !listed.some((e) => e.id === environmentId) ? (
                <option value={environmentId}>{environmentId}</option>
              ) : null}
            </select>
            {environments.error ? <ErrorList messages={errorMessages(t, environments.error)} /> : null}
          </div>
          <div className="info-note">{t('dbtSourceScope')}</div>
          {editMode && canRules ? <TriRulesEditor state={tri} /> : null}
        </div>
        <div className="stack">
          <ManifestPreview manifest={preview} />
          <div className="info-note">{t('sourceSecretNote')}</div>
        </div>
      </div>
    </Modal>
  )
}
