import { Fragment, useState } from 'react'
import type { CSSProperties, ReactNode } from 'react'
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
//
// Mode Échanges (ticket 1581831e) : lignes et colonnes = l'objet de la fiche (en premier,
// mis en évidence) puis ses voisins par une relation ; une case compte les relations de
// la ligne (source) vers la colonne (cible) ; diagonale hachurée, non cliquable. Option
// « Objets reliés à <objet> seulement », cochée par défaut : seules la ligne et la colonne
// de l'objet sont remplies ; décochée, les relations entre voisins comptent aussi.
//
// Présence seule (ticket eebf3bda, les deux modes) : une case non vide montre une coche
// sur un fond unique, légende « ✓ relié » ; le nom accessible et le clic ne changent pas.

/** Les paliers des cases non vides (1, 2, 3 et +) : fond et texte, contraste ≥ 4,5:1. */
export const MATRIX_TIERS = [
  { background: '#d7ecea', color: '#0d1c26' },
  { background: '#8cc9c3', color: '#0d1c26' },
  { background: '#0b6e6a', color: '#ffffff' },
] as const

/** Le palier d'une case qui compte `count` relations (au moins 1). */
export const tierOf = (count: number) => MATRIX_TIERS[Math.min(count, MATRIX_TIERS.length) - 1]

/** Présence seule : le fond unique d'une case reliée (celui du palier du milieu). */
export const MATRIX_PRESENCE = MATRIX_TIERS[1]
const CHECK = '✓'

function itemOf(o: CartoTreeTag): RelatedItem {
  return { name: o.name, key: o.key, ref: o.ref, exists: true, documentation: o.documentation }
}

type Axis = { relation?: string; sens?: 'sortantes' | 'entrantes' | 'les_deux'; objets?: string[]; profondeur?: number }
type AxisKey = 'lignes' | 'colonnes' | 'voisins'

function axisOf(view: CartoView, key: AxisKey): Axis {
  const raw = view[key]
  return raw && typeof raw === 'object' ? (raw as Axis) : {}
}

export function MatrixEditor({ view, rank, relationTypes, objectTypes, disabled, onChange }: ViewEditorProps) {
  const { t } = useTranslation()
  const rows = axisOf(view, 'lignes')
  const cols = axisOf(view, 'colonnes')
  const neighbours = axisOf(view, 'voisins')
  const exchanges = view.mode === 'echanges'
  const set = (key: AxisKey, patch: Axis) => onChange({ ...view, [key]: { ...axisOf(view, key), ...patch } })
  // Changer de mode remplace les axes de l'ancien par ceux du nouveau.
  const setMode = (mode: string) => {
    const rest = Object.fromEntries(Object.entries(view).filter(([k]) => !['lignes', 'colonnes', 'voisins'].includes(k))) as CartoView
    onChange(
      mode === 'echanges'
        ? { ...rest, mode, voisins: { relation: '', sens: 'les_deux' } }
        : { ...rest, mode, lignes: { relation: '', sens: 'sortantes', profondeur: 1 }, colonnes: { relation: '', sens: 'entrantes' } },
    )
  }
  const relationSelect = (key: AxisKey, value: string | undefined, label: string) => (
    <select className="select" aria-label={label} value={value ?? ''} disabled={disabled} onChange={(e) => set(key, { relation: e.target.value })}>
      <option value="">{t('cartoPresentationChooseRelation')}</option>
      {relationTypes.map((rt) => (
        <option key={rt.slug} value={rt.slug}>
          {rt.title}
        </option>
      ))}
    </select>
  )
  const directionSelect = (key: AxisKey, value: string | undefined, label: string, both = false) => (
    <select
      className="select carto-presentation-direction"
      aria-label={label}
      value={value ?? (both ? 'les_deux' : 'sortantes')}
      disabled={disabled}
      onChange={(e) => set(key, { sens: e.target.value as Axis['sens'] })}
    >
      {both ? <option value="les_deux">{t('cartoMatrixBothDirections')}</option> : null}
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
        onChange={(e) => setMode(e.target.value)}
      >
        <option value="couverture">{t('cartoMatrixModeCoverage')}</option>
        <option value="echanges">{t('cartoMatrixModeExchanges')}</option>
      </select>
      <label className="row carto-matrix-only">
        <input
          type="checkbox"
          checked={view.presence_seule === true}
          disabled={disabled}
          onChange={(e) => {
            const next = Object.fromEntries(Object.entries(view).filter(([k]) => k !== 'presence_seule')) as CartoView
            onChange(e.target.checked ? { ...next, presence_seule: true } : next)
          }}
        />
        {t('cartoMatrixPresenceOf', { rank })}
      </label>
      {exchanges ? (
        <div className="row carto-tree-label-line" role="group" aria-label={t('cartoMatrixNeighboursOf', { rank })}>
          <span className="muted small">{t('cartoMatrixNeighbours')}</span>
          {relationSelect('voisins', neighbours.relation, t('cartoMatrixNeighboursRelationOf', { rank }))}
          {directionSelect('voisins', neighbours.sens, t('cartoMatrixNeighboursDirectionOf', { rank }), true)}
          <ObjectsFilter
            objectTypes={objectTypes}
            value={neighbours.objets ?? []}
            rank={rank}
            disabled={disabled}
            label={t('cartoMatrixNeighboursObjectsOf', { rank })}
            onChange={(objets) => set('voisins', { objets })}
          />
        </div>
      ) : (
        <>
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
        </>
      )}
    </div>
  )
}

