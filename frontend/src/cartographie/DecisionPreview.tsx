import type { CartoDecisionPreview } from '../apiClient'
import { wrapLabel } from './previewLabels'

// Aperçu du dessin d'une décision DMN (ticket c5a78542) : les formes du fichier aux
// positions de sa section DMNDI, en symboles simplifiés de la notation DMN — décision
// (rectangle), donnée d'entrée (ovale allongé), source d'autorité (bas ondulé), modèle de
// connaissance (coins coupés), annotation (crochet) — et les liens, en trait sarcelle,
// comme l'aperçu d'un processus. Sur une vignette, sans libellé ; dans la fenêtre
// d'import et sur la page d'une décision, avec les libellés.

const MARGIN = 8

interface Props {
  preview: CartoDecisionPreview
  width?: number
  height?: number
  labels?: boolean
}

type Box = CartoDecisionPreview['boxes'][number]

function shape(kind: Box['kind'], x: number, y: number, w: number, h: number, key: string) {
  const cls = `carto-dmn-shape carto-dmn-${kind}`
  if (kind === 'input') {
    return <rect key={key} className={cls} x={x} y={y} width={w} height={h} rx={h / 2} />
  }
  if (kind === 'source') {
    const wave = Math.min(h / 5, 8)
    const d =
      `M ${x} ${y} H ${x + w} V ${y + h - wave} ` +
      `C ${x + (3 * w) / 4} ${y + h - 3 * wave}, ${x + w / 4} ${y + h + wave}, ${x} ${y + h - wave} Z`
    return <path key={key} className={cls} d={d} />
  }
  if (kind === 'knowledge') {
    const c = Math.min(w, h) / 5
    const points = `${x + c},${y} ${x + w},${y} ${x + w},${y + h - c} ${x + w - c},${y + h} ${x},${y + h} ${x},${y + c}`
    return <polygon key={key} className={cls} points={points} />
  }
  if (kind === 'annotation') {
    const d = `M ${x + Math.min(10, w / 4)} ${y} H ${x} V ${y + h} H ${x + Math.min(10, w / 4)}`
    return <path key={key} className={cls} d={d} />
  }
  const rounded = kind === 'service' ? Math.min(8, w / 8) : 0
  return <rect key={key} className={cls} x={x} y={y} width={w} height={h} rx={rounded} />
}

export function DecisionPreview({ preview, width = 300, height = 130, labels = false }: Props) {
  const { boxes, links } = preview
  if (boxes.length === 0) {
    return <svg className="carto-process-preview" viewBox={`0 0 ${width} ${height}`} aria-hidden="true" />
  }
  const xs = [...boxes.flatMap((b) => [b.x, b.x + b.l]), ...links.flatMap((l) => l.points.map((p) => p[0]))]
  const ys = [...boxes.flatMap((b) => [b.y, b.y + b.h]), ...links.flatMap((l) => l.points.map((p) => p[1]))]
  const minX = Math.min(...xs)
  const minY = Math.min(...ys)
  const spanX = Math.max(...xs) - minX || 1
  const spanY = Math.max(...ys) - minY || 1
  const scale = Math.min((width - 2 * MARGIN) / spanX, (height - 2 * MARGIN) / spanY, 1)
  const offsetX = (width - spanX * scale) / 2
  const offsetY = (height - spanY * scale) / 2
  const px = (x: number) => offsetX + (x - minX) * scale
  const py = (y: number) => offsetY + (y - minY) * scale
  const font = Math.max(6, Math.min(11, 11 * scale * 1.6))
  return (
    <svg className="carto-process-preview" viewBox={`0 0 ${width} ${height}`} aria-hidden="true">
      {links.map((l, i) => (
        <polyline
          key={`l${i}`}
          className="carto-bpmn-flow"
          points={l.points.map((p) => `${px(p[0])},${py(p[1])}`).join(' ')}
        />
      ))}
      {boxes.map((b, i) => {
        const x = px(b.x)
        const y = py(b.y)
        const w = b.l * scale
        const h = b.h * scale
        return (
          <g key={`b${i}`}>
            {shape(b.kind, x, y, w, h, `s${i}`)}
            {labels && b.label ? <ShapeLabel label={b.label} x={x} y={y} w={w} h={h} font={font} /> : null}
          </g>
        )
      })}
    </svg>
  )
}

function ShapeLabel({ label, x, y, w, h, font }: { label: string; x: number; y: number; w: number; h: number; font: number }) {
  const lines = wrapLabel(label, w - 6, h - 4, font)
  const lineHeight = font * 1.2
  const top = y + h / 2 - ((lines.length - 1) * lineHeight) / 2
  return (
    <text className="carto-bpmn-label" fontSize={font} textAnchor="middle" dominantBaseline="middle">
      {lines.map((line, i) => (
        <tspan key={i} x={x + w / 2} y={top + i * lineHeight}>
          {line}
        </tspan>
      ))}
    </text>
  )
}
