import { Fragment, useState } from 'react'
import { useTranslation } from 'react-i18next'
import type { CartoMatrixData, CartoTreeTag, CartoView } from '../apiClient'
import { RelatedDoc } from './RelationChevrons'
import type { RelatedItem } from './RelationChevrons'
import { ObjectsFilter } from './TypePresentations'
import type { ViewEditorProps, ViewFormat, ViewRenderProps } from './viewFormats'

// La vue « Matrice » des relations (ticket a6024b5f, epic « Mise en forme des relations -
// Matrice »), format du bloc « Vues des relations » (9dcdab3d).
//
// Mode Couverture : en lignes, les objets atteints depuis l'objet de la fiche par une
// relation (profondeur 2 : groupés sous leur parent, en intertitre) ; en colonnes, les
// objets reliés aux lignes par une autre relation ; une case compte ces relations. Le
// serveur calcule lignes, colonnes et cases (avec les relations comptées).
//
// Rendu : en-têtes de lignes et de colonnes fixes, défilement dans la zone dans les deux
// sens ; case non vide sur un fond d'autant plus soutenu que le nombre est grand (paliers
// 1, 2, 3 et +, texte contrasté) ; survol : ligne et colonne mises en évidence. Clic sur un
// en-tête : sa documentation sous la zone ; clic sur une case : la liste des relations
// comptées, chacune recliquable pour son détail ; recliquer la case referme.

/** Les paliers des cases non vides (1, 2, 3 et +) : fond et texte, contraste ≥ 4,5:1. */
export const MATRIX_TIERS = [
  { background: '#d7ecea', color: '#0d1c26' },
  { background: '#8cc9c3', color: '#0d1c26' },
  { background: '#0b6e6a', color: '#ffffff' },
] as const

const tierOf = (count: number) => MATRIX_TIERS[Math.min(count, MATRIX_TIERS.length) - 1]

function itemOf(o: CartoTreeTag): RelatedItem {
  return { name: o.name, key: o.key, ref: o.ref, exists: true, documentation: o.documentation }
}

type Axis = { relation?: string; sens?: 'sortantes' | 'entrantes'; objets?: string[]; profondeur?: number }

function axisOf(view: CartoView, key: 'lignes' | 'colonnes'): Axis {
  const raw = view[key]
  return raw && typeof raw === 'object' ? (raw as Axis) : {}
}

