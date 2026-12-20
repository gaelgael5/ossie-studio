import { useState } from 'react'
import { useMutation, useQueryClient } from '@tanstack/react-query'
import { useTranslation } from 'react-i18next'
import { Link } from 'react-router-dom'
import { api } from '../apiClient'
import type { CartoProcessSummary, CartoTypeSummary, ThemeReference } from '../apiClient'
import { errorMessages } from '../errors'
import { BusyButton } from '../components/BusyButton'
import { ErrorList } from '../components/ErrorList'
import { asciiLower } from '../slug'
import { shortDate } from './dates'
import { cartoObjectPath } from './ObjectsTab'
import { ProcessPreview } from './ProcessPreview'
import { DiagramExportDialog } from './DiagramExport'
import { AttachableTypes, useTypesAccepting } from './detailStandards'
import { DomainGroups } from './CartoDomains'
import { RenameProcessDialog } from './ProcessDialogs'
import type { DomainMember } from './PlaceInDomain'

// Écran Processus de la Cartographie, ouvert par le menu « Cartographie ▾ » (epic
// « Cartographie — processus BPMN », ticket 7e061c3e, maquette validée par Gael) : les processus BPMN en vignettes,
// avec l'aperçu de leur dessin, une barre de filtre (recherche, Tous / Rattachés / Non
// rattachés, participant), « + Nouveau processus » et « Importer un fichier BPMN ». Un
// processus non rattaché à un processus métier est signalé, avec « Rattacher… ». Rangés par
// domaine (ticket c3980ec3) ; « … » range aussi dans un domaine (ticket 6de133fd).

export const PROCESSES_TAB_PATH = '/cartographie/processus'

export function cartoProcessPath(key: string): string {
  return `${PROCESSES_TAB_PATH}/${encodeURIComponent(key)}`
}

type Attachment = 'all' | 'attached' | 'unattached'

export function ProcessesTab({
  spaceId,
  branchId,
  processes,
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
  processes: CartoProcessSummary[]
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
  onAttach: (process: CartoProcessSummary) => void
}) {
  const { t } = useTranslation()
  const queryClient = useQueryClient()
  const [search, setSearch] = useState('')
  const [attachment, setAttachment] = useState<Attachment>('all')
  const [pool, setPool] = useState('')
  const [exporting, setExporting] = useState<CartoProcessSummary | null>(null)
  const [renaming, setRenaming] = useState<CartoProcessSummary | null>(null)
  const remove = useMutation({
    mutationFn: (key: string) => api.deleteCartoProcess(spaceId, branchId, key),
    onSuccess: async () => {
      await Promise.all(
        ['carto-processes', 'carto-domains', 'carto-object', 'draft', 'draftChanges'].map((k) =>
          queryClient.invalidateQueries({ queryKey: [k] }),
        ),
      )
    },
  })
  const pools = [...new Set(processes.flatMap((p) => p.pools))].sort((a, b) => a.localeCompare(b))
  // Les types auxquels un processus se rattache (ticket 2e089666) : en tête et sur chaque vignette.
  const accepting = useTypesAccepting(spaceId, branchId, 'bpmn')
  const needle = asciiLower(search.trim())
  const filters = (
      <div className="panel carto-filters carto-object-filters">
        <div className="carto-filter-row">
          <input
            type="search"
            className="input carto-object-search"
            aria-label={t('cartoProcessSearch')}
            placeholder={t('cartoProcessSearch')}
            value={search}
            onChange={(e) => setSearch(e.target.value)}
          />
          <div className="carto-filter-group" role="group" aria-label={t('cartoProcessAttachment')}>
            {(['all', 'attached', 'unattached'] as const).map((value) => (
              <button
                key={value}
                type="button"
                className={`curation-chip${attachment === value ? ' active' : ''}`}
                aria-pressed={attachment === value}
                onClick={() => setAttachment(value)}
              >
                {t(`cartoProcessAttachment_${value}`)}
              </button>
            ))}
          </div>
          <label className="carto-filter-group">
            <span className="carto-filter-label">{t('cartoProcessParticipant')}</span>
            <select className="select carto-model-contains" value={pool} onChange={(e) => setPool(e.target.value)}>
              <option value="">{t('cartoModelContainsAll')}</option>
              {pools.map((name) => (
                <option key={name} value={name}>
                  {name}
                </option>
              ))}
            </select>
          </label>
          <span className="carto-object-count">{t('cartoProcessesCount', { count: processes.length })}</span>
        </div>
      </div>
  )
  return (
    <>
      <AttachableTypes standard="bpmn" types={accepting} />
      <ErrorList messages={remove.error ? errorMessages(t, remove.error) : []} />
      {exporting ? (
        <DiagramExportDialog
          spaceId={spaceId}
          branchId={branchId}
          kind="processus"
          diagramKey={exporting.key}
          name={exporting.name}
          onClose={() => setExporting(null)}
        />
      ) : null}
      {renaming ? (
        <RenameProcessDialog spaceId={spaceId} branchId={branchId} process={renaming} onClose={() => setRenaming(null)} />
      ) : null}
      <DomainGroups
        memberType="processus"
        spaceId={spaceId}
        branchId={branchId}
        tabPath={PROCESSES_TAB_PATH}
        tabLabel={t('cartoTabProcesses')}
        items={processes}
        keyOf={(p) => p.key}
        domainOf={(p) => p.domain}
        needle={needle}
        matchText={(p) => !needle || asciiLower(`${p.name} ${p.key} ${p.detail_of?.name ?? ''}`).includes(needle)}
        othersFiltering={attachment !== 'all' || pool !== ''}
        matchOthers={(p) =>
          (attachment === 'all' || (attachment === 'attached') === (p.detail_of !== null)) && (!pool || p.pools.includes(pool))
        }
        compare={(a, b) => a.name.localeCompare(b.name, undefined, { sensitivity: 'base' }) || a.key.localeCompare(b.key)}
        renderCard={(p) => (
          <ProcessCard
            process={p}
            accepting={accepting}
            deleting={remove.isPending && remove.variables === p.key}
            onDelete={canDelete ? () => remove.mutate(p.key) : null}
            onTheme={onTheme ? () => onTheme({ type: 'processus', id: p.key }, p.name) : null}
            onPlace={onPlace ? () => onPlace({ type: 'processus', id: p.key }, p.name, p.domain ?? null) : null}
            onAttach={canUpdate ? () => onAttach(p) : null}
            onRename={canUpdate ? () => setRenaming(p) : null}
            onExport={() => setExporting(p)}
          />
        )}
        addCard={
          editable ? (
            <div className="carto-card carto-card-add carto-model-add">
              <button type="button" className="carto-add-link" onClick={onNew}>
                {t('cartoNewProcess')}
              </button>
              <button type="button" className="carto-add-sub" onClick={onImport}>
                {t('cartoNewProcessOrImport')}
              </button>
            </div>
          ) : null
        }
        canPlace={onPlace !== null}
        canManage={canManageDomains}
        countText={(count) => t('cartoProcessesCount', { count })}
        noneText={t('cartoProcessesNone')}
        emptyText={t('cartoProcessesEmpty')}
        gridClassName="carto-grid carto-model-grid"
        filters={filters}
      />
    </>
  )
}

