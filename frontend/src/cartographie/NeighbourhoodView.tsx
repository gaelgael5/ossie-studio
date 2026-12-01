import { useRef, useState } from 'react'
import type { KeyboardEvent } from 'react'
import { useTranslation } from 'react-i18next'
import type { CartoNeighbourEdge, CartoNeighbourNode, CartoNeighbourhoodData, CartoTreeTag, CartoView } from '../apiClient'
import { RelatedDoc } from './RelationChevrons'
import type { RelatedItem } from './RelationChevrons'
import { ObjectsFilter } from './TypePresentations'
import { useElementWidth } from './useElementWidth'
import type { ViewEditorProps, ViewFormat, ViewRenderProps } from './viewFormats'

// La vue « Voisinage » des relations (ticket f0ac44f6, epic « Mise en forme des relations -
// Voisinage »), format du bloc « Vues des relations » (9dcdab3d).
//
// L'objet de la fiche au centre, ses voisins par les relations réglées (dans les deux
// sens) en cercles concentriques, un cercle par niveau ; les plus lointains plus petits et
// plus pâles. Placement radial calculé, donc stable pour les mêmes données : le premier
// cercle dans l'ordre des noms, les suivants rangés près de leur parent. Un style de trait
// par type de relation, légende sous le graphe. Le serveur donne toujours 3 niveaux : le
// sélecteur « Profondeur 1 / 2 / 3 » redessine sans recharger (non mémorisé). Survol d'un
// objet : ses arêtes et ses voisins directs en évidence. Clic sur un objet : sa
// documentation ; sur une arête : la relation et son détail. Objets au clavier, du centre
// vers l'extérieur.
//
// Simulation d'indisponibilité (ticket 6ed7b6f2) : une case « Simuler l'indisponibilité
// de <objet> », décochée à l'ouverture. Cochée, l'impact se propage depuis l'objet par les
// arêtes affichées : à distance 1, « impact direct » (bordure pleine épaisse), au-delà,
// « impact indirect » (bordure en pointillé) — pas seulement une couleur ; un panneau
// compte les impacts et les liste par distance, chaque objet cliquable. Changer la
// profondeur met la simulation à jour.
//
// Propagation orientée (ticket 3c8cc298) : le réglage `propagation` donne, par relation,
// le sens dans lequel l'impact traverse une arête (vers les cibles, vers les sources, les
// deux par défaut). La distance d'impact peut alors différer du niveau d'affichage ; un
// objet affiché mais non atteint reste non marqué.

const DEFAULT_WIDTH = 900
const HEIGHT = 460
/** Rayon et opacité d'un objet selon son niveau (centre, 1, 2, 3). */
const RADIUS = [17, 11, 8, 6]
const OPACITY = [1, 1, 0.8, 0.62]
/** Un style de trait par type de relation (pas seulement une couleur). */
export const DASHES = ['', '7 4', '2 3', '10 4 2 4', '1 4']
const MAX_LABEL = 18

function itemOf(o: CartoTreeTag | CartoNeighbourNode | CartoNeighbourEdge): RelatedItem {
  return { name: o.name, key: o.key, ref: o.ref, exists: true, documentation: o.documentation }
}

const short = (name: string) => (name.length > MAX_LABEL ? `${name.slice(0, MAX_LABEL - 1)}…` : name)

/** Les positions des objets montrés : centre, puis un cercle (ellipse) par niveau. Le
 * premier cercle suit l'ordre des noms (celui du serveur) ; chaque cercle suivant est
 * rangé selon l'angle du parent le plus proche, pour garder les enfants près de lui. */
