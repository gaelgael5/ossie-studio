import type { CartoSequencePreview } from '../apiClient'
import { fitLabel } from './previewLabels'

// Aperçu d'un diagramme de séquence sur sa vignette (epic « Cartographie — diagrammes de
// séquence »), dans le trait des aperçus de processus et de décision : les participants en
// tête (boîte, ou silhouette pour un acteur) avec leur ligne de vie, puis les messages dans
// l'ordre, en flèches d'une ligne de vie à l'autre — pointillées pour une réponse
// (`dotted*`), avec la pointe de leur flèche Mermaid (pleine, croix, asynchrone). Le
// serveur tronque l'aperçu : « … » le dit (`more`). Un message dont un participant n'est
// pas dans l'aperçu n'est pas dessiné.

const MARGIN = 8
const BOX_HEIGHT = 16
const FONT = 8
const HEAD = 5

interface Props {
  preview: CartoSequencePreview | null
  width?: number
  height?: number
}

export function SequencePreview({ preview, width = 300, height = 130 }: Props) {
  const participants = preview?.participants ?? []
  if (participants.length === 0) {
    return <svg className="carto-process-preview carto-seq-preview" viewBox={`0 0 ${width} ${height}`} aria-hidden="true" />
  }
  const column = (width - 2 * MARGIN) / participants.length
  const xs = new Map(participants.map((p, i) => [p.id, MARGIN + column * (i + 0.5)]))
  const boxWidth = Math.max(8, Math.min(column - 6, 80))
  const lifeTop = MARGIN + BOX_HEIGHT
  const bottom = height - MARGIN - (preview?.more ? 6 : 0)
  // Sous les têtes (libellé d'un acteur compris), puis un pas régulier.
  const first = lifeTop + 14
  const messages = (preview?.messages ?? []).filter((m) => xs.has(m.from) && xs.has(m.to))
  const step = messages.length > 1 ? Math.min(12, (bottom - first) / (messages.length - 1)) : 0
  return (
    <svg className="carto-process-preview carto-seq-preview" viewBox={`0 0 ${width} ${height}`} aria-hidden="true">
      {participants.map((p) => {
        const x = xs.get(p.id) ?? 0
        const label = fitLabel(p.label || p.id, boxWidth - 4, FONT)
        return (
          <g key={p.id} className="carto-seq-preview-participant">
            <line className="carto-seq-preview-life" x1={x} y1={lifeTop} x2={x} y2={bottom} />
            {p.type === 'actor' ? (
              <>
                <Actor x={x} y={MARGIN} />
                <text className="carto-bpmn-label" fontSize={FONT} x={x} y={lifeTop + 6} textAnchor="middle" dominantBaseline="middle">
                  {label}
                </text>
              </>
            ) : (
              <>
                <rect className="carto-seq-preview-box" x={x - boxWidth / 2} y={MARGIN} width={boxWidth} height={BOX_HEIGHT} rx={2} />
                <text
                  className="carto-bpmn-label"
                  fontSize={FONT}
                  x={x}
                  y={MARGIN + BOX_HEIGHT / 2}
                  textAnchor="middle"
                  dominantBaseline="middle"
                >
                  {label}
                </text>
              </>
            )}
          </g>
        )
      })}
      {messages.map((m, i) => (
        <Message key={i} x1={xs.get(m.from) ?? 0} x2={xs.get(m.to) ?? 0} y={first + i * step} arrow={m.arrow ?? ''} />
      ))}
      {preview?.more ? (
        <text className="carto-seq-preview-more" fontSize={10} x={width - MARGIN} y={height - 3} textAnchor="end">
          {'…'}
        </text>
      ) : null}
    </svg>
  )
}

/** La silhouette d'un acteur, dans la hauteur d'une boîte. */
function Actor({ x, y }: { x: number; y: number }) {
  return (
    <g className="carto-seq-preview-actor">
      <circle cx={x} cy={y + 3} r={3} />
      <path d={`M ${x} ${y + 6} V ${y + 11} M ${x - 4} ${y + 8} H ${x + 4} M ${x - 3} ${y + 16} L ${x} ${y + 11} L ${x + 3} ${y + 16}`} />
    </g>
  )
}

/** Un message : trait plein ou pointillé, et la pointe de sa flèche Mermaid. */
function Message({ x1, x2, y, arrow }: { x1: number; x2: number; y: number; arrow: string }) {
  const dotted = arrow.startsWith('dotted')
  const className = `carto-seq-preview-message${dotted ? ' carto-seq-preview-dotted' : ''}`
  // `solid-arrow` → `arrow`, `dotted` → `` (sans pointe).
  const tip = arrow.replace(/^(solid|dotted)-?/, '')
  if (x1 === x2) {
    // Un message à soi-même : une boucle à droite de la ligne de vie.
    const loop = 6
    return (
      <g>
        <path className={className} d={`M ${x1} ${y} H ${x1 + 8} V ${y + loop} H ${x1}`} />
        <Tip x={x1} y={y + loop} direction={-1} tip={tip} />
      </g>
    )
  }
  const direction = x2 > x1 ? 1 : -1
  return (
    <g>
      <line className={className} x1={x1} y1={y} x2={x2} y2={y} />
      <Tip x={x2} y={y} direction={direction} tip={tip} />
    </g>
  )
}

function Tip({ x, y, direction, tip }: { x: number; y: number; direction: 1 | -1; tip: string }) {
  const back = x - direction * HEAD
  if (tip === 'arrow') {
    return <polygon className="carto-seq-preview-head" points={`${x},${y} ${back},${y - 2.5} ${back},${y + 2.5}`} />
  }
  if (tip === 'async') {
    return <polyline className="carto-seq-preview-message" points={`${back},${y - 3} ${x},${y} ${back},${y + 3}`} />
  }
  if (tip === 'cross') {
    const c = x - direction * 3
    return <path className="carto-seq-preview-message" d={`M ${c - 2.5} ${y - 2.5} L ${c + 2.5} ${y + 2.5} M ${c - 2.5} ${y + 2.5} L ${c + 2.5} ${y - 2.5}`} />
  }
  return null
}