/** Un en-tête de ligne, de colonne ou d'intertitre de la grille. */
export interface MatrixHead {
  /** Clé React, unique sur son axe. */
  key: string
  label: string
  /** Texte au survol (le libellé par défaut). */
  title?: string
  /** Cliquable : un bouton (`aria-pressed` = `active`) ; sinon un simple libellé. */
  onClick?: () => void
  active?: boolean
  /** Classe ajoutée à la cellule d'en-tête de colonne, ou à la ligne. */
  className?: string
}

/** Une ligne : son en-tête, et l'intertitre du groupe auquel elle appartient. Un intertitre
 * est montré au-dessus de la première ligne de son groupe (clé qui change). */
export interface MatrixRowHead extends MatrixHead {
  group?: MatrixHead
}

/** Une case : `null` vide, `'diag'` diagonale hachurée (non cliquable), sinon un bouton. */
export type MatrixCell =
  | null
  | 'diag'
  | {
      content: ReactNode
      ariaLabel: string
      onClick: () => void
      active?: boolean
      title?: string
      style?: CSSProperties
      className?: string
    }

/** La grille d'une matrice, commune à la vue « Matrice » des relations et à la page
 * « Liaisons » (ticket 12fd37ad) : en-têtes de lignes et de colonnes fixes, défilement
 * dans la zone dans les deux sens, survol qui met en évidence la ligne et la colonne. */