function ProcessCard({
  process,
  accepting,
  deleting,
  onDelete,
  onTheme,
  onPlace,
  onAttach,
  onRename,
  onExport,
}: {
  process: CartoProcessSummary
  accepting: CartoTypeSummary[] | undefined
  deleting: boolean
  onDelete: (() => void) | null
  onTheme: (() => void) | null
  /** « Ranger dans un domaine… » (ticket 6de133fd) ; absent sans le droit. */
  onPlace: (() => void) | null
  onAttach: (() => void) | null
  /** « Renommer… » (Gael, 20/12/2026) ; absent sans le droit de modifier. */
  onRename: (() => void) | null
  /** « Exporter… » (ticket 9a7e6794) : toujours au menu, l'export n'écrit rien. */
  onExport: () => void
}) {
  const { t, i18n } = useTranslation()
  const [menu, setMenu] = useState<'closed' | 'open' | 'confirm'>('closed')
  const dates = process.dates
  const when = dates
    ? dates.created_at === dates.updated_at
      ? t('cartoCreatedOn', { date: shortDate(dates.created_at, i18n.resolvedLanguage) })
      : t('cartoUpdatedOn', { date: shortDate(dates.updated_at, i18n.resolvedLanguage) })
    : t('cartoUnpublishedDate')
  const detail = process.detail_of
  return (
    <article className="carto-card carto-card-link carto-object-card carto-model-card">
      <Link to={cartoProcessPath(process.key)} className="carto-card-cover" aria-label={process.name} />
      <div className="carto-model-thumb">
        <ProcessPreview preview={process.preview} />
      </div>
      <div className="carto-model-body">
        <div className="carto-object-head">
          <h2 className="carto-card-title">{process.name}</h2>
          {process.state === 'created' ? <span className="badge carto-badge-new">{t('cartoNew')}</span> : null}
          {process.state === 'modified' ? <span className="badge badge-warn">{t('cartoUnpublished')}</span> : null}
        </div>
        <span className="pill carto-key">{process.key}</span>
        {detail ? (
          <p className="carto-process-detail">
            {t('cartoProcessDetailOf')}{' '}
            <Link to={cartoObjectPath(detail.ref)} className="carto-over-cover">
              {detail.name ?? detail.key}
            </Link>
          </p>
        ) : (
          <p className="carto-model-warn">{t('cartoProcessUnattached')}</p>
        )}
        <AttachableTypes standard="bpmn" types={accepting} compact />
        {process.errors > 0 ? <p className="carto-model-warn">{t('cartoModelProblems', { count: process.errors })}</p> : null}
        <div className="carto-chips">
          <span className="carto-prop-chip">{t('cartoParticipantsCount', { count: process.participants })}</span>
          <span className="carto-prop-chip">{t('cartoLanesCount', { count: process.lanes })}</span>
          <span className="carto-prop-chip">{t('cartoAttachedCount', { count: process.attached })}</span>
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
              aria-label={t('cartoProcessMenu')}
              aria-expanded={menu !== 'closed'}
              onClick={() => setMenu(menu === 'closed' ? 'open' : 'closed')}
            >
              {'…'}
            </button>
          <Link to={cartoProcessPath(process.key)} className="btn btn-sm btn-primary">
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
                    {t('cartoDeleteProcess')}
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