export function radialLayout(nodes: CartoNeighbourNode[], edges: CartoNeighbourEdge[], width: number, height: number) {
  const pos = new Map<string, { x: number; y: number; angle: number }>()
  const cx = width / 2
  const cy = height / 2
  const levels = Math.max(1, ...nodes.map((n) => n.niveau))
  const rx = (width / 2 - 90) / levels
  const ry = (height / 2 - 34) / levels
  const neighbours = new Map<string, string[]>()
  for (const e of edges) {
    neighbours.set(e.source, [...(neighbours.get(e.source) ?? []), e.cible])
    neighbours.set(e.cible, [...(neighbours.get(e.cible) ?? []), e.source])
  }
  for (let level = 0; level <= levels; level++) {
    const ring = nodes.filter((n) => n.niveau === level)
    if (level === 0) {
      for (const n of ring) pos.set(n.ref, { x: cx, y: cy, angle: -Math.PI / 2 })
      continue
    }
    const parentAngle = (n: CartoNeighbourNode) => {
      const angles = (neighbours.get(n.ref) ?? [])
        .map((r) => pos.get(r))
        .filter((p): p is { x: number; y: number; angle: number } => Boolean(p))
        .map((p) => p.angle)
      return angles.length ? Math.min(...angles) : 0
    }
    const ordered = level === 1 ? ring : [...ring].sort((a, b) => parentAngle(a) - parentAngle(b))
    ordered.forEach((n, i) => {
      const angle = -Math.PI / 2 + (2 * Math.PI * (i + (level === 1 ? 0 : 0.5))) / ordered.length
      pos.set(n.ref, { x: cx + Math.cos(angle) * rx * level, y: cy + Math.sin(angle) * ry * level, angle })
    })
  }
  return pos
}

export type Propagation = 'vers_cibles' | 'vers_sources' | 'les_deux'

/** La distance d'impact de chaque objet atteint depuis `center` en suivant les arêtes de
 * proche en proche, chacune dans le sens réglé pour sa relation (les deux par défaut) ;
 * l'objet lui-même à 0. */
export function impactLevels(center: string, edges: CartoNeighbourEdge[], propagation: Record<string, Propagation> = {}): Map<string, number> {
  const next = new Map<string, string[]>()
  const link = (from: string, to: string) => next.set(from, [...(next.get(from) ?? []), to])
  for (const e of edges) {
    const way = propagation[e.relation] ?? 'les_deux'
    if (way !== 'vers_sources') link(e.source, e.cible)
    if (way !== 'vers_cibles') link(e.cible, e.source)
  }
  const level = new Map<string, number>([[center, 0]])
  let frontier = [center]
  while (frontier.length > 0) {
    const reached: string[] = []
    for (const node of frontier) {
      for (const other of next.get(node) ?? []) {
        if (!level.has(other)) {
          level.set(other, (level.get(node) ?? 0) + 1)
          reached.push(other)
        }
      }
    }
    frontier = reached
  }
  return level
}

const activate = (event: KeyboardEvent, action: () => void) => {
  if (event.key === 'Enter' || event.key === ' ') {
    event.preventDefault()
    action()
  }
}

type Picked = { kind: 'node'; ref: string; item: RelatedItem } | { kind: 'edge'; ref: string; edge: CartoNeighbourEdge }

