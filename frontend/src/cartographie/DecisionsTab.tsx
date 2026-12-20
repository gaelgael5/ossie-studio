import { useState } from 'react'
import { useMutation, useQueryClient } from '@tanstack/react-query'
import { useTranslation } from 'react-i18next'
import { Link } from 'react-router-dom'
import { api } from '../apiClient'
import type { CartoDecisionSummary, CartoTypeSummary, ThemeReference } from '../apiClient'
import { errorMessages } from '../errors'
import { BusyButton } from '../components/BusyButton'
import { ErrorList } from '../components/ErrorList'
import { asciiLower } from '../slug'
import { shortDate } from './dates'
import { DecisionPreview } from './DecisionPreview'
import { DiagramExportDialog } from './DiagramExport'
import { cartoObjectPath } from './ObjectsTab'
import { AttachableTypes, useTypesAccepting } from './detailStandards'
import { DomainGroups } from './CartoDomains'
import { RenameDecisionDialog } from './DecisionDialogs'
import type { DomainMember } from './PlaceInDomain'

// Écran Décisions de la Cartographie (epic « Cartographie — décisions DMN », ticket
// c5a78542), sur le modèle de l'écran Processus (Gael, 30/11 : « ok ») : les décisions DMN
// en vignettes, avec l'aperçu de leur dessin, une barre de filtre (recherche, Toutes /
// Rattachées / Non rattachées), « + Nouvelle décision » et « Importer un fichier DMN ».
// Une décision non rattachée est signalée, avec « Rattacher… ». Rangées par domaine (ticket
// c3980ec3) ; « … » range aussi dans un domaine (ticket 6de133fd).

export const DECISIONS_TAB_PATH = '/cartographie/decisions'

export function cartoDecisionPath(key: string): string {
  return `${DECISIONS_TAB_PATH}/${encodeURIComponent(key)}`
}

type Attachment = 'all' | 'attached' | 'unattached'

export function DecisionsTab({
  spaceId,
  branchId,
  decisions,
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
  decisions: CartoDecisionSummary[]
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
  onAttach: (decision: CartoDecisionSummary) => void
}) {
  const { t } = useTranslation()
  const queryClient = useQueryClient()
  const [search, setSearch] = useState('')
  const [attachment, setAttachment] = useState<Attachment>('all')
  const [exporting, setExporting] = useState<CartoDecisionSummary | null>(null)
  const [renaming, setRenaming] = useState<CartoDecisionSummary | null>(null)
  const remove = useMutation({
    mutationFn: (key: string) => api.deleteCartoDecision(spaceId, branchId, key),
    onSuccess: async () => {
      await Promise.all(
        ['carto-decisions', 'carto-domains', 'carto-object', 'draft', 'draftChanges'].map((k) =>
          queryClient.invalidateQueries({ queryKey: [k] }),
        ),
      )
    },
  })
  // Les types auxquels une décision se rattache (ticket 2e089666) : en tête et sur chaque vignette.
  const accepting = useTypesAccepting(spaceId, branchId, 'dmn')
  const needle = asciiLower(search.trim())
  const filters = (
      <div className="panel carto-filters carto-object-filters">
        <div className="carto-filter-row">
          <input
            type="search"
            className="input carto-object-search"
            aria-label={t('cartoDecisionSearch')}
            placeholder={t('cartoDecisionSearch')}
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
          <span className="carto-object-count">{t('cartoDecisionsCount', { count: decisions.length })}</span>
        </div>
      </div>
  )
  return (
    <>
      <AttachableTypes standard="dmn" types={accepting} />
      <ErrorList messages={remove.error ? errorMessages(t, remove.error) : []} />
      {exporting ? (
        <DiagramExportDialog
          spaceId={spaceId}
          branchId={branchId}
          kind="decisions"
          diagramKey={exporting.key}
          name={exporting.name}
          onClose={() => setExporting(null)}
        />
      ) : null}
      {renaming ? (
        <RenameDecisionDialog spaceId={spaceId} branchId={branchId} decision={renaming} onClose={() => setRenaming(null)} />
      ) : null}
      <DomainGroups
        memberType="decision"
        spaceId={spaceId}
        branchId={branchId}
        tabPath={DECISIONS_TAB_PATH}
        tabLabel={t('cartoTabDecisions')}
        items={decisions}
        keyOf={(d) => d.key}
        domainOf={(d) => d.domain}
        needle={needle}
        matchText={(d) => !needle || asciiLower(`${d.name} ${d.key} ${d.detail_of?.name ?? ''}`).includes(needle)}
        othersFiltering={attachment !== 'all'}
        matchOthers={(d) => attachment === 'all' || (attachment === 'attached') === (d.detail_of !== null)}
        compare={(a, b) => a.name.localeCompare(b.name, undefined, { sensitivity: 'base' }) || a.key.localeCompare(b.key)}
        renderCard={(d) => (
          <DecisionCard
            decision={d}
            accepting={accepting}
            deleting={remove.isPending && remove.variables === d.key}
            onDelete={canDelete ? () => remove.mutate(d.key) : null}
            onTheme={onTheme ? () => onTheme({ type: 'decision', id: d.key }, d.name) : null}
            onPlace={onPlace ? () => onPlace({ type: 'decision', id: d.key }, d.name, d.domain ?? null) : null}
            onAttach={canUpdate ? () => onAttach(d) : null}
            onRename={canUpdate ? () => setRenaming(d) : null}
            onExport={() => setExporting(d)}
          />
        )}
        addCard={
          editable ? (
            <div className="carto-card carto-card-add carto-model-add">
              <button type="button" className="carto-add-link" onClick={onNew}>
                {t('cartoNewDecision')}
              </button>
              <button type="button" className="carto-add-sub" onClick={onImport}>
                {t('cartoNewDecisionOrImport')}
              </button>
            </div>
          ) : null
        }
        canPlace={onPlace !== null}
        canManage={canManageDomains}
        countText={(count) => t('cartoDecisionsCount', { count })}
        noneText={t('cartoDecisionsNone')}
        emptyText={t('cartoDecisionsEmpty')}
        gridClassName="carto-grid carto-model-grid"
        filters={filters}
      />
    </>
  )
}

