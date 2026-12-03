import { Fragment, useMemo, useState } from 'react'
import { useQuery, useQueryClient } from '@tanstack/react-query'
import { useTranslation } from 'react-i18next'
import { Link, useSearchParams } from 'react-router-dom'
import { api, sessionCapabilities } from '../apiClient'
import type { ArchimateTypeInfo, CartoCatalog, CartoLiaisonRelation, CartoLiaisons, CartoObjectSummary } from '../apiClient'
import { errorMessages } from '../errors'
import { ErrorList } from '../components/ErrorList'
import { NoBranchNote } from '../components/NoBranchNote'
import { useSession } from '../hooks'
import { useWorkspace } from '../workspace'
import { asciiLower } from '../slug'
import { ArchimateIcon } from './ArchimateIcon'
import { MATRIX_TIERS, MatrixGrid, tierOf } from './MatrixView'
import type { MatrixCell, MatrixHead } from './MatrixView'
import { NEW_OBJECT_PATH, cartoObjectPath } from './ObjectsTab'
import { RelateDialog } from './RelateDialog'

// Page « Liaisons » de la cartographie (ticket 12fd37ad, Gael : « une page dans la carto
// pour identifier rapidement comment les objets se relient, basé sur les standards
// d'ArchiMate, et un autre onglet pour voir ceux que la carto a réellement associés »).
//
// Une matrice des types d'objet de l'espace (lignes : source, colonnes : cible), rendue par
// la grille de la vue « Matrice » des relations (`MatrixGrid`), en deux onglets :
// - « Permises par ArchiMate » : chaque case donne les relations que la table d'Archi
//   permet entre les types ArchiMate de base, par leur lettre (celle de la table, comme
//   l'annexe des relations de la spécification), en gras quand un type de relation de
//   l'espace la porte pour ce couple (règle effective) ; « + » : un couple ajouté hors
//   ArchiMate par le type source. Le calcul est celui du serveur, aucune règle n'est
//   refaite ici ;
// - « Réellement reliées » : le nombre de relations existantes par type de relation, dans
//   la vue de la personne (brouillon compris) ; une relation que les règles ne permettent
//   plus est mise en évidence.
// Filtres communs : nom d'un type, couche ArchiMate, type de relation ; lignes et colonnes
// vides masquables. Un clic sur une case ouvre son détail sous la matrice.

export const LIAISONS_PATH = '/cartographie/liaisons'
const TYPES_PATH = '/cartographie/types'

type Tab = 'permises' | 'reliees'
const TABS: Tab[] = ['permises', 'reliees']
// Indentation des types de relation de l'espace sous leur relation ArchiMate (filtre).
const INDENT = '    '
const WARN = '⚠'

export function CartoLiaisonsPage() {
  const { t } = useTranslation()
  const ws = useWorkspace()
  if (!ws.spaceId || !ws.branchId) {
    return (
      <main>
        {ws.spaceId ? <NoBranchNote spaceId={ws.spaceId} /> : <div className="empty-note">{t('noSpaceYet')}</div>}
      </main>
    )
  }
  return <LiaisonsScreen spaceId={ws.spaceId} branchId={ws.branchId} />
}

type Couple = { source: string; cible: string }
type PermittedEntry = CartoLiaisons['permises'][number]
type LinkedEntry = CartoLiaisons['reliees'][number]

/** Une relation ArchiMate permise est utilisable pour ce couple si un des types de relation
 * de l'espace qui la spécialisent (`types`) n'y est pas désactivé par le type source. */
function usableFor(entry: PermittedEntry, types: string[]): boolean {
  return types.some((slug) => !entry.desactives.includes(slug))
}

/** Le filtre « type de relation » : '' (toutes), `a:<relation ArchiMate>` ou `t:<type de
 * relation de l'espace>`. */
function relationFilter(data: CartoLiaisons, value: string) {
  const baseOf = new Map(data.relation_types.map((r) => [r.slug, r.archimate]))
  const archimate = value.startsWith('a:') ? value.slice(2) : value.startsWith('t:') ? (baseOf.get(value.slice(2)) ?? '') : null
  const slug = value.startsWith('t:') ? value.slice(2) : null
  return {
    /** Une relation ArchiMate passe le filtre (un type de l'espace vaut sa relation de base). */
    archimate: (name: string) => archimate === null || name === archimate,
    /** Un type de relation de l'espace passe le filtre. */
    type: (s: string) => (slug !== null ? s === slug : archimate === null || baseOf.get(s) === archimate),
    /** La relation ArchiMate qu'une création proposera d'office. */
    initialArchimate: archimate ?? '',
  }
}