export function NeighbourhoodRender({ view }: ViewRenderProps) {
  const { t } = useTranslation()
  const data = view.voisinage as CartoNeighbourhoodData | undefined
  const configured = typeof view.profondeur === 'number' ? view.profondeur : 2
  const [depth, setDepth] = useState(configured)
  const [hover, setHover] = useState<string | null>(null)
  const [picked, setPicked] = useState<Picked | null>(null)
  const [simulate, setSimulate] = useState(false)
  const box = useRef<HTMLDivElement>(null)
  const width = useElementWidth(box, DEFAULT_WIDTH)
  if (!data) return null
  const nodes = data.noeuds.filter((n) => n.niveau <= depth)
  const shown = new Set(nodes.map((n) => n.ref))
  const edges = data.aretes.filter((e) => shown.has(e.source) && shown.has(e.cible))
  const byRef = new Map(nodes.map((n) => [n.ref, n]))
  const pos = radialLayout(nodes, edges, width, HEIGHT)
  const dash = (relation: string) => DASHES[Math.max(data.relations.findIndex((r) => r.slug === relation), 0) % DASHES.length]
  const relationTitle = (slug: string) => data.relations.find((r) => r.slug === slug)?.title ?? slug
  // Survol : l'objet, ses arêtes et ses voisins directs.
  const near = new Set<string>()
  if (hover) {
    near.add(hover)
    for (const e of edges) if (e.source === hover || e.cible === hover) near.add(e.source).add(e.cible)
  }
  const nodeLit = (ref: string) => !hover || near.has(ref)
  const edgeLit = (e: CartoNeighbourEdge) => !hover || e.source === hover || e.cible === hover
  const pickNode = (n: CartoNeighbourNode) => setPicked((p) => (p?.kind === 'node' && p.ref === n.ref ? null : { kind: 'node', ref: n.ref, item: itemOf(n) }))
  const pickEdge = (e: CartoNeighbourEdge) => setPicked((p) => (p?.kind === 'edge' && p.ref === e.ref ? null : { kind: 'edge', ref: e.ref, edge: e }))
  const truncated = data.tronque_niveau !== null && depth >= data.tronque_niveau
  // Simulation : la distance d'impact de chaque objet affiché (0 : l'objet de la fiche).
  const center = nodes.find((x) => x.niveau === 0)
  const propagation = view.propagation && typeof view.propagation === 'object' ? (view.propagation as Record<string, Propagation>) : {}
  const impact = simulate && center ? impactLevels(center.ref, edges, propagation) : new Map<string, number>()
  const impactOf = (ref: string) => {
    const d = impact.get(ref)
    return d === undefined || d === 0 ? null : d === 1 ? 'direct' : 'indirect'
  }
  const impacted = nodes.filter((x) => impactOf(x.ref) !== null)
  const byDistance = [...new Set(impacted.map((x) => impact.get(x.ref) ?? 0))].sort((a, b) => a - b)
  return (
    <div className="stack carto-neighbour-zone">
      {center ? (
        <label className="row carto-matrix-only">
          <input
            type="checkbox"
            checked={simulate}
            onChange={(ev) => {
              setSimulate(ev.target.checked)
              setPicked(null)
            }}
          />
          {t('cartoNeighbourSimulate', { name: center.name })}
        </label>
      ) : null}
      <div className="row carto-neighbour-depth" role="group" aria-label={t('cartoNeighbourDepth')}>
        <span className="muted small">{t('cartoNeighbourDepth')}</span>
        {[1, 2, 3].map((d) => (
          <button
            key={d}
            type="button"
            className={`btn btn-sm${d === depth ? ' btn-primary' : ''}`}
            aria-pressed={d === depth}
            aria-label={t('cartoNeighbourDepthOf', { depth: d })}
            onClick={() => {
              setDepth(d)
              setPicked(null)
            }}
          >
            {d}
          </button>
        ))}
      </div>
      {nodes.length <= 1 ? (
        <p className="muted">{t('cartoNeighbourEmpty')}</p>
      ) : (
        <div ref={box} className="carto-neighbour">
          <svg width={width} height={HEIGHT} role="group" aria-label={view.titre?.trim() || t('cartoViewNeighbourhood')} onMouseLeave={() => setHover(null)}>
            {edges.map((e) => {
              const a = pos.get(e.source)
              const b = pos.get(e.cible)
              if (!a || !b) return null
              const active = picked?.kind === 'edge' && picked.ref === e.ref
              const name = t('cartoNeighbourEdge', { source: byRef.get(e.source)?.name ?? '', target: byRef.get(e.cible)?.name ?? '', relation: relationTitle(e.relation) })
              return (
                <g key={e.ref} className={`carto-neighbour-edge${edgeLit(e) ? '' : ' dim'}${active || (hover && edgeLit(e)) ? ' lit' : ''}`} onClick={() => pickEdge(e)} data-relation={e.relation}>
                  <title>{name}</title>
                  <line x1={a.x} y1={a.y} x2={b.x} y2={b.y} strokeDasharray={dash(e.relation) || undefined} />
                  <line className="carto-neighbour-hit" x1={a.x} y1={a.y} x2={b.x} y2={b.y} aria-label={name} />
                </g>
              )
            })}
            {nodes.map((n) => {
              const p = pos.get(n.ref)
              if (!p) return null
              const r = RADIUS[Math.min(n.niveau, RADIUS.length - 1)]
              const active = picked?.kind === 'node' && picked.ref === n.ref
              const name = t('cartoNeighbourNode', { name: n.name, level: n.niveau })
              return (
                <g
                  key={n.ref}
                  className={`carto-neighbour-node carto-neighbour-level-${n.niveau}${impactOf(n.ref) ? ` carto-neighbour-impact-${impactOf(n.ref)}` : ''}${nodeLit(n.ref) ? '' : ' dim'}${active ? ' active' : ''}`}
                  style={{ opacity: nodeLit(n.ref) ? OPACITY[Math.min(n.niveau, OPACITY.length - 1)] : undefined }}
                  role="button"
                  tabIndex={0}
                  aria-label={impactOf(n.ref) ? t(impactOf(n.ref) === 'direct' ? 'cartoNeighbourNodeDirect' : 'cartoNeighbourNodeIndirect', { node: name }) : name}
                  aria-pressed={active}
                  data-level={n.niveau}
                  onClick={() => pickNode(n)}
                  onKeyDown={(ev) => activate(ev, () => pickNode(n))}
                  onMouseEnter={() => setHover(n.ref)}
                  onFocus={() => setHover(n.ref)}
                  onBlur={() => setHover(null)}
                >
                  <title>{name}</title>
                  <circle cx={p.x} cy={p.y} r={r} />
                  <text x={p.x} y={p.y + r + 12} textAnchor="middle">
                    {short(n.name)}
                  </text>
                </g>
              )
            })}
          </svg>
        </div>
      )}
      <div className="row carto-cap-legend-values carto-neighbour-legend" role="group" aria-label={t('cartoCapLegend')}>
        {data.relations.map((r, i) => (
          <span key={r.slug} className="row">
            <svg width="28" height="10" aria-hidden="true">
              <line x1="0" y1="5" x2="28" y2="5" className="carto-neighbour-sample" strokeDasharray={DASHES[i % DASHES.length] || undefined} />
            </svg>
            {r.title}
          </span>
        ))}
        {simulate ? (
          <>
            <span className="row">
              <svg width="16" height="16" aria-hidden="true">
                <circle cx="8" cy="8" r="6" className="carto-neighbour-sample-direct" />
              </svg>
              {t('cartoNeighbourImpactDirect')}
            </span>
            <span className="row">
              <svg width="16" height="16" aria-hidden="true">
                <circle cx="8" cy="8" r="6" className="carto-neighbour-sample-indirect" />
              </svg>
              {t('cartoNeighbourImpactIndirect')}
            </span>
          </>
        ) : null}
      </div>
      {simulate ? (
        <div className="stack carto-neighbour-impacts" role="region" aria-label={t('cartoNeighbourImpacts')}>
          <div className="carto-detail-title">{t('cartoNeighbourImpacts')}</div>
          <p className="small">
            {t('cartoNeighbourImpactCounts', {
              direct: impacted.filter((x) => impactOf(x.ref) === 'direct').length,
              indirect: impacted.filter((x) => impactOf(x.ref) === 'indirect').length,
            })}
          </p>
          {byDistance.map((d) => (
            <div key={d} className="stack carto-neighbour-impact-group">
              <span className="muted small">{t('cartoNeighbourImpactLevel', { level: d })}</span>
              <ul className="row carto-neighbour-impact-list">
                {impacted
                  .filter((x) => impact.get(x.ref) === d)
                  .map((x) => (
                    <li key={x.ref}>
                      <button
                        type="button"
                        className={`btn-link${picked?.kind === 'node' && picked.ref === x.ref ? ' active' : ''}`}
                        aria-pressed={picked?.kind === 'node' && picked.ref === x.ref}
                        onClick={() => pickNode(x)}
                      >
                        {x.name}
                      </button>
                    </li>
                  ))}
              </ul>
            </div>
          ))}
        </div>
      ) : null}
      {truncated ? <p className="info-note small">{t('cartoNeighbourTruncated', { max: 60 })}</p> : null}
      {picked?.kind === 'edge' ? (
        <div className="stack carto-matrix-counted" role="region" aria-label={t('cartoNeighbourRelation')}>
          <div className="carto-detail-title">{t('cartoNeighbourRelation')}</div>
          <p className="small">
            {t('cartoNeighbourEdgeText', {
              source: byRef.get(picked.edge.source)?.name ?? '',
              target: byRef.get(picked.edge.cible)?.name ?? '',
              relation: relationTitle(picked.edge.relation),
            })}
            {picked.edge.label && picked.edge.label !== picked.edge.key ? ` · ${picked.edge.label}` : ''}
          </p>
          <RelatedDoc item={itemOf(picked.edge)} />
        </div>
      ) : null}
      {picked?.kind === 'node' ? <RelatedDoc item={picked.item} /> : null}
    </div>
  )
}

