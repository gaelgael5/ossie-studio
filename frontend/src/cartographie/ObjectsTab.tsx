import { useEffect, useMemo, useState } from 'react'
import { useTranslation } from 'react-i18next'
import { Link, useNavigate, useSearchParams } from 'react-router-dom'
import { useQuery } from '@tanstack/react-query'
import { api, cartoRefPath } from '../apiClient'
import { useDelayed } from '../search/SearchPanel'
import type { CartoCatalog, CartoObjectColumn, CartoObjectSummary, CartoTypeSummary } from '../apiClient'
import { asciiLower } from '../slug'
import { ArchimateIcon } from './ArchimateIcon'
import { shortDate } from './dates'
import { RelateDialog } from './RelateDialog'
import { ColumnCell, ColumnsMenu, DisplayIcons, FilterChips, FilterEditor, choices, useObjectColumns } from './ObjectFilters'
import { type Condition, asCondition, compareColumn, filterObjects, knownValues, prune, rawValue } from './objectFilters'
import { ImportedBadge } from './ImportedBadge'
import { ObjectTagBadges } from './ObjectTagsSection'
import { ficheTargetOf, useFicheGuard } from './ficheAccess'

// Onglet Objets de la Cartographie (ticket 6f71bcba) : les objets de l'espace en
// vignettes, hors relations par défaut, avec une barre de filtre (nom ou clé, type
// d'objet en pastilles avec leur nombre, tri). Une vignette ouvre la fiche.

export const NEW_OBJECT_PATH = '/cartographie/objets/nouveau'
/** Paramètres de la fiche de création (Gael, 07/12/2026) : `type` la préremplit avec ce
 * type (« Nouveau » sur une fiche, liste filtrée sur un type) ; `copie` avec le contenu
 * de cet objet (« Dupliquer »). */
export const NEW_TYPE_PARAM = 'type'
export const NEW_COPY_PARAM = 'copie'
export function newObjectPath(type?: string, copyOf?: string): string {
  const params = new URLSearchParams()
  if (type) params.set(NEW_TYPE_PARAM, type)
  if (copyOf) params.set(NEW_COPY_PARAM, copyOf)
  const query = params.toString()
  return query ? `${NEW_OBJECT_PATH}?${query}` : NEW_OBJECT_PATH
}
/** Filtre « type » qui retient les relations (tous types de relation confondus). */
export const RELATIONS_FILTER = '@relations'
const PAGE = 24

/** La fiche d'un objet : `/cartographie/objets/<type>/<CLÉ>` (ticket 421832ee). */
export function cartoObjectPath(ref: string): string {
  return `/cartographie/objets/${cartoRefPath(ref)}`
}

type Sort = 'name' | 'name_desc' | 'updated'
// Ticket 4a168989 (Gael : « choisir une vue en liste … regrouper par types ou en vrac
// … trier par ordre alphabétique ») : affichage et regroupement, combinables avec la
// recherche, les pastilles et le tri ; retrouvés d'une visite à l'autre (navigateur).
type Display = 'cards' | 'list'
type Grouping = 'none' | 'type'
const VIEW_KEY = 'ossie.carto.objects.view'
// Colonnes ajoutées et filtres avancés (ticket 7cbf87be) : gardés avec les autres choix.
// Ticket be0a1e4b (Gael, 16/12/2026 : « les personnalisations […] persistées pour chaque type
// d'objet ») : `columns` reste la liste de « Tous » (la valeur qu'écrivaient les versions
// d'avant : personne ne perd ses colonnes), `columnsByType` porte celle de chaque pastille,
// par slug de type ou `@relations`.
interface View {
  display: Display
  grouping: Grouping
  sort: Sort
  columns: string[]
  columnsByType: Record<string, string[]>
  filters: Condition[]
}

const strings = (value: unknown): string[] =>
  Array.isArray(value) ? value.filter((c): c is string => typeof c === 'string') : []

function asColumnsByType(value: unknown): Record<string, string[]> {
  if (value === null || typeof value !== 'object' || Array.isArray(value)) return {}
  return Object.fromEntries(Object.entries(value as Record<string, unknown>).map(([k, v]) => [k, strings(v)]))
}