function LiaisonsScreen({ spaceId, branchId }: { spaceId: string; branchId: string }) {
  const { t } = useTranslation()
  const session = useSession()
  const canWrite = sessionCapabilities(session.data).includes('cartographie:write')
  const [params, setParams] = useSearchParams()
  const tab: Tab = params.get('onglet') === 'reliees' ? 'reliees' : 'permises'
  const catalog = useQuery({
    queryKey: ['carto-catalog'],
    queryFn: () => api.getCartoCatalog(spaceId, branchId),
    staleTime: Infinity,
  })
  const liaisons = useQuery({
    queryKey: ['carto-liaisons', spaceId, branchId],
    queryFn: () => api.getCartoLiaisons(spaceId, branchId),
  })
  const errors = [catalog.error, liaisons.error].flatMap((e) => (e ? errorMessages(t, e) : []))
  const openTab = (next: Tab) => {
    const copy = new URLSearchParams(params)
    if (next === 'permises') copy.delete('onglet')
    else copy.set('onglet', next)
    setParams(copy, { replace: true })
  }
  return (
    <main>
      {/* Plus d'entrée de menu : on vient de la liste des types, on y retourne. */}
      <div className="row" style={{ gap: 12, alignItems: 'center' }}>
        <Link to="/cartographie/types" className="btn btn-sm">
          {t('cartoBackToTypes')}
        </Link>
        <div className="breadcrumb">{t('cartoTitle')}</div>
      </div>
      <div className="page-head">
        <div>
          <h1 className="page-title">{t('cartoTabLiaisons')}</h1>
          <p className="page-sub">{t('cartoLiaisonsSubtitle')}</p>
        </div>
      </div>
      <ErrorList messages={errors} />
      {catalog.isLoading || liaisons.isLoading ? <p className="muted">{t('loading')}</p> : null}
      {catalog.data && liaisons.data ? (
        liaisons.data.types.length === 0 ? (
          <div className="empty-note">
            {t('cartoLiaisonsNoType')} <Link to={TYPES_PATH}>{t('cartoLiaisonsToTypes')}</Link>
          </div>
        ) : (
          <>
            <div className="tabs" role="tablist">
              {TABS.map((key) => (
                <button
                  key={key}
                  type="button"
                  role="tab"
                  aria-selected={tab === key}
                  className={`tab${tab === key ? ' active' : ''}`}
                  onClick={() => openTab(key)}
                >
                  {t(`cartoLiaisonsTab_${key}`)}
                </button>
              ))}
            </div>
            <LiaisonsMatrix
              spaceId={spaceId}
              branchId={branchId}
              catalog={catalog.data}
              data={liaisons.data}
              tab={tab}
              canWrite={canWrite}
            />
          </>
        )
      ) : null}
    </main>
  )
}

