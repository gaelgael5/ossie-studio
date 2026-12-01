import { useRef, useState } from 'react'
import type { KeyboardEvent } from 'react'
import { useTranslation } from 'react-i18next'
import type { CartoSankeyData, CartoSankeyNode, CartoTreeTag, CartoView } from '../apiClient'
import { RelatedDoc } from './RelationChevrons'
import type { RelatedItem } from './RelationChevrons'
import { ObjectsFilter, isNumeric, usePropertyChoices } from './TypePresentations'
import { useElementWidth } from './useElementWidth'
import type { ViewEditorProps, ViewFormat, ViewRenderProps } from './viewFormats'

// La vue « Sankey » des relations (ticket f92a7f94, epic « Mise en forme des relations -
// Sankey »), format du bloc « Vues des relations » (9dcdab3d).
//
// Trois colonnes : à gauche les voisins dont une relation réglée arrive sur l'objet de la
// fiche, au centre l'objet, à droite ceux vers qui elle part ; rubans courbes d'épaisseur
// proportionnelle à la valeur (nombre de relations, ou somme d'une propriété du type de
// relation), voisins par valeur décroissante. Le serveur calcule les valeurs et donne,
// pour chaque ruban, ses relations. Ruban de valeur 0 : trait fin en pointillé. Survol
// d'un nœud : ses rubans en évidence, les autres atténués. Nœuds et rubans sont des
// boutons (clavier, nom accessible « source → cible : valeur ») ; un nœud montre sa
// documentation, un ruban la liste de ses relations, chacune recliquable.
//
// Regroupement (ticket 9e530c39) : de chaque côté, au-delà de 12 voisins, les 11 plus
// grands restent et les autres forment un nœud « Autres (n) », en bas, en pointillé, dont
// le ruban porte la somme ; un clic sur lui liste les objets regroupés (chacun
// recliquable), un clic sur son ruban liste toutes leurs relations.

/** Largeur supposée avant la première mesure (et dans les tests). */
const DEFAULT_WIDTH = 900
const NODE_W = 10
const GAP = 8
/** Hauteur d'une place de voisin, et hauteur minimale de la vue. */
const SLOT = 30
const MIN_HEIGHT = 200
/** Hauteur d'un nœud de valeur nulle (il reste visible). */
const MIN_NODE = 3
/** Place minimale d'un voisin : son libellé reste lisible même si sa barre est fine. */
const LABEL_SLOT = 18
/** Marges du haut (nom de l'objet au-dessus du centre) et du bas. */
const TOP = 26
const BOTTOM = 10
const MAX_LABEL = 28
/** Voisins montrés d'un côté avant le regroupement en « Autres (n) ». */
const MAX_SIDE = 12
const OTHERS_REF = 'autres'

/** Un voisin montré : un voisin, ou le regroupement « Autres » (ses voisins, et chacune
 * de ses relations avec le nom de son voisin). */
type ShownNode = Omit<CartoSankeyNode, 'relations'> & {
  relations: (CartoSankeyNode['relations'][number] & { voisin?: string })[]
  autres?: CartoSankeyNode[]
}

/** Au-delà de `MAX_SIDE` voisins : les plus grands, puis « Autres (n) » (somme). */
function grouped(nodes: CartoSankeyNode[], othersName: (count: number) => string): ShownNode[] {
  if (nodes.length <= MAX_SIDE) return nodes
  const kept = nodes.slice(0, MAX_SIDE - 1)
  const rest = nodes.slice(MAX_SIDE - 1)
  return [
    ...kept,
    {
      ref: OTHERS_REF,
      key: '',
      name: othersName(rest.length),
      type: '',
      type_title: '',
      documentation: '',
      valeur: rest.reduce((a, n) => a + n.valeur, 0),
      relations: rest.flatMap((n) => n.relations.map((r) => ({ ...r, voisin: n.name }))),
      autres: rest,
    },
  ]
}

function itemOf(o: Omit<CartoTreeTag, 'valeur'>): RelatedItem {
  return { name: o.name, key: o.key, ref: o.ref, exists: true, documentation: o.documentation }
}

/** Un nombre lisible : entier tel quel, sinon deux décimales au plus. */
export function formatValue(value: number): string {
  return Number.isInteger(value) ? String(value) : String(Math.round(value * 100) / 100)
}

