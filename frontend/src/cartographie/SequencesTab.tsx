import { Fragment, useMemo, useState } from 'react'
import type { ReactNode } from 'react'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { useTranslation } from 'react-i18next'
import { Link } from 'react-router-dom'
import { api } from '../apiClient'
import type { CartoObjectSummary, CartoSequenceSummary, CartoTypeSummary, ThemeReference } from '../apiClient'
import { errorMessages } from '../errors'
import { BusyButton } from '../components/BusyButton'
import { ErrorList } from '../components/ErrorList'
import { asciiLower } from '../slug'
import { shortDate } from './dates'
import { cartoObjectPath } from './ObjectsTab'
import { SequencePreview } from './SequencePreview'
import { DiagramExportDialog } from './DiagramExport'
import { AttachableTypes, useTypesAccepting } from './detailStandards'
import { DomainGroups } from './CartoDomains'
import { RenameSequenceDialog } from './SequenceDialogs'
import type { DomainMember } from './PlaceInDomain'
import { ancestorsOf, groupByObject, relationSources } from './objectGroups'
import type { ObjectGroup } from './objectGroups'

// Écran Séquences de la Cartographie (epic « Cartographie — diagrammes de séquence »),
// repris de l'écran Décisions : les diagrammes de séquence en vignettes, avec l'aperçu de
// leur dessin (participants et messages, lus par le serveur avec le parseur du paquet
// urban-sequence), une barre de filtre (recherche, Toutes / Rattachées / Non rattachées),
// « + Nouvelle séquence » et « Importer un fichier Mermaid ou PlantUML ». Une séquence non
// rattachée est signalée, avec « Rattacher… ». Rangées par domaine (ticket c3980ec3) ; « … »
// range aussi dans un domaine (ticket 6de133fd).

export const SEQUENCES_TAB_PATH = '/cartographie/sequences'

export function cartoSequencePath(key: string): string {
  return `${SEQUENCES_TAB_PATH}/${encodeURIComponent(key)}`
}

/** Ce qu'une écriture sur une séquence rend obsolète. */
export const SEQUENCE_INVALIDATED = ['carto-sequences', 'carto-sequence', 'carto-object', 'draft', 'draftChanges']

type Attachment = 'all' | 'attached' | 'unattached'

// Regrouper la liste par objet rattaché (Gael, 19/12/2026) ; le choix est gardé d'une visite
// à l'autre, sur ce navigateur.
type SequenceGrouping = 'none' | 'object'
const GROUPING_KEY = 'ossie.carto.sequences.grouping'

function storedGrouping(): SequenceGrouping {
  try {
    return window.localStorage.getItem(GROUPING_KEY) === 'object' ? 'object' : 'none'
  } catch {
    return 'none'
  }
}