function LiaisonsMatrix({
  spaceId,
  branchId,
  catalog,
  data,
  tab,
  canWrite,
}: {
  spaceId: string
  branchId: string
  catalog: CartoCatalog
  data: CartoLiaisons
  tab: Tab
  canWrite: boolean
}) {
  const { t } = useTranslation()
  const [search, setSearch] = useState('')
  const [layers, setLayers] = useState<string[]>([])
  const [relation, setRelation] = useState('')
  const [hideEmpty, setHideEmpty] = useState(false)
  const [picked, setPicked] = useState<Couple | null>(null)
  const info = useMemo(() => new Map(catalog.types.map((ty) => [ty.name, ty])), [catalog])
  const relTitle = useMemo(() => new Map(data.relation_types.map((r) => [r.slug, r.title])), [data])
  const permitted = useMemo(() => new Map(data.permises.map((p) => [`${p.source}>${p.cible}`, p])), [data])
  const linked = useMemo(() => new Map(data.reliees.map((r) => [`${r.source}>${r.cible}`, r])), [data])
  const filter = relationFilter(data, relation)
  const label = (name: string) => info.get(name)?.label ?? name
  const letter = useMemo(() => new Map(data.relations.map((r) => [r.name, r.lettre])), [data])
  const spaceTypes = useMemo(() => new Map(data.relations.map((r) => [r.name, r.types])), [data])

  // Ce que montre une case, après le filtre « type de relation » ; null : vide.
  const permittedShown = (entry: PermittedEntry | undefined) => {
    if (!entry) return null
    const archimate = entry.archimate.filter(filter.archimate)
    const added = entry.ajoutes.filter(filter.type)
    return archimate.length || added.length ? { entry, archimate, added } : null
  }
  const linkedShown = (entry: LinkedEntry | undefined) => {
    if (!entry) return null
    const types = entry.types.filter((ty) => filter.type(ty.slug))
    if (types.length === 0) return null
    const refused = types.reduce((n, ty) => n + ty.relations.filter((r) => !r.permise).length, 0)
    return { types, total: types.reduce((n, ty) => n + ty.relations.length, 0), refused }
  }
  const filled = (source: string, target: string) =>
    tab === 'permises' ? permittedShown(permitted.get(`${source}>${target}`)) !== null : linkedShown(linked.get(`${source}>${target}`)) !== null

  const needle = asciiLower(search.trim())
  const matching = data.types.filter(
    (ty) => (!needle || asciiLower(`${ty.title} ${ty.slug}`).includes(needle)) && (layers.length === 0 || layers.includes(ty.layer)),
  )
  // « Masquer les lignes et colonnes vides » : une ligne reste si une de ses cases visibles
  // est remplie, une colonne de même (calculé sur les axes filtrés, donc cohérent).
  const rows = hideEmpty ? matching.filter((r) => matching.some((c) => filled(r.slug, c.slug))) : matching
  const columns = hideEmpty ? matching.filter((c) => matching.some((r) => filled(r.slug, c.slug))) : matching
  const usedLayers = catalog.layers.filter((l) => data.types.some((ty) => ty.layer === l.key))
  const toggleLayer = (key: string) =>
    setLayers((current) => (current.includes(key) ? current.filter((k) => k !== key) : [...current, key]))
  const pick = (source: string, cible: string) =>
    setPicked((p) => (p && p.source === source && p.cible === cible ? null : { source, cible }))
  const isPicked = (source: string, cible: string) => picked?.source === source && picked.cible === cible
  const typeHead = (ty: CartoLiaisons['types'][number]): MatrixHead => ({
    key: ty.slug,
    label: ty.title,
    title: `${ty.title} (${label(ty.archimate)})`,
  })

  const cell = (i: number, j: number): MatrixCell => {
    const source = rows[i]
    const target = columns[j]
    const couple = t('cartoMatrixRelation', { row: source.title, column: target.title })
    if (tab === 'permises') {
      const shown = permittedShown(permitted.get(`${source.slug}>${target.slug}`))
      if (!shown) return null
      // En gras : un type de relation de l'espace la porte pour ce couple (règle effective).
      const usable = (name: string) => usableFor(shown.entry, spaceTypes.get(name) ?? [])
      const names = shown.archimate.map(label)
      if (shown.added.length) names.push(`${t('cartoOutsideArchimate')} : ${shown.added.map((slug) => relTitle.get(slug) ?? slug).join(', ')}`)
      const text = t('cartoLiaisonsCellAllowed', { couple, relations: names.join(', ') })
      return {
        content: (
          <span className="carto-liaison-letters">
            {shown.archimate.map((name) => (
              <span key={name} className={`carto-liaison-letter${usable(name) ? '' : ' carto-liaison-letter-off'}`}>
                {letter.get(name) ?? name}
              </span>
            ))}
            {shown.added.length ? <span className="carto-liaison-letter">+</span> : null}
          </span>
        ),
        ariaLabel: text,
        title: text,
        active: isPicked(source.slug, target.slug),
        className: 'carto-liaison-cell',
        style: { background: MATRIX_TIERS[0].background, color: MATRIX_TIERS[0].color },
        onClick: () => pick(source.slug, target.slug),
      }
    }
    const shown = linkedShown(linked.get(`${source.slug}>${target.slug}`))
    if (!shown) return null
    const counts = shown.types.map((ty) => `${relTitle.get(ty.slug) ?? ty.slug} ${ty.relations.length}`)
    const text =
      t('cartoLiaisonsCellLinked', { couple, counts: counts.join(', ') }) +
      (shown.refused ? ` · ${t('cartoLiaisonsRefusedCount', { count: shown.refused })}` : '')
    const tier = tierOf(shown.total)
    return {
      content: (
        <span className="carto-liaison-counts">
          {counts.map((line) => (
            <span key={line}>{line}</span>
          ))}
          {shown.refused ? (
            <span className="carto-liaison-warn" aria-hidden="true">
              {WARN} {shown.refused}
            </span>
          ) : null}
        </span>
      ),
      ariaLabel: text,
      title: text,
      active: isPicked(source.slug, target.slug),
      className: `carto-liaison-cell${shown.refused ? ' carto-liaison-refused' : ''}`,
      style: { background: tier.background, color: tier.color },
      onClick: () => pick(source.slug, target.slug),
    }
  }

  const sourceType = picked ? data.types.find((ty) => ty.slug === picked.source) : undefined
  const targetType = picked ? data.types.find((ty) => ty.slug === picked.cible) : undefined
  return (
    <>
      <div className="panel carto-filters">
        <input
          type="search"
          className="input carto-filter-name"
          aria-label={t('cartoLiaisonsFilterName')}
          placeholder={t('cartoLiaisonsFilterName')}
          value={search}
          onChange={(e) => setSearch(e.target.value)}
        />
        <div className="carto-filter-group" role="group" aria-label={t('cartoFilterLayer')}>
          <span className="carto-filter-label">{t('cartoFilterLayer')}</span>
          {usedLayers.map((layer) => (
            <button
              key={layer.key}
              type="button"
              className={`curation-chip${layers.includes(layer.key) ? ' active' : ''}`}
              aria-pressed={layers.includes(layer.key)}
              onClick={() => toggleLayer(layer.key)}
            >
              {layer.label}
            </button>
          ))}
        </div>
        <label className="carto-filter-group">
          <span className="carto-filter-label">{t('cartoLiaisonsFilterRelation')}</span>
          <select className="select" value={relation} onChange={(e) => setRelation(e.target.value)}>
            <option value="">{t('cartoLiaisonsAllRelations')}</option>
            {data.relations.map((r) => (
              <Fragment key={r.name}>
                <option value={`a:${r.name}`}>{`${label(r.name)} (${r.lettre})`}</option>
                {r.types.map((slug) => (
                  <option key={slug} value={`t:${slug}`}>
                    {`${INDENT}${relTitle.get(slug) ?? slug}`}
                  </option>
                ))}
              </Fragment>
            ))}
          </select>
        </label>
        <label className="row carto-matrix-only">
          <input type="checkbox" checked={hideEmpty} onChange={(e) => setHideEmpty(e.target.checked)} />
          {t('cartoLiaisonsHideEmpty')}
        </label>
      </div>
      {tab === 'reliees' && data.reliees.length === 0 ? <p className="info-note small">{t('cartoLiaisonsNoRelation')}</p> : null}
      {rows.length === 0 || columns.length === 0 ? (
        <p className="empty-note">{t('cartoLiaisonsFilterNone')}</p>
      ) : (
        <div className="stack carto-matrix-zone">
          <MatrixGrid
            label={t(`cartoLiaisonsTab_${tab}`)}
            columns={columns.map(typeHead)}
            rows={rows.map(typeHead)}
            cell={cell}
            wrapClassName="carto-liaisons-wrap"
          />
          {tab === 'permises' ? <PermittedLegend data={data} info={info} relTitle={relTitle} /> : <LinkedLegend />}
          {picked && sourceType && targetType && tab === 'permises' ? (
            <PermittedDetail
              spaceId={spaceId}
              branchId={branchId}
              catalog={catalog}
              data={data}
              entry={permitted.get(`${picked.source}>${picked.cible}`)}
              source={sourceType}
              target={targetType}
              initialArchimate={filter.initialArchimate}
              canWrite={canWrite}
            />
          ) : null}
          {picked && sourceType && targetType && tab === 'reliees' ? (
            <LinkedDetail
              entry={linked.get(`${picked.source}>${picked.cible}`)}
              keep={filter.type}
              source={sourceType}
              target={targetType}
              relTitle={relTitle}
            />
          ) : null}
        </div>
      )}
      {tab === 'reliees' && data.hors_matrice.length > 0 ? (
        <details className="carto-liaison-outside">
          <summary>{t('cartoLiaisonsOutside', { count: data.hors_matrice.length })}</summary>
          <ul className="stack carto-matrix-counted-list">
            {data.hors_matrice.map((r) => (
              <RelationLine key={r.ref} relation={r} typeTitle={relTitle.get(r.type) ?? r.type} />
            ))}
          </ul>
        </details>
      ) : null}
    </>
  )
}