const short = (name: string) => (name.length > MAX_LABEL ? `${name.slice(0, MAX_LABEL - 1)}…` : name)

type Placed = { node: ShownNode; side: 'l' | 'r'; index: number; y: number; h: number; band: number }

/** La hauteur occupée par un côté à une échelle donnée (place minimale par voisin). */
function sideHeight(nodes: ShownNode[], scale: number): number {
  return nodes.reduce((a, n) => a + Math.max(n.valeur * scale, LABEL_SLOT), 0) + GAP * Math.max(nodes.length - 1, 0)
}

/** L'échelle la plus grande pour qu'un côté tienne dans `room` : les petits voisins
 * prennent leur place minimale, les autres se partagent le reste. */
function fitScale(nodes: ShownNode[], room: number): number {
  const total = nodes.reduce((a, n) => a + n.valeur, 0)
  if (total <= 0) return Infinity
  let scale = (room - GAP * Math.max(nodes.length - 1, 0)) / total
  for (let i = 0; i < 4 && sideHeight(nodes, scale) > room; i++) {
    const small = nodes.filter((n) => n.valeur * scale < LABEL_SLOT)
    const big = total - small.reduce((a, n) => a + n.valeur, 0)
    const free = room - GAP * Math.max(nodes.length - 1, 0) - LABEL_SLOT * small.length
    scale = big > 0 && free > 0 ? free / big : scale / 2
  }
  return Math.max(scale, 0)
}

/** Les nœuds d'un côté, empilés et centrés verticalement ; une barre plus fine que sa
 * place y est centrée. */
function stack(nodes: ShownNode[], side: 'l' | 'r', scale: number, height: number): Placed[] {
  let y = TOP + Math.max((height - TOP - BOTTOM - sideHeight(nodes, scale)) / 2, 0)
  return nodes.map((node, index) => {
    const band = node.valeur * scale
    const h = Math.max(band, MIN_NODE)
    const slot = Math.max(band, LABEL_SLOT)
    const placed = { node, side, index, y: y + (slot - h) / 2, h, band }
    y += slot + GAP
    return placed
  })
}

/** Un ruban plein entre deux segments verticaux. */
function ribbon(x0: number, y0: number, x1: number, y1: number, thickness: number): string {
  const xm = (x0 + x1) / 2
  return `M${x0},${y0} C${xm},${y0} ${xm},${y1} ${x1},${y1} L${x1},${y1 + thickness} C${xm},${y1 + thickness} ${xm},${y0 + thickness} ${x0},${y0 + thickness} Z`
}

/** Un trait (ruban de valeur nulle). */
function line(x0: number, y0: number, x1: number, y1: number): string {
  const xm = (x0 + x1) / 2
  return `M${x0},${y0} C${xm},${y0} ${xm},${y1} ${x1},${y1}`
}

const activate = (event: KeyboardEvent, action: () => void) => {
  if (event.key === 'Enter' || event.key === ' ') {
    event.preventDefault()
    action()
  }
}

type Picked =
  | { kind: 'node'; id: string; item: RelatedItem }
  | { kind: 'others'; id: string; node: ShownNode; item: RelatedItem | null }
  | { kind: 'ribbon'; id: string; node: ShownNode; side: 'l' | 'r'; relation: string | null }