function readView(): View {
  const fallback: View = { display: 'cards', grouping: 'none', sort: 'name', columns: [], columnsByType: {}, filters: [] }
  try {
    const raw = JSON.parse(window.localStorage.getItem(VIEW_KEY) ?? '{}') as Record<string, unknown>
    return {
      display: raw.display === 'list' ? 'list' : 'cards',
      grouping: raw.grouping === 'type' ? 'type' : 'none',
      sort: raw.sort === 'name_desc' || raw.sort === 'updated' ? raw.sort : 'name',
      columns: strings(raw.columns),
      columnsByType: asColumnsByType(raw.columnsByType),
      filters: Array.isArray(raw.filters) ? raw.filters.map(asCondition).filter((c): c is Condition => c !== null) : [],
    }
  } catch {
    // Stockage indisponible (navigation privée…) : la vue par défaut, sans erreur.
    return fallback
  }
}

function writeView(view: View): void {
  try {
    window.localStorage.setItem(VIEW_KEY, JSON.stringify(view))
  } catch {
    // Rien à faire : le choix vaut pour la visite en cours.
  }
}

// Bug 76a4d061 (Gael : « je filtre sur processus métier, j'ouvre un objet, Retour aux
// objets : je perds le filtre ») : le type filtré et la recherche sont dans l'adresse
// (`?type=…&q=…`, partageable et rechargeable), et la dernière adresse de la liste est
// gardée pour la session : « Retour aux objets » et le fil d'Ariane de la fiche y ramènent.
export const OBJECTS_PATH = '/cartographie/objets'
const LIST_KEY = 'ossie.carto.objects.query'
// L'attente avant de chercher dans le contenu au serveur : pas un appel par lettre tapée.
const CONTENT_DELAY_MS = 250

/** La liste des objets avec le filtre et la recherche laissés en la quittant. */
export function objectsListPath(): string {
  try {
    const query = window.sessionStorage.getItem(LIST_KEY) ?? ''
    return query.startsWith('?') ? `${OBJECTS_PATH}${query}` : OBJECTS_PATH
  } catch {
    return OBJECTS_PATH
  }
}

function rememberListQuery(query: string): void {
  try {
    window.sessionStorage.setItem(LIST_KEY, query)
  } catch {
    // Stockage indisponible : le retour mène à la liste sans filtre.
  }
}

function updatedOf(o: CartoObjectSummary): string {
  return o.dates?.updated_at ?? ''
}