/** Légende de l'onglet « Permises » : chaque relation ArchiMate (lettre, pictogramme,
 * libellé), et sous elle les types de relation de l'espace qui la spécialisent. */
function PermittedLegend({
  data,
  info,
  relTitle,
}: {
  data: CartoLiaisons
  info: Map<string, ArchimateTypeInfo>
  relTitle: Map<string, string>
}) {
  const { t } = useTranslation()
  return (
    <div className="stack carto-liaison-legend-zone" role="group" aria-label={t('cartoCapLegend')}>
      <ul className="carto-liaison-legend">
        {data.relations.map((r) => {
          const archimate = info.get(r.name)
          return (
            <li key={r.name}>
              <span className="row carto-liaison-legend-head">
                <span className="carto-liaison-letter">{r.lettre}</span>
                {archimate ? <ArchimateIcon svg={archimate.icon} /> : null}
                <span>{archimate?.label ?? r.name}</span>
              </span>
              <span className="muted small carto-liaison-legend-types">
                {r.types.length ? r.types.map((slug) => relTitle.get(slug) ?? slug).join(', ') : t('cartoLiaisonsNoSpaceType')}
              </span>
            </li>
          )
        })}
      </ul>
      <p className="muted small">
        {t('cartoLiaisonsLegendLetters')} {t('cartoLiaisonsLegendAdded')} {t('cartoMatrixSourceTarget')}
      </p>
    </div>
  )
}

