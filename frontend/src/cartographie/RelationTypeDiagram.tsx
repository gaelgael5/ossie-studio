import { useEffect, useMemo, useState } from 'react'
import { Link, useNavigate } from 'react-router-dom'
import { useTranslation } from 'react-i18next'
import type { CartoRelationSide } from '../apiClient'
import { IconButton } from '../components/IconButton'
import { MarkdownView } from '../components/MarkdownView'
import { cartoObjectPath } from './ObjectsTab'

// Le diagramme d'un type de relation autour d'un objet (ticket 7f35a574, Gael : « un
// diagramme pour chaque type de relation, comme ceux faits pour les collectes »). Même
// dessin que le graphe de l'explorateur raw (RawGraph) et mêmes classes `raw-graph-*` :
// l'objet au centre, ceux qui le relient à gauche, ceux qu'il relie à droite. SVG maison
// en colonnes, comme là-bas : quelques dizaines de boîtes, pas besoin d'une bibliothèque.
// Les données sont celles de la fiche : aucun appel de plus.
// Reprise du 30/11 (Gael : « centre le diagramme, environ 80 % de la page ; les composants
// sont cliquables pour afficher la description sur la droite ») : un clic sur une boîte ne
// quitte plus la page, il montre l'objet dans le panneau de droite, qui garde le lien vers
// sa fiche.
// Deuxième reprise du 30/11 : un clic sur une flèche montre la relation (sa description),
// un double-clic ouvre la fiche de l'objet ou de la relation.
// Troisième reprise du 30/11 (Gael : « permettre de selectionner / deselectionner les
// relation en les regroupants par cible et source pour aléger le diagram ») : un panneau à
// gauche, « Sources » et « Cibles », une case par objet lié (toutes ses relations) qu'on
// déplie pour cocher relation par relation. Le choix dure le temps de la fenêtre : il
// allège une lecture, il ne décrit pas l'objet.

const NODE_W = 200
const NODE_H = 46
const COL_GAP = 150
const ROW_GAP = 22
const PAD = 24
// Écart vertical entre deux flèches d'un même couple d'objets (deux relations « Communique »
// vers le même CRM) : chaque relation garde sa flèche, sans doublon de boîte. Assez pour
// que leurs libellés (10 px) ne se chevauchent pas, resserré quand elles sont nombreuses
// pour rester dans la hauteur de la boîte.
const PARALLEL_GAP = 13
const gapFor = (count: number) => Math.min(PARALLEL_GAP, (NODE_H - 6) / Math.max(1, count - 1))

interface Node {
  id: string
  title: string
  key: string | null
  ref: string | null
  typeTitle: string | null
  exists: boolean
  documentation: string
}

interface Edge {
  relation: CartoRelationSide
  node: string
  direction: 'out' | 'in'
}

const nodeId = (direction: 'out' | 'in', r: CartoRelationSide) => `${direction}:${r.other.ref ?? r.other.key ?? r.ref}`