export function NeighbourhoodEditor({ view, rank, relationTypes, objectTypes, disabled, onChange }: ViewEditorProps) {
  const { t } = useTranslation()
  const relations = Array.isArray(view.relations) ? (view.relations as string[]) : []
  const objets = Array.isArray(view.objets) ? (view.objets as string[]) : []
  const propagation = view.propagation && typeof view.propagation === 'object' ? (view.propagation as Record<string, Propagation>) : {}
  // Seules les valeurs autres que « les deux » sont écrites, pour les relations suivies.
  const withPropagation = (base: CartoView, next: Record<string, Propagation>, kept: string[]) => {
    const entries = Object.entries(next).filter(([r, way]) => kept.includes(r) && way !== 'les_deux')
    const rest = Object.fromEntries(Object.entries(base).filter(([k]) => k !== 'propagation')) as CartoView
    return entries.length ? { ...rest, propagation: Object.fromEntries(entries) } : rest
  }
  return (
    <div className="row carto-tree-label-line carto-neighbour-editor">
      <ObjectsFilter
        objectTypes={relationTypes}
        value={relations}
        rank={rank}
        disabled={disabled}
        label={t('cartoNeighbourRelationsOf', { rank })}
        emptyText={t('cartoNeighbourChooseRelations')}
        onChange={(next) => onChange(withPropagation({ ...view, relations: next }, propagation, next))}
      />
      {relations.map((relation) => (
        <select
          key={relation}
          className="select"
          aria-label={t('cartoNeighbourPropagationOf', { relation: relationTypes.find((rt) => rt.slug === relation)?.title ?? relation, rank })}
          value={propagation[relation] ?? 'les_deux'}
          disabled={disabled}
          onChange={(e) => onChange(withPropagation(view, { ...propagation, [relation]: e.target.value as Propagation }, relations))}
        >
          <option value="les_deux">{t('cartoNeighbourPropagationBoth', { relation: relationTypes.find((rt) => rt.slug === relation)?.title ?? relation })}</option>
          <option value="vers_cibles">{t('cartoNeighbourPropagationTargets', { relation: relationTypes.find((rt) => rt.slug === relation)?.title ?? relation })}</option>
          <option value="vers_sources">{t('cartoNeighbourPropagationSources', { relation: relationTypes.find((rt) => rt.slug === relation)?.title ?? relation })}</option>
        </select>
      ))}
      <ObjectsFilter
        objectTypes={objectTypes}
        value={objets}
        rank={rank}
        disabled={disabled}
        label={t('cartoNeighbourObjectsOf', { rank })}
        onChange={(next) => {
          const rest = Object.fromEntries(Object.entries(view).filter(([k]) => k !== 'objets')) as CartoView
          onChange(next.length ? { ...rest, objets: next } : rest)
        }}
      />
      <select
        className="select carto-presentation-direction"
        aria-label={t('cartoNeighbourDepthSettingOf', { rank })}
        value={String(typeof view.profondeur === 'number' ? view.profondeur : 2)}
        disabled={disabled}
        onChange={(e) => onChange({ ...view, profondeur: Number(e.target.value) })}
      >
        {[1, 2, 3].map((d) => (
          <option key={d} value={String(d)}>
            {t('cartoNeighbourDepthOption', { count: d })}
          </option>
        ))}
      </select>
      {relations.length > 5 ? <span className="muted small">{t('cartoNeighbourTooMany', { max: 5 })}</span> : null}
    </div>
  )
}

export const NEIGHBOURHOOD_FORMAT: ViewFormat = {
  label: 'cartoViewNeighbourhood',
  create: () => ({ format: 'voisinage', relations: [], profondeur: 2 }),
  Editor: NeighbourhoodEditor,
  Render: NeighbourhoodRender,
  incomplete: (view) => !Array.isArray(view.relations) || view.relations.length === 0 || view.relations.length > 5,
}