/** Légende de l'onglet « Réellement reliées » : paliers de la vue « Matrice », case vide,
 * relation qui n'est plus permise. */
function LinkedLegend() {
  const { t } = useTranslation()
  return (
    <div className="row carto-cap-legend-values carto-matrix-legend" role="group" aria-label={t('cartoCapLegend')}>
      {MATRIX_TIERS.map((tier, k) => (
        <span key={k} className="row">
          <span className="carto-cap-swatch" style={{ background: tier.background }} aria-hidden="true" />
          {k === MATRIX_TIERS.length - 1 ? t('cartoMatrixTierMore', { count: k + 1 }) : String(k + 1)}
        </span>
      ))}
      <span className="row">
        <span className="carto-cap-swatch carto-matrix-empty" aria-hidden="true" />
        {t('cartoMatrixTierEmpty')}
      </span>
      <span className="row">
        <span className="carto-cap-swatch carto-liaison-refused-swatch" aria-hidden="true" />
        {t('cartoLiaisonsLegendRefused', { warn: WARN })}
      </span>
      <span className="muted small">{t('cartoMatrixSourceTarget')}</span>
    </div>
  )
}

type AxisType = CartoLiaisons['types'][number]

function PermittedDetail({
  spaceId,
  branchId,
  catalog,
  data,
  entry,
  source,
  target,
  initialArchimate,
  canWrite,
}: {
  spaceId: string
  branchId: string
  catalog: CartoCatalog
  data: CartoLiaisons
  entry: PermittedEntry | undefined
  source: AxisType
  target: AxisType
  initialArchimate: string
  canWrite: boolean
}) {
  const { t } = useTranslation()
  const info = new Map(catalog.types.map((ty) => [ty.name, ty]))
  const relationType = new Map(data.relation_types.map((r) => [r.slug, r]))
  const letter = new Map(data.relations.map((r) => [r.name, r.lettre]))
  const archimate = entry?.archimate ?? []
  const spaceTypes = new Map(data.relations.map((r) => [r.name, r.types]))
  const disabled = new Set(entry?.desactives ?? [])
  const added = entry?.ajoutes ?? []
  // Une relation se crée si un type de l'espace est utilisable pour ce couple.
  const creatable = added.length > 0 || (entry !== undefined && archimate.some((name) => usableFor(entry, spaceTypes.get(name) ?? [])))
  return (
    <div className="stack carto-matrix-counted carto-liaison-detail" role="region" aria-label={t('cartoLiaisonsDetail')}>
      <div className="carto-detail-title">{t('cartoMatrixRelation', { row: source.title, column: target.title })}</div>
      <p className="muted small">
        {t('cartoMatrixRelation', { row: info.get(source.archimate)?.label ?? source.archimate, column: info.get(target.archimate)?.label ?? target.archimate })}
      </p>
      {archimate.length === 0 ? <p className="muted">{t('cartoLiaisonsNoneAllowed')}</p> : null}
      <ul className="stack carto-liaison-allowed">
        {archimate.map((name) => {
          const carrying = spaceTypes.get(name) ?? []
          const archi = info.get(name)
          return (
            <li key={name}>
              <span className="row carto-liaison-legend-head">
                <span className="carto-liaison-letter">{letter.get(name)}</span>
                {archi ? <ArchimateIcon svg={archi.icon} /> : null}
                <strong>{archi?.label ?? name}</strong>
              </span>
              {carrying.length ? (
                <ul className="carto-liaison-carrying">
                  {carrying.map((slug) => (
                    <li key={slug}>
                      {relationType.get(slug)?.title ?? slug}
                      {disabled.has(slug) ? <span className="muted small"> · {t('cartoTargetDisabled')}</span> : null}
                    </li>
                  ))}
                </ul>
              ) : (
                <span className="muted small carto-liaison-carrying">{t('cartoLiaisonsNoSpaceType')}</span>
              )}
            </li>
          )
        })}
      </ul>
      {added.length ? (
        <div className="stack">
          <span className="carto-filter-label">{t('cartoOutsideArchimate')}</span>
          <ul className="carto-liaison-carrying">
            {added.map((slug) => (
              <li key={slug}>{relationType.get(slug)?.title ?? slug}</li>
            ))}
          </ul>
        </div>
      ) : null}
      {canWrite ? (
        creatable ? (
          <CreateCoupleRelation
            spaceId={spaceId}
            branchId={branchId}
            catalog={catalog}
            source={source}
            target={target}
            initialArchimate={initialArchimate}
          />
        ) : (
          <p className="muted small">
            {t('cartoLiaisonsNoCreatable')} <Link to={TYPES_PATH}>{t('cartoLiaisonsToTypes')}</Link>
          </p>
        )
      ) : null}
    </div>
  )
}