export function MatrixEditor({ view, rank, relationTypes, objectTypes, disabled, onChange }: ViewEditorProps) {
  const { t } = useTranslation()
  const rows = axisOf(view, 'lignes')
  const cols = axisOf(view, 'colonnes')
  const set = (key: 'lignes' | 'colonnes', patch: Axis) => onChange({ ...view, [key]: { ...axisOf(view, key), ...patch } })
  const relationSelect = (key: 'lignes' | 'colonnes', value: string | undefined, label: string) => (
    <select className="select" aria-label={label} value={value ?? ''} disabled={disabled} onChange={(e) => set(key, { relation: e.target.value })}>
      <option value="">{t('cartoPresentationChooseRelation')}</option>
      {relationTypes.map((rt) => (
        <option key={rt.slug} value={rt.slug}>
          {rt.title}
        </option>
      ))}
    </select>
  )
  const directionSelect = (key: 'lignes' | 'colonnes', value: string | undefined, label: string) => (
    <select
      className="select carto-presentation-direction"
      aria-label={label}
      value={value ?? 'sortantes'}
      disabled={disabled}
      onChange={(e) => set(key, { sens: e.target.value as Axis['sens'] })}
    >
      <option value="sortantes">{t('cartoPresentationOutgoing')}</option>
      <option value="entrantes">{t('cartoPresentationIncoming')}</option>
    </select>
  )
  return (
    <div className="stack carto-matrix-editor">
      <select
        className="select"
        aria-label={t('cartoMatrixModeOf', { rank })}
        value={String(view.mode ?? 'couverture')}
        disabled={disabled}
        onChange={(e) => onChange({ ...view, mode: e.target.value })}
      >
        <option value="couverture">{t('cartoMatrixModeCoverage')}</option>
      </select>
      <div className="row carto-tree-label-line" role="group" aria-label={t('cartoMatrixRowsOf', { rank })}>
        <span className="muted small">{t('cartoMatrixRows')}</span>
        {relationSelect('lignes', rows.relation, t('cartoMatrixRowsRelationOf', { rank }))}
        {directionSelect('lignes', rows.sens, t('cartoMatrixRowsDirectionOf', { rank }))}
        <ObjectsFilter
          objectTypes={objectTypes}
          value={rows.objets ?? []}
          rank={rank}
          disabled={disabled}
          label={t('cartoMatrixRowsObjectsOf', { rank })}
          onChange={(objets) => set('lignes', { objets })}
        />
        <select
          className="select carto-presentation-direction"
          aria-label={t('cartoMatrixRowsDepthOf', { rank })}
          value={String(rows.profondeur ?? 1)}
          disabled={disabled}
          onChange={(e) => set('lignes', { profondeur: Number(e.target.value) })}
        >
          <option value="1">{t('cartoMatrixDepth1')}</option>
          <option value="2">{t('cartoMatrixDepth2')}</option>
        </select>
      </div>
      <div className="row carto-tree-label-line" role="group" aria-label={t('cartoMatrixColumnsOf', { rank })}>
        <span className="muted small">{t('cartoMatrixColumns')}</span>
        {relationSelect('colonnes', cols.relation, t('cartoMatrixColumnsRelationOf', { rank }))}
        {directionSelect('colonnes', cols.sens, t('cartoMatrixColumnsDirectionOf', { rank }))}
        <ObjectsFilter
          objectTypes={objectTypes}
          value={cols.objets ?? []}
          rank={rank}
          disabled={disabled}
          label={t('cartoMatrixColumnsObjectsOf', { rank })}
          onChange={(objets) => set('colonnes', { objets })}
        />
      </div>
    </div>
  )
}

type Picked = { kind: 'item'; id: string; item: RelatedItem } | { kind: 'cell'; row: number; col: number; relation: string | null }

