import type { CartoSequencePreview } from '../apiClient'
import { sanitizeSvg } from '../plantuml/sanitize'
import { fitLabel } from './previewLabels'

// Aperçu d'un diagramme de séquence sur sa vignette (epic « Cartographie — diagrammes de
// séquence »), dans le trait des aperçus de processus et de décision : les participants en
// tête (boîte, ou silhouette pour un acteur) avec leur ligne de vie, puis les messages dans
// l'ordre, en flèches d'une ligne de vie à l'autre — pointillées pour une réponse
// (`dotted*`), avec la pointe de leur flèche Mermaid (pleine, croix, asynchrone). Le
// serveur tronque l'aperçu : « … » le dit (`more`). Un message dont un participant n'est
// pas dans l'aperçu n'est pas dessiné.
// Icônes et écart (epic 35d47731) : un participant qui porte une icône du catalogue la montre
// à la place de sa boîte (comme le composant, qui la dessine au-dessus du nom, et à la place
// du bonhomme d'un acteur), son nom dessous. Les participants sont placés comme dans le
// dessin, à l'échelle : une largeur tirée de leur nom, et l'écart effectif de la séquence
// entre deux voisins ; le tout réduit pour tenir dans la vignette, sans être agrandi au-delà
// de la taille d'une boîte d'avant l'epic.

const MARGIN = 8
const BOX_HEIGHT = 16
const FONT = 8
const HEAD = 5
const ICON = 12
// La largeur d'une boîte dans le dessin du composant, d'après son nom (police de 13 px) :
// ce qui donne leur proportion aux écarts.
const DRAWN_CHAR = 7.3
const DRAWN_PAD = 24
const DRAWN_MIN = 60
const DRAWN_MAX = 220
const DEFAULT_GAP = 42
// Au plus, une boîte de 60 px du dessin fait 78 px dans la vignette (80 avant l'epic).
const MAX_SCALE = 1.3

/** Le centre et la largeur de chaque participant dans la vignette. */
export function previewColumns(labels: string[], width: number, gap: number): { x: number; w: number }[] {
  const drawn = labels.map((label) => Math.min(DRAWN_MAX, Math.max(DRAWN_MIN, label.length * DRAWN_CHAR + DRAWN_PAD)))
  const total = drawn.reduce((sum, w) => sum + w, 0) + Math.max(0, labels.length - 1) * gap
  const room = width - 2 * MARGIN
  const scale = total > 0 ? Math.min(room / total, MAX_SCALE) : 1
  let left = MARGIN + (room - total * scale) / 2
  return drawn.map((w) => {
    const x = left + (w * scale) / 2
    left += (w + gap) * scale
    return { x, w: Math.max(8, w * scale) }
  })
}

/** L'icône prête à insérer : assainie (comme partout où un SVG de l'espace entre dans la
 *  page), à la taille voulue. `null` : illisible. */
const prepared = new Map<string, string | null>()
function iconMarkup(svg: string): string | null {
  const known = prepared.get(svg)
  if (known !== undefined) return known
  let out: string | null = null
  const root = new DOMParser().parseFromString(sanitizeSvg(svg).svg, 'image/svg+xml').documentElement
  if (root.localName === 'svg' && !root.querySelector('parsererror')) {
    root.setAttribute('width', String(ICON))
    root.setAttribute('height', String(ICON))
    out = new XMLSerializer().serializeToString(root)
  }
  prepared.set(svg, out)
  return out
}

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
  const columns = previewColumns(
    participants.map((p) => p.label || p.id),
    width,
    preview?.participant_gap ?? DEFAULT_GAP,
  )
  const xs = new Map(participants.map((p, i) => [p.id, columns[i].x]))
  const lifeTop = MARGIN + BOX_HEIGHT
  const bottom = height - MARGIN - (preview?.more ? 6 : 0)
  // Sous les têtes (libellé d'un acteur compris), puis un pas régulier.
  const first = lifeTop + 14
  const messages = (preview?.messages ?? []).filter((m) => xs.has(m.from) && xs.has(m.to))
  const step = messages.length > 1 ? Math.min(12, (bottom - first) / (messages.length - 1)) : 0
  return (
    <svg className="carto-process-preview carto-seq-preview" viewBox={`0 0 ${width} ${height}`} aria-hidden="true">
      {participants.map((p, i) => {
        const { x, w: boxWidth } = columns[i]
        const label = fitLabel(p.label || p.id, boxWidth - 4, FONT)
        const icon = p.icon && preview?.icons?.[p.icon] ? iconMarkup(preview.icons[p.icon]) : null
        return (
          <g key={p.id} className="carto-seq-preview-participant">
            <line className="carto-seq-preview-life" x1={x} y1={lifeTop} x2={x} y2={bottom} />
            {icon || p.type === 'actor' ? (
              <>
                {icon ? (
                  <g
                    className="carto-seq-preview-icon"
                    transform={`translate(${x - ICON / 2} ${MARGIN})`}
                    dangerouslySetInnerHTML={{ __html: icon }}
                  />
                ) : (
                  <Actor x={x} y={MARGIN} />
                )}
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
