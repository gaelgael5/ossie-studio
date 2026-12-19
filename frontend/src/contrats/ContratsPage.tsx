import { type ReactNode, useEffect, useRef, useState } from 'react'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { useTranslation } from 'react-i18next'
import { Link, useNavigate, useParams, useSearchParams } from 'react-router-dom'
import { api } from '../apiClient'
import type { CartoObjectSummary, ContratDomain, ContratFormat, ContratSummary } from '../apiClient'
import { errorMessages, translateError } from '../errors'
import { BusyButton } from '../components/BusyButton'
import { ErrorList } from '../components/ErrorList'
import { NoBranchNote } from '../components/NoBranchNote'
import { PageHeader } from '../components/PageHeader'
import { asciiLower, slugify } from '../slug'
import { useWorkspace } from '../workspace'
import { CONTRATS_PATH, contratDomainPath, contratPath, contratVersionPath } from './paths'
import { useInvalidateContrats } from './ContratDocumentView'
import { ownerLabel, useCartoObjectIndex } from './ContractOwnerSection'
import { DomainLinksSection } from './DomainLinksSection'
import { CompareContractsDialog } from './CompareContractsDialog'
import { DuplicatesPanel } from './DuplicatesPanel'
import { groupByOwner, useContratsLayout } from './contratsLayout'
import { matchesBooleanQuery, parseBooleanQuery } from '../search/booleanQuery'
import { useSpaceCapabilities } from '../spaceCapabilities'

// Espace Contrats (epic « Contrats — espace Contrats et formats GraphQL / WSDL », ticket
// 872a2cd7). Gael : « l'upload des contrats doit se faire dans ce nouvel espace
// Contrats ». Les contrats en vignettes, sur le modèle de l'écran Objets de la
// Cartographie : nom, clé, format, versions (déposées / marquées depuis raw), documents,
// versions signalées. Filtres : recherche, format. Rangés par domaine (Gael, 07/12/2026 :
// domaines propres aux contrats, obligatoires) ; « + Nouveau contrat » dans un domaine.

export const CONTRAT_FORMATS: ContratFormat[] = ['openapi', 'graphql', 'wsdl', 'avro', 'fichiers', 'messages']

export function ContratsPage() {
  const { t } = useTranslation()
  const ws = useWorkspace()
  // Un domaine ouvert (`/contrats/domaines/<slug>`, Gael, 07/12/2026) ; sinon la racine.
  const { domain = '' } = useParams()
  if (!ws.spaceId || !ws.branchId) {
    return (
      <main>
        {ws.spaceId ? <NoBranchNote spaceId={ws.spaceId} /> : <div className="empty-note">{t('noSpaceYet')}</div>}
      </main>
    )
  }
  return <ContratsScreen key={domain} spaceId={ws.spaceId} branchId={ws.branchId} domain={domain} />
}

// Gael, 17/12/2026 : « quand on va dans la fiche et que l'on revient, on perd le filtre ».
// Le filtre est gardé dans l'adresse (`?q=`, `?format=`, comme l'exploration des contrats) :
// le retour du navigateur le retrouve. Il est aussi retenu pour la session de l'onglet, par
// espace : le fil d'Ariane de la fiche (lien sans paramètres) le retrouve aussi.
const FILTER_STORE = 'ossie.contrats.filter.'

function readStoredFilter(spaceId: string): string {
  try {
    return window.sessionStorage.getItem(FILTER_STORE + spaceId) ?? ''
  } catch {
    return ''
  }
}

function storeFilter(spaceId: string, query: string) {
  try {
    if (query) window.sessionStorage.setItem(FILTER_STORE + spaceId, query)
    else window.sessionStorage.removeItem(FILTER_STORE + spaceId)
  } catch {
    // Stockage refusé (navigation privée) : le filtre reste dans l'adresse seulement.
  }
}