export function MatrixGrid({
  label,
  columns,
  rows,
  cell,
  wrapClassName = '',
}: {
  label: string
  columns: MatrixHead[]
  rows: MatrixRowHead[]
  cell: (row: number, column: number) => MatrixCell
  wrapClassName?: string
}) {
  const { t } = useTranslation()
  const [hover, setHover] = useState<{ row: number | null; col: number | null }>({ row: null, col: null })
  const head = (h: MatrixHead, kind: string) =>
    h.onClick ? (
      <button
        type="button"
        className={`carto-matrix-head ${kind}${h.active ? ' active' : ''}`}
        title={h.title ?? h.label}
        aria-pressed={h.active ?? false}
        onClick={h.onClick}
      >
        {h.label}
      </button>
    ) : (
      <span className={`carto-matrix-head carto-matrix-head-static ${kind}`} title={h.title ?? h.label}>
        {h.label}
      </span>
    )
  const extra = (className?: string) => (className ? ` ${className}` : '')
  return (
    <div className={`carto-matrix-wrap${extra(wrapClassName)}`} onMouseLeave={() => setHover({ row: null, col: null })}>
      <table className="carto-matrix" aria-label={label}>
        <thead>
          <tr>
            <th scope="col" className="carto-matrix-corner">
              <span className="sr-only">{t('cartoMatrixCorner')}</span>
            </th>
            {columns.map((c, j) => (
              <th
                key={c.key}
                scope="col"
                className={`${hover.col === j ? 'carto-matrix-hl' : ''}${extra(c.className)}`.trim() || undefined}
                onMouseEnter={() => setHover({ row: null, col: j })}
              >
                {head(c, 'carto-matrix-colhead')}
              </th>
            ))}
          </tr>
        </thead>
        <tbody>
          {rows.map((r, i) => {
            const startsGroup = r.group && (i === 0 || rows[i - 1].group?.key !== r.group.key)
            return (
              <Fragment key={r.key}>
                {startsGroup && r.group ? (
                  <tr className="carto-matrix-group">
                    <th scope="rowgroup">{head(r.group, 'carto-matrix-grouphead')}</th>
                    <td colSpan={columns.length} />
                  </tr>
                ) : null}
                <tr className={`${hover.row === i ? 'carto-matrix-hl' : ''}${extra(r.className)}`.trim() || undefined}>
                  <th scope="row" onMouseEnter={() => setHover({ row: i, col: null })}>
                    {head(r, 'carto-matrix-rowhead')}
                  </th>
                  {columns.map((c, j) => {
                    const spec = cell(i, j)
                    const hl = hover.col === j ? ' carto-matrix-hl' : ''
                    if (spec === 'diag') return <td key={c.key} className={`carto-matrix-diag${hl}`} aria-hidden="true" />
                    if (spec === null) return <td key={c.key} className={`carto-matrix-empty${hl}`} onMouseEnter={() => setHover({ row: i, col: j })} />
                    return (
                      <td key={c.key} className={hl.trim() || undefined} onMouseEnter={() => setHover({ row: i, col: j })}>
                        <button
                          type="button"
                          className={`carto-matrix-cell${spec.active ? ' active' : ''}${extra(spec.className)}`}
                          style={spec.style}
                          title={spec.title}
                          aria-pressed={spec.active ?? false}
                          aria-label={spec.ariaLabel}
                          onClick={spec.onClick}
                        >
                          {spec.content}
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
  )
}

type Picked = { kind: 'item'; id: string; item: RelatedItem } | { kind: 'cell'; row: number; col: number; relation: string | null }

export function MatrixRender({ detail, view }: ViewRenderProps) {
  const { t } = useTranslation()
  const data = view.matrice as CartoMatrixData | undefined
  const exchanges = view.mode === 'echanges'
  const presence = view.presence_seule === true
  const [picked, setPicked] = useState<Picked | null>(null)
  // Mode Échanges : seules la ligne et la colonne de l'objet de la fiche (index 0).
  const [onlyObject, setOnlyObject] = useState(true)
  if (!data || data.lignes.length === 0 || (exchanges && data.lignes.length < 2)) return <p className="muted">{t('cartoChevronsEmpty')}</p>
  const kept = exchanges && onlyObject ? data.cases.filter((c) => c.ligne === 0 || c.colonne === 0) : data.cases
  const cells = new Map(kept.map((c) => [`${c.ligne}:${c.colonne}`, c.relations]))
  const pickItem = (id: string, item: RelatedItem) => setPicked((p) => (p?.kind === 'item' && p.id === id ? null : { kind: 'item', id, item }))
  const pickCell = (row: number, col: number) =>
    setPicked((p) => (p?.kind === 'cell' && p.row === row && p.col === col ? null : { kind: 'cell', row, col, relation: null }))
  const cellPicked = picked?.kind === 'cell' ? picked : null
  const counted = cellPicked ? (cells.get(`${cellPicked.row}:${cellPicked.col}`) ?? []) : []
  const shownRelation = cellPicked?.relation ? counted.find((r) => r.ref === cellPicked.relation) : undefined
  const head = (id: string, o: CartoTreeTag): MatrixHead => ({
    key: id,
    label: o.name,
    active: picked?.kind === 'item' && picked.id === id,
    onClick: () => pickItem(id, itemOf(o)),
  })
  const self = (index: number) => (exchanges && index === 0 ? 'carto-matrix-self' : undefined)
  const columns = data.colonnes.map((c, j): MatrixHead => ({ ...head(`c:${j}`, c), key: c.ref, className: self(j) }))
  const rows = data.lignes.map((r, i): MatrixRowHead => {
    const group = r.groupe !== null && r.groupe !== undefined ? data.groupes[r.groupe] : undefined
    return {
      ...head(`r:${i}`, r),
      key: `${i}-${r.ref}`,
      className: self(i),
      group: group ? head(`g:${r.groupe}`, group) : undefined,
    }
  })
  const cell = (i: number, j: number): MatrixCell => {
    if (exchanges && i === j) return 'diag'
    const relations = cells.get(`${i}:${j}`)
    if (!relations) return null
    const tier = presence ? MATRIX_PRESENCE : tierOf(relations.length)
    return {
      content: presence ? CHECK : relations.length,
      ariaLabel: t('cartoMatrixCell', { row: data.lignes[i].name, column: data.colonnes[j].name, count: relations.length }),
      active: cellPicked?.row === i && cellPicked.col === j,
      style: { background: tier.background, color: tier.color },
      onClick: () => pickCell(i, j),
    }
  }
  return (
    <div className="stack carto-matrix-zone">
      {exchanges ? (
        <label className="row carto-matrix-only">
          <input
            type="checkbox"
            checked={onlyObject}
            onChange={(e) => {
              setOnlyObject(e.target.checked)
              setPicked(null)
            }}
          />
          {t('cartoMatrixOnlyObject', { name: detail.name || detail.key })}
        </label>
      ) : null}
      <MatrixGrid label={view.titre?.trim() || t('cartoViewMatrix')} columns={columns} rows={rows} cell={cell} />
      <div className="row carto-cap-legend-values carto-matrix-legend" role="group" aria-label={t('cartoCapLegend')}>
        {presence ? (
          <span className="row">
            <span className="carto-cap-swatch" style={{ background: MATRIX_PRESENCE.background }} aria-hidden="true" />
            {t('cartoMatrixLinked', { check: CHECK })}
          </span>
        ) : (
          MATRIX_TIERS.map((tier, k) => (
            <span key={k} className="row">
              <span className="carto-cap-swatch" style={{ background: tier.background }} aria-hidden="true" />
              {k === MATRIX_TIERS.length - 1 ? t('cartoMatrixTierMore', { count: k + 1 }) : String(k + 1)}
            </span>
          ))
        )}
        <span className="row">
          <span className="carto-cap-swatch carto-matrix-empty" aria-hidden="true" />
          {t('cartoMatrixTierEmpty')}
        </span>
        {exchanges ? <span className="muted small">{t('cartoMatrixSourceTarget')}</span> : null}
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
  incomplete: (view) =>
    view.mode === 'echanges' ? !axisOf(view, 'voisins').relation : !axisOf(view, 'lignes').relation || !axisOf(view, 'colonnes').relation,
}