export function SankeyRender({ view }: ViewRenderProps) {
  const { t } = useTranslation()
  const data = view.sankey as CartoSankeyData | undefined
  const box = useRef<HTMLDivElement>(null)
  const width = useElementWidth(box, DEFAULT_WIDTH)
  const [hover, setHover] = useState<string | null>(null)
  const [picked, setPicked] = useState<Picked | null>(null)
  if (!data) return null
  if (data.entrants.length === 0 && data.sortants.length === 0) {
    return <p className="muted">{t('cartoSankeyEmpty', { relation: data.relation_title })}</p>
  }
  const othersName = (count: number) => t('cartoSankeyOthers', { count })
  const left = grouped(data.entrants, othersName)
  const right = grouped(data.sortants, othersName)
  const label = Math.min(Math.max(width * 0.26, 120), 260)
  const leftX = label
  const rightX = width - label - NODE_W
  const centerX = (width - NODE_W) / 2
  const count = Math.max(left.length, right.length, 1)
  const height = Math.max(MIN_HEIGHT, TOP + BOTTOM + count * (SLOT + GAP))
  const totalIn = left.reduce((a, n) => a + n.valeur, 0)
  const totalOut = right.reduce((a, n) => a + n.valeur, 0)
  // Une seule échelle pour les deux côtés : les épaisseurs se comparent.
  const room = height - TOP - BOTTOM
  const fitted = Math.min(fitScale(left, room), fitScale(right, room))
  const scale = Number.isFinite(fitted) ? fitted : 0
  const placedLeft = stack(left, 'l', scale, height)
  const placedRight = stack(right, 'r', scale, height)
  const centerH = Math.max(Math.max(totalIn, totalOut) * scale, 20)
  const centerY = TOP + (height - TOP - BOTTOM - centerH) / 2
  const centerName = data.centre.name
  const pickNode = (id: string, item: RelatedItem) => setPicked((p) => (p?.kind === 'node' && p.id === id ? null : { kind: 'node', id, item }))
  const pickOthers = (id: string, node: ShownNode) =>
    setPicked((p) => (p?.kind === 'others' && p.id === id ? null : { kind: 'others', id, node, item: null }))
  const pickRibbon = (id: string, node: ShownNode, side: 'l' | 'r') =>
    setPicked((p) => (p?.kind === 'ribbon' && p.id === id ? null : { kind: 'ribbon', id, node, side, relation: null }))
  const lit = (id: string) => hover === null || hover === 'c' || hover === id
  // Les rubans, avec leur point d'arrivée sur le centre (empilés dans l'ordre).
  let accIn = centerY + (centerH - totalIn * scale) / 2
  let accOut = centerY + (centerH - totalOut * scale) / 2
  const ribbons = [
    ...placedLeft.map((p) => {
      const y1 = accIn
      accIn += p.band
      return { p, x0: leftX + NODE_W, y0: p.y, x1: centerX, y1, source: p.node.name, target: centerName }
    }),
    ...placedRight.map((p) => {
      const y0 = accOut
      accOut += p.band
      return { p, x0: centerX + NODE_W, y0, x1: rightX, y1: p.y, source: centerName, target: p.node.name }
    }),
  ]
  const ribbonPicked = picked?.kind === 'ribbon' ? picked : null
  const shownRelation = ribbonPicked?.relation ? ribbonPicked.node.relations.find((r) => r.ref === ribbonPicked.relation) : undefined
  return (
    <div className="stack carto-sankey-zone">
      <div ref={box} className="carto-sankey">
        <svg width={width} height={height} role="group" aria-label={view.titre?.trim() || t('cartoViewSankey')} onMouseLeave={() => setHover(null)}>
          {ribbons.map(({ p, x0, y0, x1, y1, source, target }) => {
            const id = `${p.side}:${p.index}`
            const name = t('cartoSankeyRibbon', { source, target, value: formatValue(p.node.valeur) })
            const zero = p.band <= 0
            const active = ribbonPicked?.id === id
            return (
              <path
                key={`ribbon-${id}`}
                d={zero ? line(x0, y0 + p.h / 2, x1, y1) : ribbon(x0, y0, x1, y1, p.band)}
                className={`carto-sankey-ribbon${zero ? ' carto-sankey-zero' : ''}${lit(id) ? '' : ' dim'}${hover === id || active ? ' lit' : ''}`}
                data-band={formatValue(p.band)}
                role="button"
                tabIndex={0}
                aria-label={name}
                aria-pressed={active}
                onClick={() => pickRibbon(id, p.node, p.side)}
                onKeyDown={(e) => activate(e, () => pickRibbon(id, p.node, p.side))}
                onMouseEnter={() => setHover(id)}
              >
                <title>{name}</title>
              </path>
            )
          })}
          {[...placedLeft, ...placedRight].map((p) => {
            const id = `${p.side}:${p.index}`
            const x = p.side === 'l' ? leftX : rightX
            const others = p.node.autres
            const name = others
              ? t('cartoSankeyOthersNode', { count: others.length, value: formatValue(p.node.valeur) })
              : t('cartoSankeyNode', { name: p.node.name, value: formatValue(p.node.valeur) })
            const active = (picked?.kind === 'node' || picked?.kind === 'others') && picked.id === id
            const open = () => (others ? pickOthers(id, p.node) : pickNode(id, itemOf(p.node)))
            return (
              <g
                key={`node-${id}`}
                className={`carto-sankey-node${others ? ' carto-sankey-others' : ''}${lit(id) ? '' : ' dim'}${active ? ' active' : ''}`}
                role="button"
                tabIndex={0}
                aria-label={name}
                aria-pressed={active}
                onClick={open}
                onKeyDown={(e) => activate(e, open)}
                onMouseEnter={() => setHover(id)}
              >
                <title>{name}</title>
                <rect x={x} y={p.y} width={NODE_W} height={p.h} rx={2} />
                <text
                  x={p.side === 'l' ? x - 6 : x + NODE_W + 6}
                  y={p.y + p.h / 2}
                  dominantBaseline="middle"
                  textAnchor={p.side === 'l' ? 'end' : 'start'}
                >
                  {p.side === 'l' ? (
                    <>
                      <tspan className="carto-sankey-label">{short(p.node.name)}</tspan>
                      <tspan className="carto-sankey-value" dx={6}>
                        {formatValue(p.node.valeur)}
                      </tspan>
                    </>
                  ) : (
                    <>
                      <tspan className="carto-sankey-value">{formatValue(p.node.valeur)}</tspan>
                      <tspan className="carto-sankey-label" dx={6}>
                        {short(p.node.name)}
                      </tspan>
                    </>
                  )}
                </text>
              </g>
            )
          })}
          <g
            className={`carto-sankey-node carto-sankey-center${picked?.kind === 'node' && picked.id === 'c' ? ' active' : ''}`}
            role="button"
            tabIndex={0}
            aria-label={t('cartoSankeyNode', { name: centerName, value: formatValue(Math.max(totalIn, totalOut)) })}
            aria-pressed={picked?.kind === 'node' && picked.id === 'c'}
            onClick={() => pickNode('c', itemOf(data.centre))}
            onKeyDown={(e) => activate(e, () => pickNode('c', itemOf(data.centre)))}
            onMouseEnter={() => setHover('c')}
          >
            <title>{centerName}</title>
            <rect x={centerX} y={centerY} width={NODE_W} height={centerH} rx={2} />
            <text x={centerX + NODE_W / 2} y={centerY - 8} textAnchor="middle" className="carto-sankey-label">
              {short(centerName)}
            </text>
          </g>
        </svg>
      </div>
      <p className="muted small carto-sankey-criterion">
        {data.critere ? t('cartoSankeyThicknessProperty', { property: data.critere }) : t('cartoSankeyThicknessCount')}
        {data.sans_valeur > 0 ? ` · ${t('cartoSankeyMissing', { count: data.sans_valeur })}` : ''}
      </p>
      {ribbonPicked ? (
        <div className="stack carto-matrix-counted" role="region" aria-label={t('cartoSankeyRibbonRelations')}>
          <div className="carto-detail-title">{t('cartoSankeyRibbonRelations')}</div>
          <ul className="stack carto-matrix-counted-list">
            {ribbonPicked.node.relations.map((rel) => {
              const neighbour = rel.voisin ?? ribbonPicked.node.name
              const [source, target] = ribbonPicked.side === 'l' ? [neighbour, centerName] : [centerName, neighbour]
              const base = t('cartoMatrixRelation', { row: source, column: target })
              const labelled = rel.label && rel.label !== rel.key ? `${base} · ${rel.label}` : base
              const text = data.critere ? `${labelled} : ${rel.valeur === null ? t('cartoCapNoValue') : formatValue(rel.valeur)}` : labelled
              return (
                <li key={rel.ref}>
                  <button
                    type="button"
                    className={`btn-link${ribbonPicked.relation === rel.ref ? ' active' : ''}`}
                    aria-pressed={ribbonPicked.relation === rel.ref}
                    onClick={() => setPicked({ ...ribbonPicked, relation: ribbonPicked.relation === rel.ref ? null : rel.ref })}
                  >
                    {text}
                  </button>
                </li>
              )
            })}
          </ul>
          {shownRelation ? <RelatedDoc item={itemOf(shownRelation)} /> : null}
        </div>
      ) : null}
      {picked?.kind === 'others' ? (
        <div className="stack carto-matrix-counted" role="region" aria-label={t('cartoSankeyGrouped')}>
          <div className="carto-detail-title">{t('cartoSankeyGrouped')}</div>
          <ul className="stack carto-matrix-counted-list">
            {(picked.node.autres ?? []).map((n) => (
              <li key={n.ref}>
                <button
                  type="button"
                  className={`btn-link${picked.item?.ref === n.ref ? ' active' : ''}`}
                  aria-pressed={picked.item?.ref === n.ref}
                  onClick={() => setPicked({ ...picked, item: picked.item?.ref === n.ref ? null : itemOf(n) })}
                >
                  {t('cartoSankeyNode', { name: n.name, value: formatValue(n.valeur) })}
                </button>
              </li>
            ))}
          </ul>
          {picked.item ? <RelatedDoc item={picked.item} /> : null}
        </div>
      ) : null}
      {picked?.kind === 'node' ? <RelatedDoc item={picked.item} /> : null}
    </div>
  )
}

