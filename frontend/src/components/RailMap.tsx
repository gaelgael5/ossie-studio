import { useMemo, useState } from 'react'
import type { ReactElement } from 'react'
import { useTranslation } from 'react-i18next'
import type { RailEdge, RailMapData, RailNode } from '../apiClient'

// Palette d'Okabe-Ito : distinguable en cas de daltonisme. Combinée à une forme
// par voie, la lecture ne repose jamais sur la seule couleur.
const PALETTE = ['#0072B2', '#009E73', '#D55E00', '#CC79A7', '#E69F00', '#56B4E9', '#000000']
const LANE_GAP = 34
// Une rangée par commit : le dessin des voies à gauche, son texte (message, auteur,
// date, gare) à droite, sur la même hauteur (Gael, 08/12/2026 : « il est temps de finir
// la partie chemin de fer » — le dessin seul ne disait rien de chaque commit).
export const ROW_GAP = 34
const MARGIN_X = 22
const MARGIN_TOP = ROW_GAP / 2

const color = (lane: number) => PALETTE[lane % PALETTE.length]

interface Props {
  data: RailMapData
  selected: number | null
  onSelectVersion?: (n: number) => void
  /** Commit dont le détail est ouvert (surligné). */
  selectedCommit?: string | null
  onSelectCommit?: (sha: string) => void
  onLoadOlder: () => void
  formatDate: (iso: string) => string
}

function shape(lane: number, kind: string, cx: number, cy: number, shapeName: string): ReactElement {
  const c = color(lane)
  const station = kind === 'version'
  const unpub = kind === 'unpublished'
  const r = station ? 9 : 5
  // Non publié : contour pointillé, sans remplissage (arrêt « fantôme »).
  // Sinon : pastille pleine cerclée de blanc pour se détacher des voisins.
  const common = {
    fill: unpub ? 'none' : c,
    stroke: unpub ? c : '#ffffff',
    strokeWidth: station ? 2.5 : unpub ? 2 : 1.5,
    strokeDasharray: unpub ? '3 2' : undefined,
  }
  switch (shapeName) {
    case 'square':
      return <rect x={cx - r} y={cy - r} width={r * 2} height={r * 2} rx={station ? 3 : 1} {...common} />
    case 'triangle':
      return <polygon points={`${cx},${cy - r} ${cx + r},${cy + r} ${cx - r},${cy + r}`} {...common} />
    case 'diamond':
      return <polygon points={`${cx},${cy - r} ${cx + r},${cy} ${cx},${cy + r} ${cx - r},${cy}`} {...common} />
    default:
      return <circle cx={cx} cy={cy} r={r} {...common} />
  }
}