/** « Créer une relation de ce couple » : un objet source du type de la ligne, un objet cible
 * du type de la colonne, puis la fenêtre « Nouvelle relation » de la fiche d'un objet (types
 * proposés selon la règle effective). La page reste ouverte ; la matrice se met à jour. */
function CreateCoupleRelation({
  spaceId,
  branchId,
  catalog,
  source,
  target,
  initialArchimate,
}: {
  spaceId: string
  branchId: string
  catalog: CartoCatalog
  source: AxisType
  target: AxisType
  initialArchimate: string
}) {
  const { t } = useTranslation()
  const queryClient = useQueryClient()
  const objects = useQuery({
    queryKey: ['carto-objects', spaceId, branchId],
    queryFn: () => api.listCartoObjects(spaceId, branchId),
  })
  const [sourceRef, setSourceRef] = useState('')
  const [targetRef, setTargetRef] = useState('')
  const [relating, setRelating] = useState(false)
  const [created, setCreated] = useState<string | null>(null)
  const all = objects.data?.objects ?? []
  const byName = (a: CartoObjectSummary, b: CartoObjectSummary) => a.name.localeCompare(b.name)
  const sources = all.filter((o) => o.type === source.slug && !o.is_relation).sort(byName)
  const targets = all.filter((o) => o.type === target.slug && !o.is_relation).sort(byName)
  const chosenSource = sources.find((o) => o.ref === sourceRef) ?? sources[0]
  const chosenTarget = targets.find((o) => o.ref === targetRef && o.ref !== chosenSource?.ref) ?? targets.find((o) => o.ref !== chosenSource?.ref)
  if (objects.isLoading) return <p className="muted small">{t('loading')}</p>
  const missing = !chosenSource ? source : !chosenTarget ? target : null
  return (
    <div className="stack carto-liaison-create">
      <span className="carto-filter-label">{t('cartoLiaisonsCreate')}</span>
      {missing ? (
        <p className="muted small">
          {t('cartoLiaisonsNoObject', { type: missing.title })} <Link to={NEW_OBJECT_PATH}>{t('cartoLiaisonsNewObject')}</Link>
        </p>
      ) : (
        <div className="row carto-liaison-create-line">
          <select
            className="select"
            aria-label={t('cartoLiaisonsCreateSource', { type: source.title })}
            value={chosenSource?.ref ?? ''}
            onChange={(e) => setSourceRef(e.target.value)}
          >
            {sources.map((o) => (
              <option key={o.ref} value={o.ref}>
                {o.name || o.key}
              </option>
            ))}
          </select>
          <span aria-hidden="true">→</span>
          <select
            className="select"
            aria-label={t('cartoLiaisonsCreateTarget', { type: target.title })}
            value={chosenTarget?.ref ?? ''}
            onChange={(e) => setTargetRef(e.target.value)}
          >
            {targets
              .filter((o) => o.ref !== chosenSource?.ref)
              .map((o) => (
                <option key={o.ref} value={o.ref}>
                  {o.name || o.key}
                </option>
              ))}
          </select>
          <button type="button" className="btn" onClick={() => setRelating(true)}>
            {t('cartoLiaisonsCreateOpen')}
          </button>
        </div>
      )}
      {created ? (
        <p className="info-note small">
          {t('cartoLiaisonsCreated')} <Link to={cartoObjectPath(created)}>{t('cartoLiaisonsOpenRelation')}</Link>
        </p>
      ) : null}
      {relating && chosenSource && chosenTarget ? (
        <RelateDialog
          spaceId={spaceId}
          branchId={branchId}
          catalog={catalog}
          source={{
            key: chosenSource.key,
            ref: chosenSource.ref,
            name: chosenSource.name,
            type_title: chosenSource.type_title,
            archimate: chosenSource.archimate,
          }}
          objects={all}
          initialTarget={chosenTarget}
          initialArchimate={initialArchimate}
          onClose={() => setRelating(false)}
          onCreated={(ref) => {
            setRelating(false)
            setCreated(ref)
            for (const key of ['carto-liaisons', 'carto-objects', 'carto-object', 'draft', 'draftChanges']) {
              void queryClient.invalidateQueries({ queryKey: [key] })
            }
          }}
        />
      ) : null}
    </div>
  )
}