export function ObjectsTab({
  spaceId,
  branchId,
  catalog,
  types,
  objects,
  editable,
}: {
  spaceId: string
  branchId: string
  catalog: CartoCatalog
  types: CartoTypeSummary[]
  objects: CartoObjectSummary[]
  editable: boolean
}) {
  const { t } = useTranslation()
  const [params, setParams] = useSearchParams()
  const search = params.get('q') ?? ''
  const type = params.get('type') ?? ''
  // Origine (ticket 3a6ab906) : « importes » ou « main » ; vide : tous.
  const origin = params.get('origine') ?? ''
  // Tag gouverné (ticket 77a27410) : seuls les objets qui le portent ; vide : tous.
  const tagFilter = params.get('tag') ?? ''
  // Types de relation cochés sous « Relations » (Gael, 18/12/2026 : « actuellement on
  // affiche toutes les relations ») : leurs slugs séparés par des virgules ; absent : tous.
  const relationFilter = params.get('relations')
  const setFilter = (key: 'q' | 'type' | 'origine' | 'tag' | 'relations', value: string) => {
    const next = new URLSearchParams(params)
    if (value) next.set(key, value)
    else next.delete(key)
    // `replace` : taper une recherche n'empile pas une entrée d'historique par lettre.
    setParams(next, { replace: true })
  }
  const setSearch = (value: string) => setFilter('q', value)
  const setType = (value: string) => setFilter('type', value)
  const query = params.toString()
  useEffect(() => {
    rememberListQuery(query ? `?${query}` : '')
  }, [query])
  const [initial] = useState(readView)
  const [sort, setSortState] = useState<Sort>(initial.sort)
  const [display, setDisplayState] = useState<Display>(initial.display)
  const [grouping, setGroupingState] = useState<Grouping>(initial.grouping)
  const [savedColumns, setColumnsState] = useState<string[]>(initial.columns)
  const [savedByType, setByTypeState] = useState<Record<string, string[]>>(initial.columnsByType)
  const [savedFilters, setFiltersState] = useState<Condition[]>(initial.filters)
  const remember = (next: Partial<View>) =>
    writeView({ display, grouping, sort, columns: savedColumns, columnsByType: savedByType, filters: savedFilters, ...next })
  // Chaque case cochée ou décochée est gardée tout de suite, pour la sélection en cours
  // (« Tous », un type ou « Relations »).
  const setColumns = (next: string[]) => {
    if (type === '') {
      setColumnsState(next)
      remember({ columns: next })
    } else {
      const byType = { ...savedByType, [type]: next }
      setByTypeState(byType)
      remember({ columnsByType: byType })
    }
  }
  const setFilters = (next: Condition[]) => {
    setFiltersState(next)
    remember({ filters: next })
    setShown(PAGE)
  }
  const relationTypes = useMemo(() => new Set(catalog.types.filter((ty) => ty.kind === 'relation').map((ty) => ty.name)), [catalog])
  const relationSlugs = new Set(types.filter((ty) => relationTypes.has(ty.archimate)).map((ty) => ty.slug))
  const extra = useObjectColumns(spaceId, branchId, true)
  const known = useMemo(() => new Set((extra.data?.properties ?? []).map((p) => p.name)), [extra.data])
  // Une propriété retirée d'un type fait tomber sa colonne et son filtre, sans erreur ;
  // tant que les propriétés ne sont pas lues, les filtres attendent (rien n'est retiré).
  // Ticket be0a1e4b : le menu et les colonnes se limitent aux propriétés que porte la
  // sélection (un type, les types de relation pour « Relations », toutes pour « Tous »).
  const offered = (extra.data?.properties ?? []).filter((p) => {
    if (type === '') return true
    if (type === RELATIONS_FILTER) return p.types.some((slug) => relationSlugs.has(slug))
    return p.types.includes(type)
  })
  const offeredNames = new Set(offered.map((p) => p.name))
  const columns = extra.data ? prune(type === '' ? savedColumns : (savedByType[type] ?? []), offeredNames) : []
  const filters = extra.data ? prune(savedFilters, known) : []
  const values = extra.data?.values ?? {}
  // Ticket 16802124 : le label des valeurs liées à un référentiel qui a un `x-label`,
  // affiché à la place de la valeur (vignettes, colonnes) ; filtre et tri gardent la clé.
  const labels = extra.data?.labels ?? {}
  // Ticket dac3b05f : les propriétés à affichage réglé (icône, badge), rendues dans les
  // vignettes comme dans les colonnes de la liste (`ColumnCell`).
  const displayed = useMemo(
    () => new Map((extra.data?.properties ?? []).filter((p) => p.display).map((p) => [p.name, p])),
    [extra.data],
  )
  const allChoices = extra.data ? choices(t, extra.data.properties, types) : undefined
  const [columnSort, setColumnSort] = useState<{ prop: string; dir: 1 | -1 } | null>(null)
  const setSort = (next: Sort) => {
    setSortState(next)
    remember({ sort: next })
  }
  const setDisplay = (next: Display) => {
    setDisplayState(next)
    remember({ display: next })
  }
  const setGrouping = (next: Grouping) => {
    setGroupingState(next)
    remember({ grouping: next })
  }
  const [shown, setShown] = useState(PAGE)
  const [relating, setRelating] = useState<CartoObjectSummary | null>(null)
  const icons = useMemo(() => new Map(catalog.types.map((ty) => [ty.name, ty.icon])), [catalog])
  // Ticket 09a64d56 (Gael : « les flux vus comme des objets ») : les objets d'un type de
  // relation coché « vu comme un objet » se rangent avec les éléments ; ils restent aussi
  // des relations (« Relations », son compteur), seul le classement de la liste change.
  const asObject = new Set(types.filter((ty) => ty.as_object).map((ty) => ty.slug))
  const elements = objects.filter((o) => !o.is_relation || asObject.has(o.type))
  const relations = objects.filter((o) => o.is_relation)
  const counts = new Map<string, number>()
  for (const o of elements) counts.set(o.type, (counts.get(o.type) ?? 0) + 1)
  // Les pastilles : les types d'élément de l'espace, et les types de relation « vus comme un objet ».
  const elementTypes = types.filter((ty) => !relationTypes.has(ty.archimate) || ty.as_object)
  const needle = asciiLower(search.trim())
  // Le texte intégral (documentation, propriétés « indexées ») se cherche au serveur, qui
  // garde le texte : la liste ne reçoit que les références trouvées, ajoutées à ce qu'elle
  // trouve elle-même par nom et clé. Une réponse pour une recherche dépassée est ignorée.
  const delayedSearch = useDelayed(search.trim(), CONTENT_DELAY_MS)
  const content = useQuery({
    queryKey: ['carto-objects', spaceId, branchId, 'contenu', delayedSearch],
    queryFn: () => api.searchCartoObjectContent(spaceId, branchId, delayedSearch),
    enabled: delayedSearch.length > 0,
  })
  const inContent = new Set(delayedSearch === search.trim() ? (content.data?.refs ?? []) : [])
  // Les types de relation de l'espace qui ont des relations, et leur nombre.
  const relationCounts = new Map<string, number>()
  for (const o of relations) relationCounts.set(o.type, (relationCounts.get(o.type) ?? 0) + 1)
  const relationChoices = types
    .filter((ty) => relationCounts.has(ty.slug))
    .sort((a, b) => a.title.localeCompare(b.title, undefined, { sensitivity: 'base' }))
  // Un type de relation sans fichier de type (illisible) reste choisi : il n'a pas de case.
  const checkedRelations =
    relationFilter === null ? null : new Set(relationFilter.split(',').filter(Boolean))
  const relationShown = (slug: string) =>
    checkedRelations === null || checkedRelations.has(slug) || !relationChoices.some((ty) => ty.slug === slug)
  const toggleRelation = (slug: string) => {
    const next = new Set(checkedRelations ?? relationChoices.map((ty) => ty.slug))
    if (next.has(slug)) next.delete(slug)
    else next.add(slug)
    const all = relationChoices.every((ty) => next.has(ty.slug))
    // Tout coché : le paramètre part, la liste suit les types ajoutés ensuite. Rien de
    // coché s'écrit « , » : un paramètre vide voudrait dire « tous ».
    setFilter('relations', all ? '' : [...next].join(',') || ',')
    setShown(PAGE)
  }
  const pool =
    type === RELATIONS_FILTER
      ? relations.filter((o) => relationShown(o.type))
      : type
        ? elements.filter((o) => o.type === type)
        : elements
  const imported = (o: CartoObjectSummary) => (o.imported_by ?? []).length > 0
  const searched = pool.filter(
    (o) =>
      (!needle || asciiLower(`${o.name} ${o.key}`).includes(needle) || inContent.has(o.ref)) &&
      (origin === '' || (origin === 'importes' ? imported(o) : !imported(o))) &&
      (tagFilter === '' || (o.tags ?? []).includes(tagFilter)),
  )
  // Les tags proposés au filtre : ceux que portent les objets (pas tout le vocabulaire,
  // qui donnerait des choix vides) ; le tag choisi reste proposé même s'il n'en a plus.
  const tagChoices = [...new Set([...objects.flatMap((o) => o.tags ?? []), ...(tagFilter ? [tagFilter] : [])])].sort()
  const matching = filterObjects(searched, filters, values)
  const sorted = [...matching].sort((a, b) => {
    if (columnSort && display === 'list') {
      const byColumn = compareColumn(rawValue(a, columnSort.prop, values), rawValue(b, columnSort.prop, values), columnSort.dir)
      if (byColumn !== 0) return byColumn
    }
    if (sort === 'updated') return updatedOf(b).localeCompare(updatedOf(a)) || a.name.localeCompare(b.name)
    const order = a.name.localeCompare(b.name, undefined, { sensitivity: 'base' }) || a.key.localeCompare(b.key)
    return sort === 'name_desc' ? -order : order
  })
  // Par type : les sections dans l'ordre des titres de type, les objets triés dedans ;
  // la pagination porte sur cet ordre.
  const titles = new Map(types.map((ty) => [ty.slug, ty.title]))
  const titleOf = (o: CartoObjectSummary) => titles.get(o.type) ?? o.type_title ?? o.type
  const ordered =
    grouping === 'type'
      ? [...sorted].sort((a, b) => titleOf(a).localeCompare(titleOf(b), undefined, { sensitivity: 'base' }))
      : sorted
  const totals = new Map<string, number>()
  for (const o of ordered) totals.set(o.type, (totals.get(o.type) ?? 0) + 1)
  const visible = ordered.slice(0, shown)
  const groups: { type: string; title: string; items: CartoObjectSummary[] }[] = []
  if (grouping === 'type') {
    for (const o of visible) {
      const last = groups.at(-1)
      if (last && last.type === o.type) last.items.push(o)
      else groups.push({ type: o.type, title: titleOf(o), items: [o] })
    }
  } else groups.push({ type: '', title: '', items: visible })
  const choose = (next: string) => {
    setType(next)
    setShown(PAGE)
  }
  return (
    <>
      <div className="panel carto-filters carto-object-filters">
        <div className="carto-filter-row">
          <input
            type="search"
            className="input carto-object-search"
            aria-label={t('cartoObjectSearch')}
            placeholder={t('cartoObjectSearch')}
            value={search}
            onChange={(e) => {
              setSearch(e.target.value)
              setShown(PAGE)
            }}
          />
          <label className="carto-filter-group">
            <span className="carto-filter-label">{t('cartoObjectType')}</span>
            <select className="select" value={type} onChange={(e) => choose(e.target.value)}>
              <option value="">{t('cartoAllTypes')}</option>
              {elementTypes.map((ty) => (
                <option key={ty.slug} value={ty.slug}>
                  {ty.title}
                </option>
              ))}
              <option value={RELATIONS_FILTER}>{t('cartoLayerRelations')}</option>
            </select>
          </label>
          <label className="carto-filter-group">
            <span className="carto-filter-label">{t('cartoOrigin')}</span>
            <select
              className="select"
              value={origin}
              onChange={(e) => {
                setFilter('origine', e.target.value)
                setShown(PAGE)
              }}
            >
              <option value="">{t('cartoOrigin_all')}</option>
              <option value="importes">{t('cartoOrigin_imported')}</option>
              <option value="main">{t('cartoOrigin_manual')}</option>
            </select>
          </label>
          {tagChoices.length > 0 ? (
            <label className="carto-filter-group">
              <span className="carto-filter-label">{t('cartoTagFilter')}</span>
              <select
                className="select"
                value={tagFilter}
                onChange={(e) => {
                  setFilter('tag', e.target.value)
                  setShown(PAGE)
                }}
              >
                <option value="">{t('cartoTagFilter_all')}</option>
                {tagChoices.map((tag) => (
                  <option key={tag} value={tag}>
                    {tag}
                  </option>
                ))}
              </select>
            </label>
          ) : null}
          <label className="carto-filter-group">
            <span className="carto-filter-label">{t('cartoSort')}</span>
            <select className="select" value={sort} onChange={(e) => setSort(e.target.value as Sort)}>
              <option value="name">{t('cartoSort_name')}</option>
              <option value="name_desc">{t('cartoSort_name_desc')}</option>
              <option value="updated">{t('cartoSort_updated')}</option>
            </select>
          </label>
          <label className="carto-filter-group">
            <span className="carto-filter-label">{t('cartoGrouping')}</span>
            <select className="select" value={grouping} onChange={(e) => setGrouping(e.target.value as Grouping)}>
              <option value="none">{t('cartoGrouping_none')}</option>
              <option value="type">{t('cartoGrouping_type')}</option>
            </select>
          </label>
          <div className="carto-filter-group carto-display" role="group" aria-label={t('cartoDisplay')}>
            {(['cards', 'list'] as Display[]).map((d) => (
              <button
                key={d}
                type="button"
                className={`curation-chip${display === d ? ' active' : ''}`}
                aria-pressed={display === d}
                onClick={() => setDisplay(d)}
              >
                {t(`cartoDisplay_${d}`)}
              </button>
            ))}
          </div>
          <FilterEditor all={allChoices} suggest={(prop) => knownValues(prop, pool, values)} onAdd={(c) => setFilters([...filters, c])} />
          {display === 'list' ? (
            <ColumnsMenu
              properties={extra.data ? offered : undefined}
              columns={columns}
              typeTitles={new Map(types.map((ty) => [ty.slug, ty.title]))}
              onChange={setColumns}
            />
          ) : null}
          <span className="carto-object-count">
            {t('cartoObjectsCount', { count: elements.length })} · {t('cartoRelationsCount', { count: relations.length })}
          </span>
        </div>
        <div className="carto-filter-group" role="group" aria-label={t('cartoObjectType')}>
          <Pill active={type === ''} label={t('cartoAll')} count={elements.length} onClick={() => choose('')} />
          {elementTypes.map((ty) => (
            <Pill key={ty.slug} active={type === ty.slug} label={ty.title} count={counts.get(ty.slug) ?? 0} onClick={() => choose(ty.slug)} />
          ))}
          <Pill
            active={type === RELATIONS_FILTER}
            label={t('cartoLayerRelations')}
            count={relations.length}
            onClick={() => choose(RELATIONS_FILTER)}
          />
        </div>
        {type === RELATIONS_FILTER && relationChoices.length > 1 ? (
          <fieldset className="carto-relation-types">
            <legend>{t('cartoRelationTypes')}</legend>
            {relationChoices.map((ty) => (
              <label key={ty.slug} className="carto-relation-type">
                <input type="checkbox" checked={relationShown(ty.slug)} onChange={() => toggleRelation(ty.slug)} />
                {ty.title} <span className="carto-pill-count">{relationCounts.get(ty.slug) ?? 0}</span>
              </label>
            ))}
          </fieldset>
        ) : null}
        {allChoices ? <FilterChips conditions={filters} all={allChoices} onRemove={(i) => setFilters(filters.filter((_, j) => j !== i))} /> : null}
      </div>
      {objects.length > 0 && visible.length === 0 ? (
        <div className="empty-note">
          {t('cartoObjectsNone')}
          {filters.length > 0 ? (
            <button type="button" className="btn btn-sm" onClick={() => setFilters([])}>
              {t('cartoFiltersClear')}
            </button>
          ) : null}
        </div>
      ) : null}
      {objects.length === 0 && !editable ? <p className="empty-note">{t('cartoObjectsEmpty')}</p> : null}
      {groups.map((group, index) => {
        const last = index === groups.length - 1
        const addCard =
          last && editable && type !== RELATIONS_FILTER && display === 'cards' ? (
            // Filtrée sur un type (Gael, 07/12/2026) : la vignette nomme ce type et la
            // fiche de création s'ouvre avec lui.
            <Link to={newObjectPath(titles.get(type) ? type : undefined)} className="carto-card carto-card-add">
              <span>{t('cartoNewObject')}</span>
              <span className="muted small">{titles.get(type) ?? t('cartoNewObjectHint')}</span>
            </Link>
          ) : null
        return (
          <section
            key={group.type || 'all'}
            className="stack carto-object-group"
            aria-label={group.type ? t('cartoGroupOf', { type: group.title }) : undefined}
          >
            {group.type ? (
              <h2 className="carto-detail-title">
                {group.title} · {totals.get(group.type) ?? group.items.length}
              </h2>
            ) : null}
            {display === 'cards' ? (
              <DisplayIcons icons={extra.data?.icons}>
              <div className="carto-grid carto-object-grid">
                {group.items.map((o) => (
                  <ObjectCard
                    key={o.ref}
                    object={o}
                    icon={icons.get(o.archimate)}
                    labels={labels[o.ref]}
                    columns={displayed}
                    values={values[o.ref]}
                    onRelate={editable ? () => setRelating(o) : null}
                  />
                ))}
                {addCard}
              </div>
              </DisplayIcons>
            ) : (
              <DisplayIcons icons={extra.data?.icons}>
                <ObjectTable
                  objects={group.items}
                  icons={icons}
                  label={group.type ? t('cartoGroupOf', { type: group.title }) : t('cartoObjectsTable')}
                  columns={columns.map((name) => extra.data?.properties.find((p) => p.name === name)).filter((p) => p !== undefined)}
                  values={values}
                  labels={labels}
                  sort={columnSort}
                  onSort={(prop) => setColumnSort((cur) => (cur?.prop === prop ? { prop, dir: cur.dir === 1 ? -1 : 1 } : { prop, dir: 1 }))}
                />
              </DisplayIcons>
            )}
          </section>
        )
      })}
      {relating ? (
        <RelateDialog
          spaceId={spaceId}
          branchId={branchId}
          catalog={catalog}
          source={relating}
          objects={objects}
          onClose={() => setRelating(null)}
        />
      ) : null}
      {sorted.length > visible.length ? (
        <div className="row carto-more">
          <span className="muted">{t('cartoObjectsShown', { shown: visible.length, total: sorted.length })}</span>
          <button type="button" className="btn" onClick={() => setShown((n) => n + PAGE)}>
            {t('cartoShowMore', { count: Math.min(PAGE, sorted.length - visible.length) })}
          </button>
        </div>
      ) : null}
    </>
  )
}