export function SequencesTab({
  spaceId,
  branchId,
  sequences,
  editable,
  canUpdate = editable,
  canDelete = editable,
  onTheme = null,
  onPlace = null,
  canManageDomains = false,
  onNew,
  onImport,
  onAttach,
}: {
  spaceId: string
  branchId: string
  sequences: CartoSequenceSummary[]
  /** Créer / importer (droits par genre, ticket 6aee9bd6). */
  editable: boolean
  /** Rattacher (« modifier ») et supprimer : par défaut, comme `editable`. */
  canUpdate?: boolean
  canDelete?: boolean
  /** « Ajouter dans un thème » (ticket c3b4d25d) ; null sans le droit d'écrire les thèmes. */
  onTheme?: ((reference: ThemeReference, title: string) => void) | null
  /** « Ranger dans un domaine… » (ticket 6de133fd) ; null sans le droit de ranger ce genre. */
  onPlace?: ((member: DomainMember, title: string, current: string | null) => void) | null
  /** Créer, renommer, supprimer un domaine (`cartographie:write`). */
  canManageDomains?: boolean
  onNew: () => void
  onImport: () => void
  onAttach: (sequence: CartoSequenceSummary) => void
}) {
  const { t } = useTranslation()
  const queryClient = useQueryClient()
  const [search, setSearch] = useState('')
  const [attachment, setAttachment] = useState<Attachment>('all')
  const [grouping, setGroupingState] = useState<SequenceGrouping>(storedGrouping)
  const setGrouping = (value: SequenceGrouping) => {
    setGroupingState(value)
    try {
      window.localStorage.setItem(GROUPING_KEY, value)
    } catch {
      // Stockage indisponible : le choix vaut pour la visite.
    }
  }
  // Les objets et relations de la carto (même cache que la liste des objets) : le regroupement
  // suit les relations, et le filtre cherche aussi dans les objets qui contiennent l'objet
  // rattaché.
  const objects = useQuery({
    queryKey: ['carto-objects', spaceId, branchId],
    queryFn: () => api.listCartoObjects(spaceId, branchId),
  })
  const objectList = useMemo(() => objects.data?.objects ?? [], [objects.data])
  const containersText = useMemo(() => {
    const sources = relationSources(objectList)
    const byRef = new Map(objectList.map((o) => [o.ref, o]))
    const cache = new Map<string, string>()
    return (ref: string) => {
      let text = cache.get(ref)
      if (text === undefined) {
        text = ancestorsOf(ref, sources)
          .map((r) => {
            const o = byRef.get(r)
            return o ? `${o.name} ${o.key}` : r
          })
          .join(' ')
        cache.set(ref, text)
      }
      return text
    }
  }, [objectList])
  const [exporting, setExporting] = useState<CartoSequenceSummary | null>(null)
  const [renaming, setRenaming] = useState<CartoSequenceSummary | null>(null)
  const remove = useMutation({
    mutationFn: (key: string) => api.deleteCartoSequence(spaceId, branchId, key),
    onSuccess: async () => {
      await Promise.all(
        ['carto-sequences', 'carto-domains', 'carto-object', 'draft', 'draftChanges'].map((k) =>
          queryClient.invalidateQueries({ queryKey: [k] }),
        ),
      )
    },
  })
  // Les types auxquels une séquence se rattache (ticket 2e089666) : en tête et sur chaque vignette.
  const accepting = useTypesAccepting(spaceId, branchId, 'sequence')
  const card = (s: CartoSequenceSummary) => (
    <SequenceCard
      sequence={s}
      accepting={accepting}
      deleting={remove.isPending && remove.variables === s.key}
      onDelete={canDelete ? () => remove.mutate(s.key) : null}
      onTheme={onTheme ? () => onTheme({ type: 'sequence', id: s.key }, s.name) : null}
      onPlace={onPlace ? () => onPlace({ type: 'sequence', id: s.key }, s.name, s.domain ?? null) : null}
      onAttach={canUpdate ? () => onAttach(s) : null}
      onRename={canUpdate ? () => setRenaming(s) : null}
      onExport={() => setExporting(s)}
    />
  )
  const needle = asciiLower(search.trim())
  const filters = (
      <div className="panel carto-filters carto-object-filters">
        <div className="carto-filter-row">
          <input
            type="search"
            className="input carto-object-search"
            aria-label={t('cartoSequenceSearch')}
            placeholder={t('cartoSequenceSearch')}
            value={search}
            onChange={(e) => setSearch(e.target.value)}
          />
          <div className="carto-filter-group" role="group" aria-label={t('cartoDecisionAttachment')}>
            {(['all', 'attached', 'unattached'] as const).map((value) => (
              <button
                key={value}
                type="button"
                className={`curation-chip${attachment === value ? ' active' : ''}`}
                aria-pressed={attachment === value}
                onClick={() => setAttachment(value)}
              >
                {t(`cartoDecisionAttachment_${value}`)}
              </button>
            ))}
          </div>
          <label className="carto-filter-group">
            <span className="carto-filter-label">{t('cartoGrouping')}</span>
            <select className="select" value={grouping} onChange={(e) => setGrouping(e.target.value as SequenceGrouping)}>
              <option value="none">{t('cartoGrouping_none')}</option>
              <option value="object">{t('cartoGrouping_object')}</option>
            </select>
          </label>
          <span className="carto-object-count">{t('cartoSequencesCount', { count: sequences.length })}</span>
        </div>
      </div>
  )
  return (
    <>
      <AttachableTypes standard="sequence" types={accepting} />
      <ErrorList messages={remove.error ? errorMessages(t, remove.error) : []} />
      {exporting ? (
        <DiagramExportDialog
          spaceId={spaceId}
          branchId={branchId}
          kind="sequences"
          diagramKey={exporting.key}
          name={exporting.name}
          onClose={() => setExporting(null)}
        />
      ) : null}
      {renaming ? (
        <RenameSequenceDialog spaceId={spaceId} branchId={branchId} sequence={renaming} onClose={() => setRenaming(null)} />
      ) : null}
      <DomainGroups
        memberType="sequence"
        spaceId={spaceId}
        branchId={branchId}
        tabPath={SEQUENCES_TAB_PATH}
        tabLabel={t('cartoTabSequences')}
        items={sequences}
        keyOf={(s) => s.key}
        domainOf={(s) => s.domain}
        needle={needle}
        matchText={(s) =>
          !needle ||
          asciiLower(
            `${s.name} ${s.key} ${s.detail_of?.name ?? ''} ${s.detail_of?.key ?? ''} ${s.detail_of ? containersText(s.detail_of.ref) : ''}`,
          ).includes(needle)
        }
        othersFiltering={attachment !== 'all'}
        matchOthers={(s) => attachment === 'all' || (attachment === 'attached') === (s.detail_of !== null)}
        compare={compareSequences}
        renderCard={card}
        renderItems={
          grouping === 'object'
            ? (items) => <SequencesByObject items={items} objects={objectList} compare={compareSequences} card={card} />
            : null
        }
        addCard={
          editable ? (
            <div className="carto-card carto-card-add carto-model-add">
              <button type="button" className="carto-add-link" onClick={onNew}>
                {t('cartoNewSequence')}
              </button>
              <button type="button" className="carto-add-sub" onClick={onImport}>
                {t('cartoNewSequenceOrImport')}
              </button>
            </div>
          ) : null
        }
        canPlace={onPlace !== null}
        canManage={canManageDomains}
        countText={(count) => t('cartoSequencesCount', { count })}
        noneText={t('cartoSequencesNone')}
        emptyText={t('cartoSequencesEmpty')}
        gridClassName="carto-grid carto-model-grid"
        filters={filters}
      />
    </>
  )
}