export function RelationTypeDiagram({
  center,
  typeTitle,
  outgoing,
  incoming,
  labelOf,
  onClose,
}: {
  center: { name: string; key: string; ref: string; typeTitle: string; documentation: string }
  typeTitle: string
  /** Les relations de ce seul type, dans chaque sens. */
  outgoing: CartoRelationSide[]
  incoming: CartoRelationSide[]
  /** Le libellé d'une flèche : le nom de la relation, sinon son verbe. */
  labelOf: (r: CartoRelationSide, direction: 'out' | 'in') => string
  onClose: () => void
}) {
  const { t } = useTranslation()
  const navigate = useNavigate()
  // Une boîte (son id) ou une flèche (`rel:` + ref de la relation).
  const [selected, setSelected] = useState('center')
  const openSheet = (ref: string | null) => {
    if (!ref) return
    onClose()
    navigate(cartoObjectPath(ref))
  }
  const title = t('cartoRelDiagramTitle', { relation: typeTitle, name: center.name })

  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if (e.key === 'Escape') onClose()
    }
    window.addEventListener('keydown', onKey)
    return () => window.removeEventListener('keydown', onKey)
  }, [onClose])

  // Les relations masquées (ref), toutes affichées à l'ouverture.
  const [hidden, setHidden] = useState<Set<string>>(new Set())
  const shownIn = useMemo(() => incoming.filter((r) => !hidden.has(String(r.ref))), [incoming, hidden])
  const shownOut = useMemo(() => outgoing.filter((r) => !hidden.has(String(r.ref))), [outgoing, hidden])
  const toggle = (refs: string[], show: boolean) =>
    setHidden((h) => {
      const next = new Set(h)
      for (const ref of refs) {
        if (show) next.delete(ref)
        else next.add(ref)
      }
      return next
    })

  const layout = useMemo(() => {
    const columns: Record<'in' | 'out', Node[]> = { in: [], out: [] }
    const edges: Edge[] = []
    for (const [direction, rows] of [
      ['in', shownIn],
      ['out', shownOut],
    ] as const) {
      for (const r of rows) {
        const id = nodeId(direction, r)
        if (!columns[direction].some((n) => n.id === id)) {
          columns[direction].push({
            id,
            title: r.other.name ?? r.other.key ?? '?',
            key: r.other.key,
            ref: r.other.exists ? r.other.ref : null,
            typeTitle: r.other.type_title,
            exists: r.other.exists,
            documentation: r.other.documentation ?? '',
          })
        }
        edges.push({ relation: r, node: id, direction })
      }
      columns[direction].sort((a, b) => a.title.localeCompare(b.title))
    }
    const tallest = Math.max(1, columns.in.length, columns.out.length)
    const height = PAD * 2 + tallest * (NODE_H + ROW_GAP) - ROW_GAP
    const columnX = { in: PAD, center: PAD + NODE_W + COL_GAP, out: PAD + 2 * (NODE_W + COL_GAP) }
    const pos = new Map<string, { x: number; y: number }>()
    for (const direction of ['in', 'out'] as const) {
      const column = columns[direction]
      const top = (height - (column.length * (NODE_H + ROW_GAP) - ROW_GAP)) / 2
      column.forEach((n, i) => pos.set(n.id, { x: columnX[direction], y: top + i * (NODE_H + ROW_GAP) }))
    }
    const centerPos = { x: columnX.center, y: (height - NODE_H) / 2 }
    // Rang de chaque flèche parmi celles du même objet, pour les écarter.
    const siblings = new Map<string, number>()
    for (const e of edges) siblings.set(e.node, (siblings.get(e.node) ?? 0) + 1)
    const seen = new Map<string, number>()
    const placed = edges.map((e) => {
      const rank = seen.get(e.node) ?? 0
      seen.set(e.node, rank + 1)
      const count = siblings.get(e.node) ?? 1
      const offset = (rank - (count - 1) / 2) * gapFor(count)
      return { ...e, offset }
    })
    const width = PAD * 2 + 3 * NODE_W + 2 * COL_GAP
    return { columns, edges: placed, pos, centerPos, width, height }
  }, [shownIn, shownOut])

  const centerNode: Node = {
    id: 'center',
    title: center.name,
    key: center.key,
    ref: center.ref,
    typeTitle: center.typeTitle,
    exists: true,
    documentation: center.documentation,
  }
  const nodes = [...layout.columns.in, ...layout.columns.out]
  // Une boîte ou une flèche masquée par le panneau de gauche : on revient à l'objet central.
  const pickedEdge = layout.edges.find((e) => `rel:${e.relation.ref}` === selected)
  const pickedNode = selected === 'center' || !pickedEdge ? (nodes.find((n) => n.id === selected) ?? centerNode) : undefined
  const nodeTitle = (id: string) => nodes.find((n) => n.id === id)?.title ?? ''
  // Ce que montre le panneau de droite, pour une boîte comme pour une flèche.
  const picked = pickedEdge
    ? {
        title: pickedEdge.relation.name || pickedEdge.relation.key,
        sub: [pickedEdge.relation.type_title, pickedEdge.relation.key].join(' · '),
        ends:
          pickedEdge.direction === 'in'
            ? `${nodeTitle(pickedEdge.node)} → ${center.name}`
            : `${center.name} → ${nodeTitle(pickedEdge.node)}`,
        ref: pickedEdge.relation.ref as string | null,
        documentation: pickedEdge.relation.documentation ?? '',
      }
    : pickedNode
      ? {
          title: pickedNode.title,
          sub: [pickedNode.typeTitle, pickedNode.key].filter(Boolean).join(' · '),
          ends: null,
          ref: pickedNode.ref,
          documentation: pickedNode.documentation,
        }
      : null
  const short = (text: string, max: number) => (text.length > max ? `${text.slice(0, max - 1)}…` : text)

  return (
    <div className="modal-backdrop">
      <div role="dialog" aria-modal="true" aria-label={title} className="panel modal-panel carto-rel-diagram">
        <div className="row modal-head">
          <h2>{title}</h2>
          <IconButton icon="close" label={t('close')} onClick={onClose} />
        </div>
        <p className="muted small">
          {t('cartoRelDiagramHint', { incoming: incoming.length, outgoing: outgoing.length })}
          {hidden.size > 0 ? ` ${t('cartoRelFilterHidden', { count: hidden.size })}` : null}
        </p>
        <div className="carto-rel-diagram-body">
          <aside className="carto-rel-diagram-filter stack" aria-label={t('cartoRelFilterTitle')}>
            <h3 className="carto-detail-title">{t('cartoRelFilterTitle')}</h3>
            <RelationGroup
              title={t('cartoRelFilterSources')}
              direction="in"
              rows={incoming}
              hidden={hidden}
              labelOf={labelOf}
              onToggle={toggle}
            />
            <RelationGroup
              title={t('cartoRelFilterTargets')}
              direction="out"
              rows={outgoing}
              hidden={hidden}
              labelOf={labelOf}
              onToggle={toggle}
            />
          </aside>
          <div className="raw-graph-canvas">
            <svg
              width={layout.width}
              height={layout.height}
              viewBox={`0 0 ${layout.width} ${layout.height}`}
              role="img"
              aria-label={title}
            >
              <defs>
                <marker id="carto-rel-arrow" viewBox="0 0 10 10" refX="9" refY="5" markerWidth="7" markerHeight="7" orient="auto-start-reverse">
                  <path d="M0,0 L10,5 L0,10 z" className="raw-graph-arrow" />
                </marker>
              </defs>
              {layout.edges.map((e) => {
                const other = layout.pos.get(e.node)
                if (!other) return null
                const c = layout.centerPos
                // Entrante : de l'objet de gauche vers le centre ; sortante : du centre vers la droite.
                const [x1, y1, x2, y2] =
                  e.direction === 'in'
                    ? [other.x + NODE_W, other.y + NODE_H / 2 + e.offset, c.x, c.y + NODE_H / 2 + e.offset]
                    : [c.x + NODE_W, c.y + NODE_H / 2 + e.offset, other.x, other.y + NODE_H / 2 + e.offset]
                const bend = Math.max(40, (x2 - x1) / 2)
                const d = `M${x1},${y1} C${x1 + bend},${y1} ${x2 - bend},${y2} ${x2},${y2}`
                // Le libellé se pose près de l'objet lié, là où les flèches sont déjà écartées.
                const lx = e.direction === 'in' ? x1 + 8 : x2 - 8
                const ly = (e.direction === 'in' ? y1 : y2) - 4
                return (
                  <g
                    key={e.relation.ref}
                    className={`raw-graph-edge carto-rel-edge${selected === `rel:${e.relation.ref}` ? ' selected' : ''}`}
                    data-testid={`carto-rel-edge-${e.relation.ref}`}
                    role="button"
                    tabIndex={0}
                    aria-pressed={selected === `rel:${e.relation.ref}`}
                    aria-label={t('cartoRelDiagramShowRelation', { name: e.relation.name || e.relation.key })}
                    onClick={() => setSelected(`rel:${e.relation.ref}`)}
                    onDoubleClick={() => openSheet(e.relation.ref)}
                    onKeyDown={(ev) => {
                      if (ev.key === 'Enter' || ev.key === ' ') setSelected(`rel:${e.relation.ref}`)
                    }}
                  >
                    <title>{`${e.relation.name || e.relation.key} (${e.relation.key})`}</title>
                    <path d={d} markerEnd="url(#carto-rel-arrow)" />
                    {/* Zone de clic plus large que le trait, invisible : une flèche se vise facilement. */}
                    <path d={d} className="carto-rel-hit" />
                    <text x={lx} y={ly} textAnchor={e.direction === 'in' ? 'start' : 'end'}>
                      {short(labelOf(e.relation, e.direction), 28)}
                    </text>
                  </g>
                )
              })}
              {[centerNode, ...nodes].map((n) => {
                const p = n.id === 'center' ? layout.centerPos : layout.pos.get(n.id)
                if (!p) return null
                return (
                  <g
                    key={n.id}
                    className={`raw-graph-node${n.id === 'center' ? ' center' : ''}${n.exists ? '' : ' external'}${n.id === selected ? ' selected' : ''}`}
                    transform={`translate(${p.x},${p.y})`}
                    role="button"
                    tabIndex={0}
                    aria-pressed={n.id === selected}
                    aria-label={t('cartoRelDiagramShow', { name: n.title })}
                    onClick={() => setSelected(n.id)}
                    onDoubleClick={() => openSheet(n.ref)}
                    onKeyDown={(e) => {
                      if (e.key === 'Enter' || e.key === ' ') setSelected(n.id)
                    }}
                  >
                    <title>{n.exists ? n.title : t('cartoRelDiagramMissing', { key: n.key ?? '' })}</title>
                    <rect width={NODE_W} height={NODE_H} rx="4" />
                    <text x="10" y="19" className="raw-graph-node-title">
                      {short(n.title, 25)}
                    </text>
                    <text x="10" y="36" className="raw-graph-node-sub">
                      {short([n.typeTitle, n.key].filter(Boolean).join(' · '), 30)}
                    </text>
                  </g>
                )
              })}
            </svg>
          </div>
          {picked ? (
            <aside className="carto-rel-diagram-side stack" aria-label={t('cartoRelDocLabel', { name: picked.title })}>
              <h3 className="carto-detail-title">{picked.title}</h3>
              <div className="mono muted small">{picked.sub}</div>
              {picked.ends ? <div className="small">{picked.ends}</div> : null}
              {picked.ref ? (
                <Link to={cartoObjectPath(picked.ref)} className="btn btn-sm" onClick={onClose}>
                  {t('cartoRelDiagramOpenSheet')}
                </Link>
              ) : null}
              <div className="carto-rel-diagram-doc">
                {picked.documentation.trim() ? (
                  <MarkdownView markdown={picked.documentation} label={t('cartoRelDocLabel', { name: picked.title })} />
                ) : (
                  <p className="muted small">{t('cartoRelDocNone')}</p>
                )}
              </div>
            </aside>
          ) : null}
        </div>
        <div className="row modal-foot">
          <button type="button" className="btn" onClick={onClose}>
            {t('close')}
          </button>
        </div>
      </div>
    </div>
  )
}