export function MatrixRender({ view }: ViewRenderProps) {
  const { t } = useTranslation()
  const data = view.matrice as CartoMatrixData | undefined
  const [picked, setPicked] = useState<Picked | null>(null)
  const [hover, setHover] = useState<{ row: number | null; col: number | null }>({ row: null, col: null })
  if (!data || data.lignes.length === 0) return <p className="muted">{t('cartoChevronsEmpty')}</p>
  const cells = new Map(data.cases.map((c) => [`${c.ligne}:${c.colonne}`, c.relations]))
  const pickItem = (id: string, item: RelatedItem) => setPicked((p) => (p?.kind === 'item' && p.id === id ? null : { kind: 'item', id, item }))
  const pickCell = (row: number, col: number) =>
    setPicked((p) => (p?.kind === 'cell' && p.row === row && p.col === col ? null : { kind: 'cell', row, col, relation: null }))
  const cellPicked = picked?.kind === 'cell' ? picked : null
  const counted = cellPicked ? (cells.get(`${cellPicked.row}:${cellPicked.col}`) ?? []) : []
  const shownRelation = cellPicked?.relation ? counted.find((r) => r.ref === cellPicked.relation) : undefined
  const head = (id: string, o: CartoTreeTag, className: string) => (
    <button
      type="button"
      className={`carto-matrix-head ${className}${picked?.kind === 'item' && picked.id === id ? ' active' : ''}`}
      title={o.name}
      aria-pressed={picked?.kind === 'item' && picked.id === id}
      onClick={() => pickItem(id, itemOf(o))}
    >
      {o.name}
    </button>
  )
  return (
    <div className="stack carto-matrix-zone">
      <div className="carto-matrix-wrap" onMouseLeave={() => setHover({ row: null, col: null })}>
        <table className="carto-matrix" aria-label={view.titre?.trim() || t('cartoViewMatrix')}>
          <thead>
            <tr>
              <th scope="col" className="carto-matrix-corner">
                <span className="sr-only">{t('cartoMatrixCorner')}</span>
              </th>
              {data.colonnes.map((c, j) => (
                <th key={c.ref} scope="col" className={hover.col === j ? 'carto-matrix-hl' : undefined} onMouseEnter={() => setHover({ row: null, col: j })}>
                  {head(`c:${j}`, c, 'carto-matrix-colhead')}
                </th>
              ))}
            </tr>
          </thead>
          <tbody>
            {data.lignes.map((r, i) => {
              const group = r.groupe !== null && r.groupe !== undefined ? data.groupes[r.groupe] : undefined
              const startsGroup = group && (i === 0 || data.lignes[i - 1].groupe !== r.groupe)
              return (
                <Fragment key={`${i}-${r.ref}`}>
                  {startsGroup ? (
                    <tr className="carto-matrix-group">
                      <th scope="rowgroup">{head(`g:${r.groupe}`, group, 'carto-matrix-grouphead')}</th>
                      <td colSpan={data.colonnes.length} />
                    </tr>
                  ) : null}
                  <tr className={hover.row === i ? 'carto-matrix-hl' : undefined}>
                    <th scope="row" onMouseEnter={() => setHover({ row: i, col: null })}>
                      {head(`r:${i}`, r, 'carto-matrix-rowhead')}
                    </th>
                    {data.colonnes.map((c, j) => {
                      const relations = cells.get(`${i}:${j}`)
                      const hl = hover.col === j ? ' carto-matrix-hl' : ''
                      if (!relations) return <td key={c.ref} className={`carto-matrix-empty${hl}`} onMouseEnter={() => setHover({ row: i, col: j })} />
                      const active = cellPicked?.row === i && cellPicked.col === j
                      const tier = tierOf(relations.length)
                      return (
                        <td key={c.ref} className={hl.trim() || undefined} onMouseEnter={() => setHover({ row: i, col: j })}>
                          <button
                            type="button"
                            className={`carto-matrix-cell${active ? ' active' : ''}`}
                            style={{ background: tier.background, color: tier.color }}
                            aria-pressed={active}
                            aria-label={t('cartoMatrixCell', { row: r.name, column: c.name, count: relations.length })}
                            onClick={() => pickCell(i, j)}
                          >
                            {relations.length}
                          </button>
                        </td>
                      )
                    })}
                  </tr>
                </Fragment>
              )
            })}
          </tbody>
        </table>
      </div>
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
      </div>
      {data.tronque ? <p className="info-note small">{t('cartoMatrixTruncated', { max: 50 })}</p> : null}
      {cellPicked ? (
        <div className="stack carto-matrix-counted" role="region" aria-label={t('cartoMatrixCounted')}>
          <div className="carto-detail-title">{t('cartoMatrixCounted')}</div>
          <ul className="stack carto-matrix-counted-list">
            {counted.map((rel) => {
              const text = t('cartoMatrixRelation', { row: data.lignes[cellPicked.row].name, column: data.colonnes[cellPicked.col].name })
              return (
                <li key={rel.ref}>
                  <button
                    type="button"
                    className={`btn-link${cellPicked.relation === rel.ref ? ' active' : ''}`}
                    aria-pressed={cellPicked.relation === rel.ref}
                    onClick={() =>
                      setPicked({ ...cellPicked, relation: cellPicked.relation === rel.ref ? null : rel.ref })
                    }
                  >
                    {rel.label && rel.label !== rel.key ? `${text} · ${rel.label}` : text}
                  </button>
                </li>
              )
            })}
          </ul>
          {shownRelation ? <RelatedDoc item={itemOf(shownRelation)} /> : null}
        </div>
      ) : null}
      {picked?.kind === 'item' ? <RelatedDoc item={picked.item} /> : null}
    </div>
  )
}

export const MATRIX_FORMAT: ViewFormat = {
  label: 'cartoViewMatrix',
  create: () => ({
    format: 'matrice',
    mode: 'couverture',
    lignes: { relation: '', sens: 'sortantes', profondeur: 1 },
    colonnes: { relation: '', sens: 'entrantes' },
  }),
  Editor: MatrixEditor,
  Render: MatrixRender,
  incomplete: (view) => !axisOf(view, 'lignes').relation || !axisOf(view, 'colonnes').relation,
}