function useContratsFilter(
  spaceId: string,
): [string, (value: string) => void, ContratFormat | 'all', (value: ContratFormat | 'all') => void] {
  const [params, setParams] = useSearchParams()
  const search = params.get('q') ?? ''
  const format = (params.get('format') as ContratFormat | null) ?? 'all'
  // Arrivée sans filtre dans l'adresse (fil d'Ariane, menu) : celui retenu revient.
  useEffect(() => {
    if (params.has('q') || params.has('format')) return
    const stored = readStoredFilter(spaceId)
    if (stored) setParams(new URLSearchParams(stored), { replace: true })
    // Une seule fois à l'arrivée : ensuite l'adresse fait foi.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [])
  const update = (key: string, value: string, fallback: string) =>
    setParams(
      (current) => {
        const out = new URLSearchParams(current)
        if (value === fallback) out.delete(key)
        else out.set(key, value)
        const kept = new URLSearchParams()
        for (const k of ['q', 'format']) {
          const v = out.get(k)
          if (v) kept.set(k, v)
        }
        storeFilter(spaceId, kept.toString())
        return out
      },
      { replace: true },
    )
  return [search, (v) => update('q', v, ''), format, (v) => update('format', v, 'all')]
}

// Associer des contrats (ticket e4e7018f) : les contrats cochés, dans l'ordre où ils l'ont été
// (le premier est la référence de la comparaison). La sélection tient quand la recherche ou
// le filtre de format change, et d'un domaine à l'autre (domaines différents permis) : elle
// est retenue pour la session de l'onglet, par espace, comme le filtre.
const SELECTION_STORE = 'ossie.contrats.selection.'

function useContratsSelection(spaceId: string): [string[], (next: string[]) => void] {
  const [selected, setSelected] = useState<string[]>(() => {
    try {
      const stored = JSON.parse(window.sessionStorage.getItem(SELECTION_STORE + spaceId) ?? '[]') as unknown
      return Array.isArray(stored) ? stored.filter((k): k is string => typeof k === 'string') : []
    } catch {
      return []
    }
  })
  const update = (next: string[]) => {
    setSelected(next)
    try {
      if (next.length > 0) window.sessionStorage.setItem(SELECTION_STORE + spaceId, JSON.stringify(next))
      else window.sessionStorage.removeItem(SELECTION_STORE + spaceId)
    } catch {
      // Stockage refusé : la sélection tient jusqu'au changement de domaine seulement.
    }
  }
  return [selected, update]
}

/** La coche d'une vignette : absente sans droit d'écrire les contrats. */
interface CardSelection {
  checked: boolean
  /** Un contrat d'un autre format est déjà coché : la vignette n'est pas cochable. */
  otherFormat: ContratFormat | null
  onToggle: () => void
}

const byName = (a: ContratSummary, b: ContratSummary) =>
  a.name.localeCompare(b.name, undefined, { sensitivity: 'base' }) || a.key.localeCompare(b.key)

// Gael, 07/12/2026 : « les domaines doivent apparaître sur l'écran. on peut rentrer dans un
// domaine et retrouver le bouton nouveau contrat. quand on est dans la barre de filtre pour
// chercher un contrat la liste filtrée laisse apparaître l'arborescence et les contrats qui
// matchent avec le domaine. » Racine : les domaines en vignettes, « + Nouveau domaine » en
// haut à droite ; un filtre (texte ou format) passe en arborescence domaine › contrats.
// Dans un domaine : ses contrats et « + Nouveau contrat », qui y crée.
function ContratsScreen({ spaceId, branchId, domain }: { spaceId: string; branchId: string; domain: string }) {
  const { t } = useTranslation()
  const editable = useSpaceCapabilities(spaceId).can('contrats:write')
  const [search, setSearch, format, setFormat] = useContratsFilter(spaceId)
  const [creating, setCreating] = useState(false)
  const [creatingDomain, setCreatingDomain] = useState(false)
  const list = useQuery({
    queryKey: ['contrats', spaceId, branchId],
    queryFn: () => api.listContrats(spaceId, branchId),
  })
  const contracts = list.data?.contracts ?? []
  const domains = list.data?.domains ?? []
  const known = domains.find((d) => d.slug === domain)
  const current = domain ? (known ?? { slug: domain, label: domain, contracts: 0 }) : null
  const queryClient = useQueryClient()
  const navigate = useNavigate()
  const [confirmDelete, setConfirmDelete] = useState(false)
  // Un domaine vide se supprime (Gael, 15/12/2026) : son fichier, avec ses liens. Le serveur
  // refuse encore si un contrat y est rangé ; le bouton n'est montré que pour un domaine vide.
  const removeDomain = useMutation({
    mutationFn: (slug: string) => api.deleteContratDomain(spaceId, branchId, slug),
    onSuccess: async () => {
      setConfirmDelete(false)
      await Promise.all(['contrats', 'draft', 'draftChanges'].map((k) => queryClient.invalidateQueries({ queryKey: [k] })))
      navigate(CONTRATS_PATH)
    },
  })
  const deletable = editable && known !== undefined && known.contracts === 0
  // Le propriétaire de chaque contrat, nommé d'après les objets de la cartographie (ticket 1ec36a9e).
  const owners = useCartoObjectIndex(spaceId, branchId).index
  const needle = asciiLower(search.trim())
  // Opérateurs et / ou / non, comme l'exploration des contrats (ticket 8e48b01c).
  const expression = parseBooleanQuery(search)
  // Le propriétaire compte aussi (Gael, 17/12/2026 : « rechercher par owner ») : sa référence
  // `type/CLÉ` et son libellé tel que la carte l'affiche (type — nom).
  const ownerText = (c: ContratSummary) => (c.owner ? `${c.owner} ${ownerLabel(c.owner, owners.get(c.owner))}` : '')
  const matches = (c: ContratSummary) =>
    (!expression || matchesBooleanQuery(expression, [c.name, c.key, ownerText(c)])) &&
    (format === 'all' || c.format === format)
  const filtering = needle !== '' || format !== 'all'
  const inDomain = current ? contracts.filter((c) => c.domain === current.slug && matches(c)).sort(byName) : []
  // Arborescence (racine filtrée) : un domaine paraît s'il a des contrats qui correspondent,
  // ou si son libellé correspond (tous ses contrats du format choisi, alors).
  const tree = domains
    .map((d) => {
      const labelHit = expression !== null && matchesBooleanQuery(expression, [d.label])
      const items = contracts
        .filter((c) => c.domain === d.slug && (labelHit ? format === 'all' || c.format === format : matches(c)))
        .sort(byName)
      return { domain: d, items, show: items.length > 0 || (labelHit && format === 'all') }
    })
    .filter((n) => n.show)
  // Sélection pour « Associer… » (ticket e4e7018f) : seulement là où les vignettes des
  // contrats paraissent (page d'un domaine, liste filtrée) et avec le droit de les écrire.
  const [stored, setSelected] = useContratsSelection(spaceId)
  const [comparing, setComparing] = useState(false)
  // « Rechercher les doublons » (Gael, 18/12/2026) : les lignes proposées à la place des contrats.
  const [duplicates, setDuplicates] = useState(false)
  const duplicatesButton = editable ? (
    <button type="button" className="btn" aria-pressed={duplicates} onClick={() => setDuplicates(!duplicates)}>
      {t('contratDuplicatesButton')}
    </button>
  ) : null
  // Vignettes ou liste, réparties ou non par propriétaire (Gael, 19/12/2026).
  const [layout, setLayout] = useContratsLayout()
  const showsContracts = current !== null || filtering
  const byKey = new Map(contracts.map((c) => [c.key, c]))
  // Un contrat coché puis supprimé ou disparu de la liste ne compte plus.
  const selected = list.isSuccess ? stored.filter((k) => byKey.has(k)) : stored
  const selectedFormat = selected.length > 0 ? (byKey.get(selected[0])?.format ?? null) : null
  const selectable = editable && (current !== null || filtering)
  const selection = (c: ContratSummary): CardSelection | undefined =>
    selectable
      ? {
          checked: selected.includes(c.key),
          otherFormat: selectedFormat !== null && selectedFormat !== c.format ? selectedFormat : null,
          onToggle: () => setSelected(selected.includes(c.key) ? selected.filter((k) => k !== c.key) : [...selected, c.key]),
        }
      : undefined
  const associate = selectable ? (
    <>
      {selected.length > 0 ? (
        <button type="button" className="btn-link small" onClick={() => setSelected([])}>
          {t('contratCompareClear')}
        </button>
      ) : null}
      <button
        type="button"
        className="btn"
        disabled={selected.length < 2}
        title={selected.length < 2 ? t('contratCompareButtonHint') : undefined}
        onClick={() => setComparing(true)}
      >
        {t('contratCompareButton', { count: selected.length })}
      </button>
    </>
  ) : null
  return (
    <main>
      <PageHeader
        breadcrumb={
          current ? (
            <>
              <Link to={CONTRATS_PATH}>{t('contratsTitle')}</Link> › {current.label}
            </>
          ) : undefined
        }
        title={current ? current.label : t('contratsTitle')}
        subtitle={current ? undefined : t('contratsIntro')}
        actions={
          !current && editable ? (
            <span className="row">
              {associate}
              {duplicatesButton}
              <button type="button" className="btn btn-primary" onClick={() => setCreatingDomain(true)}>
                {t('contratsDomainNewButton')}
              </button>
            </span>
          ) : current && editable ? (
            // « + Nouveau contrat » aussi en haut à droite (Gael, 17/12/2026 : « on doit avoir un
            // bouton Ajouter en haut à droite en plus du bouton nouveau contrat ») : la vignette en
            // fin de grille reste, mais elle est hors de vue quand le domaine a beaucoup de contrats.
            <span className="row">
              {!deletable ? null : confirmDelete ? (
                <span className="row">
                  <span className="muted small">{t('contratsDomainDeleteConfirm')}</span>
                  <BusyButton
                    type="button"
                    className="btn btn-sm btn-danger"
                    busy={removeDomain.isPending}
                    busyText={t('contratsDomainDeleting')}
                    onClick={() => removeDomain.mutate(current.slug)}
                  >
                    {t('contratsDomainDelete')}
                  </BusyButton>
                  <button type="button" className="btn btn-sm" onClick={() => setConfirmDelete(false)}>
                    {t('cancelEdit')}
                  </button>
                </span>
              ) : (
                <button type="button" className="btn btn-sm" onClick={() => setConfirmDelete(true)}>
                  {t('contratsDomainDelete')}
                </button>
              )}
              {associate}
              {duplicatesButton}
              <button type="button" className="btn btn-primary" onClick={() => setCreating(true)}>
                {t('contratNew')}
              </button>
            </span>
          ) : undefined
        }
      />
      <ErrorList
        messages={[...(list.error ? errorMessages(t, list.error) : []), ...(removeDomain.error ? errorMessages(t, removeDomain.error) : [])]}
      />
      {current && list.isSuccess ? (
        <DomainLinksSection spaceId={spaceId} branchId={branchId} domain={current} editable={editable} />
      ) : null}
      {!current && (list.data?.problems ?? []).length > 0 ? (
        <ul className="carto-model-warn">
          {list.data!.problems.map((p) => (
            <li key={`${p.path}-${p.code}`}>
              <span className="mono">{p.path}</span> — {translateError(t, { error: p.code, error_args: { detail: p.detail } })}
            </li>
          ))}
        </ul>
      ) : null}
      {duplicates ? (
        <DuplicatesPanel
          spaceId={spaceId}
          branchId={branchId}
          domain={current?.slug}
          onClose={() => setDuplicates(false)}
          onCompare={(keys) => {
            setSelected(keys)
            setComparing(true)
          }}
        />
      ) : null}
      {/* Les doublons s'affichent à la place des contrats : filtres et vignettes reviennent à la fermeture. */}
      {duplicates ? null : (
        <>
      <div className="panel carto-filters carto-object-filters">
        <div className="carto-filter-row">
          <input
            type="search"
            className="input carto-object-search"
            aria-label={t('contratsSearch')}
            title={t('searchSyntaxHint')}
            placeholder={t('contratsSearch')}
            value={search}
            onChange={(e) => setSearch(e.target.value)}
          />
          <div className="carto-filter-group" role="group" aria-label={t('contratFormat')}>
            {(['all', ...CONTRAT_FORMATS] as const).map((value) => (
              <button
                key={value}
                type="button"
                className={`curation-chip${format === value ? ' active' : ''}`}
                aria-pressed={format === value}
                onClick={() => setFormat(value)}
              >
                {value === 'all' ? t('contratsAllFormats') : t(`contratFormatLabel.${value}`)}
              </button>
            ))}
          </div>
          {showsContracts ? (
            <div className="carto-filter-group" role="group" aria-label={t('contratsLayout')}>
              <button
                type="button"
                className={`curation-chip${layout.view === 'list' ? ' active' : ''}`}
                aria-pressed={layout.view === 'list'}
                onClick={() => setLayout({ view: layout.view === 'list' ? 'cards' : 'list' })}
              >
                {t('contratsListView')}
              </button>
              <button
                type="button"
                className={`curation-chip${layout.byOwner ? ' active' : ''}`}
                aria-pressed={layout.byOwner}
                onClick={() => setLayout({ byOwner: !layout.byOwner })}
              >
                {t('contratsByOwner')}
              </button>
            </div>
          ) : null}
          <span className="carto-object-count">
            {current
              ? t('contratsCount', { count: contracts.filter((c) => c.domain === current.slug).length })
              : t('contratsDomainsCount', { count: domains.length })}
          </span>
        </div>
      </div>
      {current ? (
        <>
          {filtering && inDomain.length === 0 ? <p className="empty-note">{t('contratsNone')}</p> : null}
          <ContratItems
            items={inDomain}
            view={layout.view}
            byOwner={layout.byOwner}
            owners={owners}
            spaceId={spaceId}
            branchId={branchId}
            editable={editable}
            selection={selection}
            addCard={
              editable ? (
                <div className="carto-card carto-card-add">
                  <button type="button" className="carto-add-link" onClick={() => setCreating(true)}>
                    {t('contratNew')}
                  </button>
                </div>
              ) : null
            }
          />
        </>
      ) : filtering ? (
        tree.length === 0 ? (
          <p className="empty-note">{t('contratsNone')}</p>
        ) : (
          <div className="stack contrats-tree">
            {tree.map(({ domain: d, items }) => (
              <section key={d.slug} className="stack stack-tight" aria-label={d.label}>
                <h2 className="contrats-tree-domain">
                  <Link to={contratDomainPath(d.slug)}>{d.label}</Link>
                  <span className="muted small"> · {t('contratsCount', { count: items.length })}</span>
                </h2>
                {items.length > 0 ? (
                  <ContratItems
                    items={items}
                    view={layout.view}
                    byOwner={layout.byOwner}
                    owners={owners}
                    spaceId={spaceId}
                    branchId={branchId}
                    editable={editable}
                    selection={selection}
                  />
                ) : null}
              </section>
            ))}
          </div>
        )
      ) : (
        <>
          {list.isSuccess && domains.length === 0 ? (
            <p className="empty-note">{editable ? t('contratsDomainsEmpty') : t('contratsEmpty')}</p>
          ) : null}
          <div className="carto-grid">
            {domains.map((d) => (
              // `contrats-card` porte le `position: relative` qui borne le lien de couverture à la
              // vignette : sans lui, le lien couvrait toute la page et tout clic (même « + Nouveau
              // domaine ») entrait dans ce domaine (Gael, 07/12/2026).
              <article key={d.slug} className="carto-card carto-card-link contrats-card">
                <Link to={contratDomainPath(d.slug)} className="carto-card-cover" aria-label={d.label} />
                <h2 className="carto-card-title contrats-card-title">{d.label}</h2>
                <span className="contrats-card-key" title={d.slug}>
                  {d.slug}
                </span>
                <span className="contrats-card-foot">{t('contratsCount', { count: d.contracts })}</span>
              </article>
            ))}
          </div>
        </>
      )}
        </>
      )}
      {creating && current ? (
        <CreateContratDialog spaceId={spaceId} branchId={branchId} domain={current} onClose={() => setCreating(false)} />
      ) : null}
      {creatingDomain ? (
        <CreateDomainDialog spaceId={spaceId} branchId={branchId} onClose={() => setCreatingDomain(false)} />
      ) : null}
      {comparing && selected.length >= 2 ? (
        <CompareContractsDialog
          spaceId={spaceId}
          branchId={branchId}
          keys={selected}
          onClose={() => setComparing(false)}
          onAssociated={() => {
            // Les absorbés n'existent plus : la sélection se vide (ticket 551113b9). Tout se relit :
            // l'association touche aussi les liens des objets de la cartographie.
            setComparing(false)
            setSelected([])
            void queryClient.invalidateQueries()
          }}
        />
      ) : null}
    </main>
  )
}

/** « + Nouveau domaine » (Gael, 07/12/2026) : un libellé ; le domaine est son slug. */
function CreateDomainDialog({ spaceId, branchId, onClose }: { spaceId: string; branchId: string; onClose: () => void }) {
  const { t } = useTranslation()
  const navigate = useNavigate()
  const queryClient = useQueryClient()
  const [label, setLabel] = useState('')
  const slug = slugify(label)
  const create = useMutation({
    mutationFn: () => api.createContratDomain(spaceId, branchId, label.trim()),
    onSuccess: async ({ domain }) => {
      await Promise.all(['contrats', 'draft', 'draftChanges'].map((k) => queryClient.invalidateQueries({ queryKey: [k] })))
      navigate(contratDomainPath(domain.slug))
    },
  })
  return (
    <div className="modal-backdrop">
      <form
        role="dialog"
        aria-modal="true"
        aria-label={t('contratsDomainNewTitle')}
        className="panel modal-panel stack"
        onSubmit={(e) => {
          e.preventDefault()
          create.mutate()
        }}
      >
        <h2>{t('contratsDomainNewTitle')}</h2>
        <label className="field">
          <span>{t('contratsDomainLabel')}</span>
          <input
            className="input"
            aria-label={t('contratsDomainLabel')}
            value={label}
            onChange={(e) => setLabel(e.target.value)}
            autoFocus
          />
          <span className="muted small">{slug ? t('contratsDomainSlugHelp', { slug }) : t('contratDomainRequired')}</span>
        </label>
        <ErrorList messages={create.error ? errorMessages(t, create.error) : []} />
        <div className="row modal-foot">
          <button type="button" className="btn" onClick={onClose}>
            {t('cancelEdit')}
          </button>
          <BusyButton type="submit" className="btn btn-primary" busy={create.isPending} busyText={t('contratCreating')} disabled={!slug}>
            {t('contratsDomainCreate')}
          </BusyButton>
        </div>
      </form>
    </div>
  )
}

/** Les contrats d'un domaine (ou d'un domaine de l'arborescence filtrée) : en vignettes ou en
 * liste, répartis ou non par propriétaire (Gael, 19/12/2026). `addCard` : la vignette
 * « + Nouveau contrat », en fin de grille seulement — en liste ou répartie, le bouton du haut
 * de page suffit, et une vignette au milieu d'un groupe ne dirait pas pour quel propriétaire. */
function ContratItems({
  items,
  view,
  byOwner,
  owners,
  spaceId,
  branchId,
  editable,
  selection,
  addCard,
}: {
  items: ContratSummary[]
  view: 'cards' | 'list'
  byOwner: boolean
  owners: Map<string, CartoObjectSummary>
  spaceId: string
  branchId: string
  editable: boolean
  selection: (c: ContratSummary) => CardSelection | undefined
  addCard?: ReactNode
}) {
  const { t } = useTranslation()
  const render = (list: ContratSummary[], withAdd: boolean) =>
    view === 'list' ? (
      <ContratTable items={list} owners={owners} spaceId={spaceId} branchId={branchId} editable={editable} selection={selection} />
    ) : (
      <div className="carto-grid">
        {list.map((c) => (
          <ContratCard key={c.key} contract={c} owners={owners} spaceId={spaceId} branchId={branchId} editable={editable} selection={selection(c)} />
        ))}
        {withAdd ? addCard : null}
      </div>
    )
  if (!byOwner) return render(items, true)
  const groups = groupByOwner(items, (ref) => ownerLabel(ref, owners.get(ref)))
  return (
    <div className="stack">
      {groups.map((g) => (
        <section key={g.owner || '-'} className="stack stack-tight" aria-label={g.owner ? g.label : t('contratsNoOwnerGroup')}>
          <h3 className="contrats-owner-group">
            {g.owner ? g.label : t('contratsNoOwnerGroup')}
            <span className="muted small"> · {t('contratsCount', { count: g.items.length })}</span>
          </h3>
          {render(g.items, false)}
        </section>
      ))}
    </div>
  )
}

/** La vue en liste : une ligne par contrat, cliquable ; la coche et le menu « … » comme sur la
 * vignette, sans ouvrir le contrat. */
function ContratTable({
  items,
  owners,
  spaceId,
  branchId,
  editable,
  selection,
}: {
  items: ContratSummary[]
  owners: Map<string, CartoObjectSummary>
  spaceId: string
  branchId: string
  editable: boolean
  selection: (c: ContratSummary) => CardSelection | undefined
}) {
  const { t } = useTranslation()
  const navigate = useNavigate()
  const selectable = items.some((c) => selection(c) !== undefined)
  return (
    <div className="table-wrap">
      <table className="table contrats-table">
        <thead>
          <tr>
            {selectable ? <th aria-label={t('contratCompareButtonHint')} /> : null}
            <th>{t('contratName')}</th>
            <th>{t('contratKey')}</th>
            <th>{t('contratFormat')}</th>
            <th>{t('contratsColVersion')}</th>
            <th>{t('contratOwner')}</th>
            <th>{t('contratsColVersions')}</th>
            <th aria-label={t('contratsColActions')} />
          </tr>
        </thead>
        <tbody>
          {items.map((c) => {
            const pick = selection(c)
            const off = pick?.otherFormat ? t('contratCompareOtherFormat', { format: t(`contratFormatLabel.${pick.otherFormat}`) }) : null
            const counts = [
              c.versions_deposited ? t('contratVersionsDeposited', { count: c.versions_deposited }) : null,
              c.versions_raw ? t('contratVersionsRaw', { count: c.versions_raw }) : null,
              c.versions_written ? t('contratVersionsWritten', { count: c.versions_written }) : null,
            ].filter((x): x is string => x !== null)
            return (
              <tr key={c.key} className={`row-clickable${pick?.checked ? ' selected' : ''}`} onClick={() => navigate(contratPath(c.key))}>
                {selectable ? (
                  <td onClick={(e) => e.stopPropagation()} title={off ?? undefined}>
                    {pick ? (
                      <input
                        type="checkbox"
                        aria-label={t('contratCompareSelect', { name: c.name })}
                        checked={pick.checked}
                        disabled={off !== null && !pick.checked}
                        onChange={pick.onToggle}
                      />
                    ) : null}
                  </td>
                ) : null}
                <td>
                  <Link to={contratPath(c.key)} onClick={(e) => e.stopPropagation()}>
                    {c.name}
                  </Link>
                  {c.state === 'created' ? <span className="badge carto-badge-new"> {t('cartoNew')}</span> : null}
                  {c.state === 'modified' ? <span className="badge badge-warn"> {t('cartoUnpublished')}</span> : null}
                </td>
                <td className="mono small">{c.key}</td>
                <td>{t(`contratFormatLabel.${c.format}`)}</td>
                <td className="mono small">{c.latest_version ?? ''}</td>
                <td className="small">{c.owner ? ownerLabel(c.owner, owners.get(c.owner)) : <span className="muted">—</span>}</td>
                <td className="small">
                  {counts.length > 0 ? counts.join(' · ') : <span className="muted">{t('contratNoVersion')}</span>}
                  {c.versions_signaled > 0 ? (
                    <span className="carto-prop-chip carto-chip-warn"> {t('contratVersionsSignaled', { count: c.versions_signaled })}</span>
                  ) : null}
                </td>
                <td onClick={(e) => e.stopPropagation()}>
                  <ContratCardMenu contract={c} spaceId={spaceId} branchId={branchId} editable={editable} />
                </td>
              </tr>
            )
          })}
        </tbody>
      </table>
    </div>
  )
}

function ContratCard({
  contract,
  owners,
  spaceId,
  branchId,
  editable,
  selection,
}: {
  contract: ContratSummary
  owners: Map<string, CartoObjectSummary>
  spaceId: string
  branchId: string
  editable: boolean
  selection?: CardSelection
}) {
  const { t } = useTranslation()
  const off = selection?.otherFormat ? t('contratCompareOtherFormat', { format: t(`contratFormatLabel.${selection.otherFormat}`) }) : null
  // Vignette sobre (Gael, 07/12/2026 : « la mise en forme des vignettes est détestable ») :
  // format et état en tête, nom sur trois lignes au plus, clé tronquée sur une ligne, puis
  // seulement les compteurs non nuls, en pied.
  const counts = [
    contract.versions_deposited ? t('contratVersionsDeposited', { count: contract.versions_deposited }) : null,
    contract.versions_raw ? t('contratVersionsRaw', { count: contract.versions_raw }) : null,
    contract.versions_written ? t('contratVersionsWritten', { count: contract.versions_written }) : null,
    contract.documents ? t('contratDocumentsCount', { count: contract.documents }) : null,
    contract.flow_count ? t('contratFlowsCount', { count: contract.flow_count }) : null,
  ].filter((c): c is string => c !== null)
  return (
    <article
      className={`carto-card carto-card-link contrats-card${off ? ' contrats-card-off' : ''}${selection?.checked ? ' contrats-card-checked' : ''}`}
    >
      <Link to={contratPath(contract.key)} className="carto-card-cover" aria-label={contract.name} />
      <div className="contrats-card-head">
        {selection ? (
          // Le titre est sur l'étiquette : une case désactivée ne montre pas d'info-bulle.
          <label className="contrats-card-check" title={off ?? t('contratCompareSelect', { name: contract.name })}>
            <input
              type="checkbox"
              aria-label={t('contratCompareSelect', { name: contract.name })}
              checked={selection.checked}
              disabled={off !== null && !selection.checked}
              onChange={selection.onToggle}
            />
          </label>
        ) : null}
        <span className="badge">{t(`contratFormatLabel.${contract.format}`)}</span>
        {/* Contrat de messages (ticket 49e90b62) : la technologie choisie, d'un coup d'œil. */}
        {contract.technology ? (
          <span className="badge contrats-card-technology" title={t('contratMessagesTechnology')}>
            {t(`contratMessagesTechnologyLabel.${contract.technology}`)}
          </span>
        ) : null}
        {contract.state === 'created' ? <span className="badge carto-badge-new">{t('cartoNew')}</span> : null}
        {contract.state === 'modified' ? <span className="badge badge-warn">{t('cartoUnpublished')}</span> : null}
        {/* La dernière version, d'un coup d'œil (Gael, 08/12/2026). */}
        {contract.latest_version ? (
          <span
            className="badge contrats-card-version mono"
            title={t('contratLatestVersion', { version: contract.latest_version })}
            aria-label={t('contratLatestVersion', { version: contract.latest_version })}
          >
            {contract.latest_version}
          </span>
        ) : null}
        <ContratCardMenu contract={contract} spaceId={spaceId} branchId={branchId} editable={editable} />
      </div>
      <h2 className="carto-card-title contrats-card-title" title={contract.name}>
        {contract.name}
      </h2>
      <span className="contrats-card-key" title={contract.key}>
        {contract.key}
      </span>
      {contract.owner ? (
        <span className="muted small">{t('contratOwnerChip', { owner: ownerLabel(contract.owner, owners.get(contract.owner)) })}</span>
      ) : null}
      {contract.tags && contract.tags.length > 0 ? (
        <div className="raw-badges" aria-label={t('contratTags')}>
          {contract.tags.map((tag) => (
            <span key={tag} className="raw-tag">
              {tag}
            </span>
          ))}
        </div>
      ) : null}
      <div className="contrats-card-foot">
        {counts.length > 0 ? <span>{counts.join(' · ')}</span> : <span>{t('contratNoVersion')}</span>}
        {contract.versions_signaled > 0 ? (
          <span className="carto-prop-chip carto-chip-warn">
            {t('contratVersionsSignaled', { count: contract.versions_signaled })}
          </span>
        ) : null}
        {contract.problems.length > contract.versions_signaled ? (
          <span className="carto-model-warn">{t('cartoModelProblems', { count: contract.problems.length })}</span>
        ) : null}
      </div>
    </article>
  )
}

/** Le menu « … » d'une vignette (Gael, 17/12/2026) : afficher la dernière version, supprimer
 * le contrat (avec confirmation, droit d'écrire les contrats). Sans action possible, pas de menu. */
function ContratCardMenu({
  contract,
  spaceId,
  branchId,
  editable,
}: {
  contract: ContratSummary
  spaceId: string
  branchId: string
  editable: boolean
}) {
  const { t } = useTranslation()
  const navigate = useNavigate()
  const invalidate = useInvalidateContrats()
  const [menu, setMenu] = useState<'closed' | 'open' | 'confirm'>('closed')
  const box = useRef<HTMLSpanElement>(null)
  const remove = useMutation({
    mutationFn: () => api.deleteContrat(spaceId, branchId, contract.key),
    onSuccess: async () => {
      setMenu('closed')
      await invalidate()
    },
  })
  // Un clic ailleurs ou Échap referment le menu ; la suppression en cours le garde ouvert.
  useEffect(() => {
    if (menu === 'closed') return
    const close = (e: MouseEvent) => {
      if (box.current && !box.current.contains(e.target as Node) && !remove.isPending) setMenu('closed')
    }
    document.addEventListener('mousedown', close)
    return () => document.removeEventListener('mousedown', close)
  }, [menu, remove.isPending])
  const latest = contract.latest_version_ref ?? null
  if (latest === null && !editable) return null
  const label = t('contratCardMenu', { name: contract.name })
  return (
    <span
      ref={box}
      className={`contrats-card-actions${menu === 'closed' ? '' : ' open'}`}
      onKeyDown={(e) => {
        if (e.key === 'Escape' && menu !== 'closed' && !remove.isPending) {
          e.stopPropagation()
          setMenu('closed')
        }
      }}
    >
      <button
        type="button"
        className="btn btn-sm contrats-card-menu-button"
        aria-label={label}
        title={label}
        aria-haspopup="menu"
        aria-expanded={menu !== 'closed'}
        onClick={() => setMenu(menu === 'closed' ? 'open' : 'closed')}
      >
        {'…'}
      </button>
      {menu === 'open' ? (
        <div className="contrats-card-menu" role="menu" aria-label={label}>
          {latest !== null ? (
            <button type="button" role="menuitem" className="btn btn-sm" onClick={() => navigate(contratVersionPath(contract.key, latest))}>
              {t('contratShowLatestVersion')}
            </button>
          ) : null}
          {editable ? (
            <button type="button" role="menuitem" className="btn btn-sm" onClick={() => setMenu('confirm')}>
              {t('contratDelete')}
            </button>
          ) : null}
        </div>
      ) : null}
      {menu === 'confirm' ? (
        <div className="contrats-card-menu" role="group" aria-label={label}>
          <span className="small">{t('contratDeleteNamed', { name: contract.name })}</span>
          <BusyButton
            type="button"
            className="btn btn-sm btn-danger"
            busy={remove.isPending}
            busyText={t('contratDeleting')}
            onClick={() => remove.mutate()}
          >
            {t('contratDelete')}
          </BusyButton>
          <button type="button" className="btn btn-sm" disabled={remove.isPending} onClick={() => setMenu('closed')}>
            {t('cancelEdit')}
          </button>
          <ErrorList messages={remove.error ? errorMessages(t, remove.error) : []} />
        </div>
      ) : null}
    </span>
  )
}

/** La clé proposée d'après le nom : `CTR-<NOM>`, le slug du nom en majuscules (règle
 * unique des slugs, bug e5f34151 : « Cœur » donne `CTR-COEUR`). Vide si le nom n'a ni
 * lettre ni chiffre. */
export function suggestedContratKey(name: string): string {
  const slug = slugify(name)
  return slug ? `CTR-${slug.toUpperCase()}` : ''
}

function CreateContratDialog({
  spaceId,
  branchId,
  domain,
  onClose,
}: {
  spaceId: string
  branchId: string
  /** Le domaine ouvert, où le contrat est créé (Gael, 07/12/2026 : imposé, plus à saisir). */
  domain: ContratDomain
  onClose: () => void
}) {
  const { t } = useTranslation()
  const navigate = useNavigate()
  const queryClient = useQueryClient()
  const [name, setName] = useState('')
  const [key, setKey] = useState('')
  const [keyTouched, setKeyTouched] = useState(false)
  const [format, setFormat] = useState<ContratFormat>('openapi')
  const shownKey = keyTouched ? key : suggestedContratKey(name)
  const create = useMutation({
    mutationFn: () =>
      api.createContrat(spaceId, branchId, { key: shownKey.trim(), name: name.trim(), format, domain: domain.slug }),
    onSuccess: async (created) => {
      await Promise.all(['contrats', 'draft', 'draftChanges'].map((k) => queryClient.invalidateQueries({ queryKey: [k] })))
      navigate(contratPath(created.key))
    },
  })
  return (
    <div className="modal-backdrop">
      <form
        role="dialog"
        aria-modal="true"
        aria-label={t('contratNewTitle')}
        className="panel modal-panel stack"
        onSubmit={(e) => {
          e.preventDefault()
          create.mutate()
        }}
      >
        <h2>{t('contratNewTitle')}</h2>
        <label className="field">
          <span>{t('contratName')}</span>
          <input className="input" value={name} onChange={(e) => setName(e.target.value)} autoFocus />
        </label>
        <label className="field">
          <span>{t('contratKey')}</span>
          <input
            className="input mono"
            aria-label={t('contratKey')}
            value={shownKey}
            onChange={(e) => {
              setKeyTouched(true)
              setKey(e.target.value.toUpperCase())
            }}
          />
          <span className="muted small">{t('contratKeyHelp')}</span>
        </label>
        <label className="field">
          <span>{t('contratFormat')}</span>
          <select className="input" value={format} onChange={(e) => setFormat(e.target.value as ContratFormat)}>
            {CONTRAT_FORMATS.map((f) => (
              <option key={f} value={f}>
                {t(`contratFormatLabel.${f}`)}
              </option>
            ))}
          </select>
        </label>
        <p className="muted small">{t('contratsCreateInDomain', { domain: domain.label })}</p>
        <ErrorList messages={create.error ? errorMessages(t, create.error) : []} />
        <div className="row modal-foot">
          <button type="button" className="btn" onClick={onClose}>
            {t('cancelEdit')}
          </button>
          <BusyButton
            type="submit"
            className="btn btn-primary"
            busy={create.isPending}
            busyText={t('contratCreating')}
            disabled={!name.trim() || !shownKey.trim()}
          >
            {t('contratCreate')}
          </BusyButton>
        </div>
      </form>
    </div>
  )
}