function compareSequences(a: CartoSequenceSummary, b: CartoSequenceSummary): number {
  return a.name.localeCompare(b.name, undefined, { sensitivity: 'base' }) || a.key.localeCompare(b.key)
}

/** Les séquences regroupées par objet rattaché, l'objet cible d'une relation sous sa source. */
function SequencesByObject({
  items,
  objects,
  compare,
  card,
}: {
  items: CartoSequenceSummary[]
  objects: readonly CartoObjectSummary[]
  compare: (a: CartoSequenceSummary, b: CartoSequenceSummary) => number
  card: (s: CartoSequenceSummary) => ReactNode
}) {
  const { t } = useTranslation()
  const { groups, loose } = groupByObject(items, (s) => s.detail_of?.ref ?? null, objects, compare)
  const grid = (xs: CartoSequenceSummary[]) =>
    xs.length > 0 ? (
      <div className="carto-grid carto-model-grid">
        {xs.map((s) => (
          <Fragment key={s.key}>{card(s)}</Fragment>
        ))}
      </div>
    ) : null
  const group = (g: ObjectGroup<CartoSequenceSummary>, path: string): ReactNode => (
    <details key={path} className="carto-object-group" open>
      <summary className="carto-object-group-head">
        <Link to={cartoObjectPath(g.ref)} className="carto-object-group-label">
          {g.label}
        </Link>
        {g.typeTitle ? <span className="pill">{g.typeTitle}</span> : null}
        <span className="muted small">{t('cartoSequencesCount', { count: g.count })}</span>
      </summary>
      <div className="carto-object-group-body stack stack-tight">
        {grid(g.items)}
        {g.children.map((c) => group(c, `${path}>${c.ref}`))}
      </div>
    </details>
  )
  return (
    <div className="stack carto-object-groups">
      {groups.map((g) => group(g, g.ref))}
      {loose.length > 0 ? (
        <details className="carto-object-group" open>
          <summary className="carto-object-group-head">
            <span className="carto-object-group-label">{t('cartoGroupingUnattached')}</span>
            <span className="muted small">{t('cartoSequencesCount', { count: loose.length })}</span>
          </summary>
          <div className="carto-object-group-body">{grid(loose)}</div>
        </details>
      ) : null}
    </div>
  )
}