export function RailMap({
  data,
  selected,
  onSelectVersion,
  selectedCommit = null,
  onSelectCommit,
  onLoadOlder,
  formatDate,
}: Props) {
  const { t } = useTranslation()
  const [versionsOnly, setVersionsOnly] = useState(false)

  const shapeByLane = useMemo(() => {
    const map = new Map<number, string>()
    data.lines.forEach((l) => map.set(l.lane, l.shape))
    return map
  }, [data.lines])

  const x = (lane: number) => MARGIN_X + lane * LANE_GAP
  const y = (row: number) => MARGIN_TOP + row * ROW_GAP
  const lanes = data.lines.length
  const rows = data.nodes.length
  const width = MARGIN_X * 2 + Math.max(0, lanes - 1) * LANE_GAP + 2
  const height = Math.max(1, rows) * ROW_GAP
  const laneName = useMemo(() => {
    const map = new Map<number, string>()
    data.lines.forEach((l) => map.set(l.lane, l.name))
    return map
  }, [data.lines])

  // Étendue de chaque voie, pour tracer la « ligne » continue.
  const extent = useMemo(() => {
    const m = new Map<number, { min: number; max: number }>()
    data.nodes.forEach((n) => {
      const e = m.get(n.lane)
      if (!e) m.set(n.lane, { min: n.row, max: n.row })
      else m.set(n.lane, { min: Math.min(e.min, n.row), max: Math.max(e.max, n.row) })
    })
    return m
  }, [data.nodes])

  const edgeVisible = (e: RailEdge) => !versionsOnly || e.kind !== 'normal'
  const nodeVisible = (n: RailNode) => !versionsOnly || n.kind === 'version' || n.is_switch

  const edgePath = (e: RailEdge): string => {
    const x1 = x(e.from_lane)
    const y1 = y(e.from_row)
    const x2 = x(e.to_lane)
    const y2 = e.to_row === null ? height - 4 : y(e.to_row)
    if (e.to_row === null) return `M${x1},${y1} L${x1},${y2}`
    if (x1 === x2) return `M${x1},${y1} L${x2},${y2}`
    const mid = (y1 + y2) / 2
    return `M${x1},${y1} C${x1},${mid} ${x2},${mid} ${x2},${y2}`
  }

  const title = (n: RailNode): string => {
    const parts = [n.subject, `${n.author} · ${formatDate(n.date)}`, n.short]
    if (n.kind === 'version' && n.number !== null) {
      parts.unshift(t('railStation', { number: n.number, label: n.label ?? '' }))
    }
    return parts.join('\n')
  }

  const choose = (n: RailNode) => {
    if (n.kind === 'version' && n.number !== null) onSelectVersion?.(n.number)
    onSelectCommit?.(n.sha)
  }

  const hasVersions = data.nodes.some((n) => n.kind === 'version')

  return (
    <div>
      <div
        style={{ display: 'flex', gap: 16, alignItems: 'center', flexWrap: 'wrap', marginBottom: 8 }}
      >
        <button
          type="button"
          className="btn btn-sm"
          aria-pressed={versionsOnly}
          onClick={() => setVersionsOnly((v) => !v)}
        >
          {versionsOnly ? t('showAll') : t('versionsOnly')}
        </button>
        <ul
          style={{ display: 'flex', gap: 14, listStyle: 'none', margin: 0, padding: 0, flexWrap: 'wrap' }}
        >
          {data.lines.map((l) => (
            <li
              key={l.ref}
              style={{ display: 'inline-flex', alignItems: 'center', gap: 6, fontSize: 13 }}
            >
              <svg width="18" height="18" aria-hidden="true">
                {shape(l.lane, 'commit', 9, 9, shapeByLane.get(l.lane) ?? 'circle')}
              </svg>
              {l.kind === 'root' ? `${l.name} (${t('kindRoot')})` : l.name}
            </li>
          ))}
        </ul>
      </div>

      {!hasVersions ? <p className="muted small">{t('noVersionsYet')}</p> : null}

      <div className="railmap-scroll">
        <div className="railmap-canvas" style={{ height }}>
          <svg
            className="railmap-svg"
            width={width}
            height={height}
            role="img"
            aria-label={t('railmapAria')}
          >
            {/* Les « lignes » : une voie continue par branche. */}
            {data.lines.map((l) => {
              const e = extent.get(l.lane)
              if (!e) return null
              return (
                <line
                  key={`lane-${l.lane}`}
                  x1={x(l.lane)}
                  y1={y(e.min)}
                  x2={x(l.lane)}
                  y2={y(e.max)}
                  stroke={color(l.lane)}
                  strokeWidth={3}
                  strokeOpacity={0.35}
                />
              )
            })}
            {/* Arêtes : filiation, aiguillages (switch) et jonctions (merge). */}
            {data.edges.filter(edgeVisible).map((e) => (
              <path
                key={`${e.child}-${e.parent}`}
                d={edgePath(e)}
                fill="none"
                stroke={color(e.kind === 'merge' ? e.to_lane : e.from_lane)}
                strokeWidth={e.kind === 'normal' ? 3 : 2.5}
                strokeDasharray={e.kind === 'merge' ? '5 3' : undefined}
                strokeOpacity={0.8}
              />
            ))}
            {/* Nœuds : arrêts, gares (versions), non publiés. */}
            {data.nodes.filter(nodeVisible).map((n) => {
              const cx = x(n.lane)
              const cy = y(n.row)
              const isStation = n.kind === 'version'
              return (
                <g key={n.sha}>
                  <title>{title(n)}</title>
                  {(isStation && selected === n.number) || selectedCommit === n.sha ? (
                    <circle cx={cx} cy={cy} r={isStation ? 14 : 10} fill="none" stroke={color(n.lane)} strokeWidth={2} />
                  ) : null}
                  {shape(n.lane, n.kind, cx, cy, shapeByLane.get(n.lane) ?? 'circle')}
                </g>
              )
            })}
          </svg>
          {/* Le texte de chaque commit, sur sa rangée : un bouton qui ouvre son détail. */}
          <ul className="railmap-rows" aria-label={t('railmapCommits')}>
            {data.nodes.filter(nodeVisible).map((n) => {
              const isStation = n.kind === 'version' && n.number !== null
              return (
                <li key={n.sha} className="railmap-row-item" style={{ top: n.row * ROW_GAP, height: ROW_GAP }}>
                  <button
                    type="button"
                    className={`railmap-row${selectedCommit === n.sha ? ' is-selected' : ''}`}
                    title={title(n)}
                    style={{ paddingLeft: width + 4 }}
                    onClick={() => choose(n)}
                  >
                    {isStation ? (
                      <span className="railmap-station" style={{ borderColor: color(n.lane) }}>
                        {t('railStationShort', { number: n.number, label: n.label ?? '' })}
                      </span>
                    ) : null}
                    {n.kind === 'unpublished' ? <span className="railmap-unpublished">{t('railUnpublished')}</span> : null}
                    {n.is_switch ? (
                      <span className="railmap-branch" style={{ color: color(n.lane) }}>
                        {laneName.get(n.lane)}
                      </span>
                    ) : null}
                    <span className="railmap-subject">{n.subject}</span>
                    <span className="railmap-author">{n.author}</span>
                    <span className="railmap-date">{formatDate(n.date)}</span>
                    <code className="railmap-sha">{n.short}</code>
                  </button>
                </li>
              )
            })}
          </ul>
        </div>
      </div>

      {data.has_more ? (
        <button type="button" className="btn btn-sm" onClick={onLoadOlder} style={{ marginTop: 8 }}>
          {t('loadOlder')}
        </button>
      ) : data.offset + data.limit < data.total ? (
        // Décision de Gael (ticket df547680) : au plafond de 5 000 commits, le serveur rend
        // `has_more` faux alors qu'il en reste ; la personne doit savoir que l'historique
        // est tronqué. Déduit de la réponse, sans champ nouveau (format de la route gardé).
        <p className="muted small">{t('railmapCapped')}</p>
      ) : null}
    </div>
  )
}