function LinkedDetail({
  entry,
  keep,
  source,
  target,
  relTitle,
}: {
  entry: LinkedEntry | undefined
  keep: (slug: string) => boolean
  source: AxisType
  target: AxisType
  relTitle: Map<string, string>
}) {
  const { t } = useTranslation()
  const types = (entry?.types ?? []).filter((ty) => keep(ty.slug))
  const refused = types.reduce((n, ty) => n + ty.relations.filter((r) => !r.permise).length, 0)
  return (
    <div className="stack carto-matrix-counted carto-liaison-detail" role="region" aria-label={t('cartoLiaisonsDetail')}>
      <div className="carto-detail-title">{t('cartoMatrixRelation', { row: source.title, column: target.title })}</div>
      {refused ? <p className="info-note small carto-liaison-refused-note">{t('cartoLiaisonsRefusedNote', { count: refused })}</p> : null}
      {types.length === 0 ? <p className="muted">{t('cartoLiaisonsNoRelationHere')}</p> : null}
      {types.map((ty) => (
        <div key={ty.slug} className="stack">
          <span className="carto-filter-label">{`${relTitle.get(ty.slug) ?? ty.slug} · ${ty.relations.length}`}</span>
          <ul className="stack carto-matrix-counted-list">
            {ty.relations.map((r) => (
              <RelationLine key={r.ref} relation={r} typeTitle={relTitle.get(r.type) ?? r.type} />
            ))}
          </ul>
        </div>
      ))}
    </div>
  )
}

/** Une relation existante : source, relation, cible ; cliquable vers la fiche de la source. */
function RelationLine({ relation, typeTitle }: { relation: CartoLiaisonRelation; typeTitle: string }) {
  const { t } = useTranslation()
  const named = relation.name && relation.name !== relation.key ? ` « ${relation.name} »` : ''
  return (
    <li className="row carto-liaison-line">
      <Link to={cartoObjectPath(relation.source.ref)} className="btn-link">
        {t('cartoLiaisonsRelationLine', {
          source: relation.source.name,
          relation: `${typeTitle}${named}`,
          target: relation.cible.name,
        })}
      </Link>
      {relation.permise ? null : <span className="badge badge-danger">{t('cartoLiaisonsNotAllowed')}</span>}
    </li>
  )
}