function SequenceCard({
  sequence,
  accepting,
  deleting,
  onDelete,
  onTheme,
  onPlace,
  onAttach,
  onRename,
  onExport,
}: {
  sequence: CartoSequenceSummary
  accepting: CartoTypeSummary[] | undefined
  deleting: boolean
  onDelete: (() => void) | null
  onTheme: (() => void) | null
  /** « Ranger dans un domaine… » (ticket 6de133fd) ; absent sans le droit. */
  onPlace: (() => void) | null
  onAttach: (() => void) | null
  /** « Renommer… » (Gael, 20/12/2026) ; absent sans le droit de modifier. */
  onRename: (() => void) | null
  /** « Exporter… » (ticket d4cf683f) : toujours au menu, l'export n'écrit rien. */
  onExport: () => void
}) {
  const { t, i18n } = useTranslation()
  const [menu, setMenu] = useState<'closed' | 'open' | 'confirm'>('closed')
  const dates = sequence.dates
  const when = dates
    ? dates.created_at === dates.updated_at
      ? t('cartoCreatedOn', { date: shortDate(dates.created_at, i18n.resolvedLanguage) })
      : t('cartoUpdatedOn', { date: shortDate(dates.updated_at, i18n.resolvedLanguage) })
    : t('cartoUnpublishedDate')
  const detail = sequence.detail_of
  return (
    <article className="carto-card carto-card-link carto-object-card carto-model-card">
      <Link to={cartoSequencePath(sequence.key)} className="carto-card-cover" aria-label={sequence.name} />
      <div className="carto-model-thumb">
        <SequencePreview preview={sequence.preview} />
      </div>
      <div className="carto-model-body">
        <div className="carto-object-head">
          <h2 className="carto-card-title">{sequence.name}</h2>
          {sequence.state === 'created' ? <span className="badge carto-badge-new">{t('cartoNew')}</span> : null}
          {sequence.state === 'modified' ? <span className="badge badge-warn">{t('cartoUnpublished')}</span> : null}
        </div>
        <span className="pill carto-key">{sequence.key}</span>
        {detail ? (
          <p className="carto-process-detail">
            {t('cartoDecisionDetailOf')}{' '}
            <Link to={cartoObjectPath(detail.ref)} className="carto-over-cover">
              {detail.name ?? detail.key}
            </Link>
          </p>
        ) : (
          <p className="carto-model-warn">{t('cartoSequenceUnattached')}</p>
        )}
        <AttachableTypes standard="sequence" types={accepting} compact />
        {sequence.errors > 0 ? <p className="carto-model-warn">{t('cartoModelProblems', { count: sequence.errors })}</p> : null}
        <div className="carto-chips">
          <span className="carto-prop-chip">{t('cartoSequenceParticipantsCount', { count: sequence.participants_count })}</span>
          <span className="carto-prop-chip">{t('cartoSequenceMessagesCount', { count: sequence.messages_count })}</span>
          <span className="carto-prop-chip">{t('cartoSequenceParticipantsLinked', { count: sequence.participants_linked })}</span>
          <span className="carto-prop-chip">{t('cartoSequenceMessagesLinked', { count: sequence.messages_linked })}</span>
          {/* Les objets liés au diagramme entier (`diagram.references`, ticket d5c307a2). */}
          <span className="carto-prop-chip">{t('cartoSequenceObjectsLinked', { count: sequence.references_count ?? 0 })}</span>
        </div>
      </div>
      <div className="carto-card-foot">
        <span>{when}</span>
        {!detail && onAttach ? (
          <button type="button" className="btn btn-sm carto-over-cover carto-process-attach" onClick={onAttach}>
            {t('cartoProcessAttach')}
          </button>
        ) : (
          <span className="mono muted small carto-model-author">{dates?.updated_by ?? ''}</span>
        )}
        <span className="carto-model-actions">
          <button
              type="button"
              className="btn btn-sm"
              aria-label={t('cartoSequenceMenu')}
              aria-expanded={menu !== 'closed'}
              onClick={() => setMenu(menu === 'closed' ? 'open' : 'closed')}
            >
              {'…'}
            </button>
          <Link to={cartoSequencePath(sequence.key)} className="btn btn-sm btn-primary">
            {t('cartoModelOpen')}
          </Link>
        </span>
        {menu !== 'closed' ? (
          <div className="carto-model-menu" role="menu">
            {menu === 'open' ? (
              <>
                <button
                  type="button"
                  role="menuitem"
                  className="btn btn-sm"
                  onClick={() => {
                    setMenu('closed')
                    onExport()
                  }}
                >
                  {t('exportMenu')}
                </button>
                {onRename ? (
                  <button
                    type="button"
                    role="menuitem"
                    className="btn btn-sm"
                    onClick={() => {
                      setMenu('closed')
                      onRename()
                    }}
                  >
                    {t('cartoRenameMenu')}
                  </button>
                ) : null}
                {onTheme ? (
                  <button
                    type="button"
                    role="menuitem"
                    className="btn btn-sm"
                    onClick={() => {
                      setMenu('closed')
                      onTheme()
                    }}
                  >
                    {t('themeAddToThemes')}
                  </button>
                ) : null}
                {onPlace ? (
                  <button
                    type="button"
                    role="menuitem"
                    className="btn btn-sm"
                    onClick={() => {
                      setMenu('closed')
                      onPlace()
                    }}
                  >
                    {t('cartoDomainPlace')}
                  </button>
                ) : null}
                {onDelete ? (
                  <button type="button" role="menuitem" className="btn btn-sm" onClick={() => setMenu('confirm')}>
                    {t('cartoDeleteSequence')}
                  </button>
                ) : null}
              </>
            ) : (
              <>
                <BusyButton
                  type="button"
                  className="btn btn-sm btn-danger"
                  busy={deleting}
                  busyText={t('cartoDeleteBusy')}
                  onClick={onDelete ?? undefined}
                >
                  {t('cartoDeleteModelYes')}
                </BusyButton>
                <button type="button" className="btn btn-sm" onClick={() => setMenu('closed')}>
                  {t('cancelEdit')}
                </button>
              </>
            )}
          </div>
        ) : null}
      </div>
    </article>
  )
}