type Thickness = { selon?: 'nombre' | 'propriete'; propriete?: string }

function thicknessOf(view: CartoView): Thickness {
  const raw = view.epaisseur
  return raw && typeof raw === 'object' ? (raw as Thickness) : {}
}

export function SankeyEditor({ spaceId, branchId, view, rank, relationTypes, objectTypes, disabled, onChange }: ViewEditorProps) {
  const { t } = useTranslation()
  const relation = typeof view.relation === 'string' ? view.relation : ''
  const thickness = thicknessOf(view)
  const { relationProps } = usePropertyChoices(spaceId, branchId, relation, [])
  const numeric = relationProps.filter(([, schema]) => isNumeric(schema))
  const objets = Array.isArray(view.objets) ? (view.objets as string[]) : []
  const setThickness = (next: Thickness | null) => {
    const rest = Object.fromEntries(Object.entries(view).filter(([k]) => k !== 'epaisseur')) as CartoView
    onChange(next ? { ...rest, epaisseur: next } : rest)
  }
  return (
    <div className="row carto-tree-label-line carto-sankey-editor">
      <select
        className="select"
        aria-label={t('cartoSankeyRelationOf', { rank })}
        value={relation}
        disabled={disabled}
        onChange={(e) => onChange({ ...view, relation: e.target.value })}
      >
        <option value="">{t('cartoPresentationChooseRelation')}</option>
        {relationTypes.map((rt) => (
          <option key={rt.slug} value={rt.slug}>
            {rt.title}
          </option>
        ))}
      </select>
      <ObjectsFilter
        objectTypes={objectTypes}
        value={objets}
        rank={rank}
        disabled={disabled}
        label={t('cartoSankeyObjectsOf', { rank })}
        onChange={(next) => {
          const rest = Object.fromEntries(Object.entries(view).filter(([k]) => k !== 'objets')) as CartoView
          onChange(next.length ? { ...rest, objets: next } : rest)
        }}
      />
      <select
        className="select"
        aria-label={t('cartoSankeyThicknessOf', { rank })}
        value={thickness.selon ?? 'nombre'}
        disabled={disabled}
        onChange={(e) => setThickness(e.target.value === 'propriete' ? { selon: 'propriete', propriete: '' } : null)}
      >
        <option value="nombre">{t('cartoSankeyThicknessByCount')}</option>
        <option value="propriete">{t('cartoSankeyThicknessByProperty')}</option>
      </select>
      {thickness.selon === 'propriete' ? (
        <select
          className="select"
          aria-label={t('cartoSankeyPropertyOf', { rank })}
          value={thickness.propriete ?? ''}
          disabled={disabled}
          onChange={(e) => setThickness({ selon: 'propriete', propriete: e.target.value })}
        >
          <option value="">{t('cartoTreemapSizeChooseProperty')}</option>
          {numeric.map(([name, schema]) => (
            <option key={name} value={name}>
              {schema?.title ?? name}
            </option>
          ))}
          {thickness.propriete && !numeric.some(([name]) => name === thickness.propriete) ? (
            <option value={thickness.propriete}>{thickness.propriete}</option>
          ) : null}
        </select>
      ) : null}
    </div>
  )
}

export const SANKEY_FORMAT: ViewFormat = {
  label: 'cartoViewSankey',
  create: () => ({ format: 'sankey', relation: '' }),
  Editor: SankeyEditor,
  Render: SankeyRender,
  incomplete: (view) => !view.relation || (thicknessOf(view).selon === 'propriete' && !thicknessOf(view).propriete),
}