function DecisionCard({
  decision,
  accepting,
  deleting,
  onDelete,
  onTheme,
  onPlace,
  onAttach,
  onRename,
  onExport,
}: {
  decision: CartoDecisionSummary
  accepting: CartoTypeSummary[] | undefined
  deleting: boolean
  onDelete: (() => void) | null
  onTheme: (() => void) | null
  /** « Ranger dans un domaine… » (ticket 6de133fd) ; absent sans le droit. */
  onPlace: (() => void) | null
  onAttach: (() => void) | null
  /** « Renommer… » (Gael, 20/12/2026) ; absent sans le droit de modifier. */
  onRename: (() => void) | null
  /** « Exporter… » (ticket 13c856d1 ; Gael, 05/12/2026) : toujours au menu, comme pour les
   * modèles, les séquences et les processus — l'export n'écrit rien. */
  onExport: () => void
}) {
  const { t, i18n } = useTranslation()
  const [menu, setMenu] = useState<'closed' | 'open' | 'confirm'>('closed')
  const dates = decision.dates
  const when = dates
    ? dates.created_at === dates.updated_at
      ? t('cartoCreatedOn', { date: shortDate(dates.created_at, i18n.resolvedLanguage) })
      : t('cartoUpdatedOn', { date: shortDate(dates.updated_at, i18n.resolvedLanguage) })
    : t('cartoUnpublishedDate')
  const detail = decision.detail_of
  return (
    <article className="carto-card carto-card-link carto-object-card carto-model-card">
      <Link to={cartoDecisionPath(decision.key)} className="carto-card-cover" aria-label={decision.name} />
      <div className="carto-model-thumb">
        <DecisionPreview preview={decision.preview} />
      </div>
      <div className="carto-model-body">
        <div className="carto-object-head">
          <h2 className="carto-card-title">{decision.name}</h2>
          {decision.state === 'created' ? <span className="badge carto-badge-new">{t('cartoNew')}</span> : null}
          {decision.state === 'modified' ? <span className="badge badge-warn">{t('cartoUnpublished')}</span> : null}
        </div>
        <span className="pill carto-key">{decision.key}</span>
        {detail ? (
          <p className="carto-process-detail">
            {t('cartoDecisionDetailOf')}{' '}
            <Link to={cartoObjectPath(detail.ref)} className="carto-over-cover">
              {detail.name ?? detail.key}
            </Link>
          </p>
        ) : (
          <p className="carto-model-warn">{t('cartoDecisionUnattached')}</p>
        )}
        <AttachableTypes standard="dmn" types={accepting} compact />
        {decision.errors > 0 ? <p className="carto-model-warn">{t('cartoModelProblems', { count: decision.errors })}</p> : null}
        <div className="carto-chips">
          <span className="carto-prop-chip">{t('cartoDmnDecisionsCount', { count: decision.decisions })}</span>
          <span className="carto-prop-chip">{t('cartoDmnInputsCount', { count: decision.inputs })}</span>
          <span className="carto-prop-chip">{t('cartoDmnSourcesCount', { count: decision.sources })}</span>
          {decision.unattached_inputs > 0 ? (
            <span className="carto-prop-chip carto-chip-warn">
              {t('cartoDmnUnattachedInputs', { count: decision.unattached_inputs })}
            </span>
          ) : null}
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
            aria-label={t('cartoDecisionMenu')}
            aria-expanded={menu !== 'closed'}
            onClick={() => setMenu(menu === 'closed' ? 'open' : 'closed')}
          >
            {'…'}
          </button>
          <Link to={cartoDecisionPath(decision.key)} className="btn btn-sm btn-primary">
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
                    {t('cartoDeleteDecision')}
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