/** Un groupe du panneau « Relations affichées » : une ligne par objet lié, avec une case
 *  pour toutes ses relations (à moitié cochée si une partie est masquée), dépliable pour
 *  les cocher une à une. */
function RelationGroup({
  title,
  direction,
  rows,
  hidden,
  labelOf,
  onToggle,
}: {
  title: string
  direction: 'in' | 'out'
  rows: CartoRelationSide[]
  hidden: Set<string>
  labelOf: (r: CartoRelationSide, direction: 'in' | 'out') => string
  onToggle: (refs: string[], show: boolean) => void
}) {
  const { t } = useTranslation()
  const [query, setQuery] = useState('')
  const [open, setOpen] = useState<Set<string>>(new Set())
  const groups = useMemo(() => {
    const byObject = new Map<string, { id: string; title: string; relations: CartoRelationSide[] }>()
    for (const r of rows) {
      const id = nodeId(direction, r)
      const found = byObject.get(id) ?? { id, title: r.other.name ?? r.other.key ?? '?', relations: [] }
      found.relations.push(r)
      byObject.set(id, found)
    }
    return [...byObject.values()].sort((a, b) => a.title.localeCompare(b.title))
  }, [rows, direction])
  const needle = query.trim().toLocaleLowerCase()
  const listed = needle ? groups.filter((g) => g.title.toLocaleLowerCase().includes(needle)) : groups
  const refsOf = (list: { relations: CartoRelationSide[] }[]) => list.flatMap((g) => g.relations.map((r) => String(r.ref)))
  if (groups.length === 0) return null
  return (
    <section className="stack carto-rel-filter-group" aria-label={title}>
      <div className="row carto-rel-filter-head">
        <strong>{title}</strong>
        <span className="muted small">{groups.length}</span>
      </div>
      <div className="row carto-rel-filter-actions">
        <button type="button" className="btn btn-sm" onClick={() => onToggle(refsOf(listed), true)}>
          {t('cartoRelFilterAll')}
        </button>
        <button type="button" className="btn btn-sm" onClick={() => onToggle(refsOf(listed), false)}>
          {t('cartoRelFilterNone')}
        </button>
      </div>
      {groups.length > 8 ? (
        <input
          type="search"
          className="input"
          aria-label={t('cartoRelFilterSearch', { group: title })}
          placeholder={t('cartoRelFilterSearchPlaceholder')}
          value={query}
          onChange={(e) => setQuery(e.target.value)}
        />
      ) : null}
      <ul className="carto-rel-filter-list">
        {listed.map((g) => {
          const refs = g.relations.map((r) => String(r.ref))
          const shown = refs.filter((ref) => !hidden.has(ref)).length
          const unfolded = open.has(g.id)
          return (
            <li key={g.id}>
              <div className="carto-rel-filter-row">
                <input
                  type="checkbox"
                  aria-label={t('cartoRelFilterObject', { name: g.title })}
                  checked={shown === refs.length}
                  ref={(el) => {
                    if (el) el.indeterminate = shown > 0 && shown < refs.length
                  }}
                  onChange={() => onToggle(refs, shown < refs.length)}
                />
                <span className="carto-rel-filter-name" title={g.title}>
                  {g.title}
                </span>
                {refs.length > 1 ? (
                  <button
                    type="button"
                    className="carto-rel-filter-fold"
                    aria-expanded={unfolded}
                    aria-label={t(unfolded ? 'cartoRelFilterFold' : 'cartoRelFilterUnfold', { name: g.title })}
                    onClick={() =>
                      setOpen((o) => {
                        const next = new Set(o)
                        if (next.has(g.id)) next.delete(g.id)
                        else next.add(g.id)
                        return next
                      })
                    }
                  >
                    {shown}/{refs.length} {unfolded ? '▾' : '▸'}
                  </button>
                ) : null}
              </div>
              {unfolded ? (
                <ul className="carto-rel-filter-sub">
                  {g.relations.map((r) => (
                    <li key={String(r.ref)}>
                      <label className="carto-rel-filter-row">
                        <input
                          type="checkbox"
                          checked={!hidden.has(String(r.ref))}
                          onChange={(e) => onToggle([String(r.ref)], e.target.checked)}
                        />
                        <span className="carto-rel-filter-name" title={labelOf(r, direction)}>
                          {labelOf(r, direction)}
                        </span>
                      </label>
                    </li>
                  ))}
                </ul>
              ) : null}
            </li>
          )
        })}
      </ul>
    </section>
  )
}

/** Les types de relation présents sur la fiche, avec leurs relations dans chaque sens. */
export function relationTypesOf(outgoing: CartoRelationSide[], incoming: CartoRelationSide[]) {
  const byType = new Map<string, { type: string; title: string; outgoing: CartoRelationSide[]; incoming: CartoRelationSide[] }>()
  const entry = (r: CartoRelationSide) => {
    const found = byType.get(r.type) ?? { type: r.type, title: r.type_title, outgoing: [], incoming: [] }
    byType.set(r.type, found)
    return found
  }
  for (const r of outgoing) entry(r).outgoing.push(r)
  for (const r of incoming) entry(r).incoming.push(r)
  return [...byType.values()].sort((a, b) => a.title.localeCompare(b.title))
}