/** La vue en liste (ticket 4a168989) : une ligne ouvre la fiche. */
function ObjectTable({
  objects,
  icons,
  label,
  columns,
  values,
  labels,
  sort,
  onSort,
}: {
  objects: CartoObjectSummary[]
  icons: Map<string, string>
  label: string
  /** Colonnes ajoutées (ticket 7cbf87be), triables par leur en-tête. */
  columns: CartoObjectColumn[]
  values: Record<string, Record<string, unknown>>
  labels: Record<string, Record<string, string>>
  sort: { prop: string; dir: 1 | -1 } | null
  onSort: (prop: string) => void
}) {
  const { t, i18n } = useTranslation()
  const navigate = useNavigate()
  // Objet affiché mais fiche refusée sans droit « voir » (ticket 11e4a372) : toast, pas de
  // navigation.
  const fiche = useFicheGuard()
  const open = (o: CartoObjectSummary) => {
    if (fiche.attempt(ficheTargetOf(o))) navigate(cartoObjectPath(o.ref))
  }
  if (objects.length === 0) return null
  return (
    <div className="table-wrap">
      <table className="table carto-object-table" aria-label={label}>
        <thead>
          <tr>
            <th>{t('cartoKey')}</th>
            <th>{t('cartoName')}</th>
            <th>{t('cartoObjectType')}</th>
            <th>{t('cartoRelationsTitle')}</th>
            <th>{t('cartoListUpdated')}</th>
            {columns.map((c) => (
              <th key={c.name} aria-sort={sort?.prop === c.name ? (sort.dir === 1 ? 'ascending' : 'descending') : 'none'}>
                <button type="button" className="btn-link" onClick={() => onSort(c.name)}>
                  {c.title}
                  {sort?.prop === c.name ? (sort.dir === 1 ? ' ▲' : ' ▼') : ''}
                </button>
              </th>
            ))}
          </tr>
        </thead>
        <tbody>
          {objects.map((o) => (
            <tr
              key={o.ref}
              className="row-clickable"
              tabIndex={0}
              onClick={() => open(o)}
              onKeyDown={(e) => {
                if (e.key === 'Enter' && e.target === e.currentTarget) open(o)
              }}
            >
              <td className="mono">{o.key}</td>
              <td>
                <Link
                  to={cartoObjectPath(o.ref)}
                  onClick={(e) => {
                    e.stopPropagation()
                    fiche.guard(ficheTargetOf(o))(e)
                  }}
                >
                  {o.name}
                </Link>
                {o.state === 'created' ? <span className="badge carto-badge-new">{t('cartoNew')}</span> : null}
                {o.state === 'modified' ? <span className="badge badge-warn">{t('cartoUnpublished')}</span> : null}
                <ImportedBadge imports={o.imported_by} />
                <ObjectTagBadges tags={o.tags} />
              </td>
              <td>
                <span className="row carto-list-type">
                  {icons.get(o.archimate) ? <ArchimateIcon svg={icons.get(o.archimate)!} /> : null}
                  {o.type_title}
                </span>
              </td>
              <td>{o.relations}</td>
              <td className="mono muted small">{o.dates ? shortDate(o.dates.updated_at, i18n.resolvedLanguage) : '—'}</td>
              {columns.map((c) => (
                <td key={c.name}>
                  <ColumnCell column={c} value={values[o.ref]?.[c.name]} label={labels[o.ref]?.[c.name]} />
                </td>
              ))}
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  )
}

function Pill({ active, label, count, onClick }: { active: boolean; label: string; count: number; onClick: () => void }) {
  return (
    <button type="button" className={`curation-chip${active ? ' active' : ''}`} aria-pressed={active} onClick={onClick}>
      {label} <span className="carto-pill-count">{count}</span>
    </button>
  )
}

/** La vignette d'un objet (onglet Objets) ; reprise telle quelle pour le propriétaire d'un
 * contrat (ContractOwnerSection), choix de Gael du 10/12/2026 : même lecture partout. */
export function ObjectCard({
  object,
  icon,
  labels,
  columns,
  values,
  onRelate,
}: {
  object: CartoObjectSummary
  icon: string | undefined
  /** Propriété → label de sa valeur dans le référentiel lié (ticket 16802124). */
  labels?: Record<string, string>
  /** Ticket dac3b05f : les propriétés à affichage réglé, par nom ; leur valeur se rend
   *  comme dans les colonnes de la liste (icône, badge). Absent : le texte, comme avant. */
  columns?: Map<string, CartoObjectColumn>
  /** Les valeurs de l'objet, telles que les colonnes les lisent. */
  values?: Record<string, unknown>
  onRelate: (() => void) | null
}) {
  const { t, i18n } = useTranslation()
  const fiche = useFicheGuard()
  const dates = object.dates
  const when = dates
    ? dates.created_at === dates.updated_at
      ? t('cartoCreatedOn', { date: shortDate(dates.created_at, i18n.resolvedLanguage) })
      : t('cartoUpdatedOn', { date: shortDate(dates.updated_at, i18n.resolvedLanguage) })
    : t('cartoUnpublishedDate')
  return (
    // Toute la vignette ouvre la fiche (lien étendu) ; « Relier… » apparaît au survol.
    <article className="carto-card carto-card-link carto-object-card">
      <Link
        to={cartoObjectPath(object.ref)}
        className="carto-card-cover"
        aria-label={object.name}
        onClick={fiche.guard(ficheTargetOf(object))}
      />
      <div className="carto-object-head">
        <span className="carto-icon-tile">{icon ? <ArchimateIcon svg={icon} /> : null}</span>
        <span className="mono muted small">{object.type_title}</span>
        {object.state === 'created' ? <span className="badge carto-badge-new">{t('cartoNew')}</span> : null}
        {object.state === 'modified' ? <span className="badge badge-warn">{t('cartoUnpublished')}</span> : null}
        <ImportedBadge imports={object.imported_by} />
      </div>
      <h2 className="carto-card-title">{object.name}</h2>
      <span className="pill carto-key">{object.key}</span>
      {object.excerpt ? <p className="carto-excerpt">{object.excerpt}</p> : null}
      <ObjectTagBadges tags={object.tags} />
      {object.properties.length > 0 ? (
        <div className="carto-chips">
          {object.properties.map((p) => {
            const column = columns?.get(p.name)
            const value = values?.[p.name]
            return (
              <span key={p.name} className="carto-prop-chip">
                <span className="muted">{p.name}</span>{' '}
                {column && value !== undefined ? (
                  <ColumnCell column={column} value={value} label={labels?.[p.name]} />
                ) : (
                  (labels?.[p.name] ?? p.value)
                )}
              </span>
            )
          })}
        </div>
      ) : null}
      <div className="carto-card-foot">
        <span>{t('cartoRelationsCount', { count: object.relations })}</span>
        {onRelate ? (
          <button type="button" className="btn btn-sm carto-relate-btn" onClick={onRelate}>
            {t('cartoRelateShort')}
          </button>
        ) : null}
        <span className="mono muted small">{when}</span>
      </div>
    </article>
  )
}
