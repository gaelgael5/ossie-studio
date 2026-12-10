// Le cadre d'un cliché exposé sur un site tiers (epic be2785a7, ticket 713ea657) : calculs purs,
// sans React. Le dessin est le SVG que rend le composant du diagramme (standard d'export urban-*),
// en coordonnées du dessin (son `viewBox`, mesuré dans un vrai navigateur : stables quand le
// diagramme grandit). Le cadre est posé par son centre dans ces coordonnées, son zoom (pixels de
// l'écran par unité du dessin) et sa taille en pixels de l'écran ; l'image fait `scale` fois le
// cadre (le serveur donne le facteur et les tailles proposées : `frame` de la liste des clichés).
//
// Écarté : piloter la vue de l'éditeur (zoom, défilement) pour recadrer le composant lui-même.
// Aucun composant n'expose de zone à exporter ; on ne touche pas à leurs entrailles. Ossie
// montre l'export complet du composant et découpe la zone lui-même.

export interface Box {
  x: number
  y: number
  width: number
  height: number
}

export interface FrameSize {
  width: number
  height: number
}

export interface Frame extends FrameSize {
  /** Centre du cadre, dans les coordonnées du dessin. */
  cx: number
  cy: number
  /** Pixels de l'écran par unité du dessin. */
  zoom: number
}

export interface FrameLimits {
  min: number
  max: number
  zoomMin: number
  zoomMax: number
}

export type Edge = 'left' | 'right' | 'top' | 'bottom' | 'top-left' | 'top-right' | 'bottom-left' | 'bottom-right'

const SVG_NS = 'http://www.w3.org/2000/svg'

function clamp(value: number, min: number, max: number): number {
  return Math.min(max, Math.max(min, value))
}

/** Un nombre sans traîne de décimales flottantes (`0.30000000000000004`). */
function tidy(value: number): number {
  return Number(value.toFixed(4))
}

/** Le `viewBox` du SVG rendu par le composant ; `null` s'il manque ou ne se lit pas. */
export function parseViewBox(svg: string): Box | null {
  const doc = new DOMParser().parseFromString(svg, 'image/svg+xml')
  const root = doc.documentElement
  if (root.localName !== 'svg' || doc.getElementsByTagName('parsererror').length > 0) return null
  const parts = (root.getAttribute('viewBox') ?? '').trim().split(/[\s,]+/).map(Number)
  if (parts.length !== 4 || parts.some((n) => !Number.isFinite(n))) return null
  const [x, y, width, height] = parts as [number, number, number, number]
  return width > 0 && height > 0 ? { x, y, width, height } : null
}

export function clampZoom(zoom: number, limits: FrameLimits): number {
  return clamp(zoom, limits.zoomMin, limits.zoomMax)
}

export function clampSize(value: number, limits: FrameLimits): number {
  return clamp(Math.round(value), limits.min, limits.max)
}

/** Le zoom qui montre tout le dessin dans un cadre de cette taille, sans jamais l'agrandir. */
export function fitZoom(box: Box, size: FrameSize, limits: FrameLimits): number {
  return tidy(clampZoom(Math.min(1, size.width / box.width, size.height / box.height), limits))
}

/** Une taille proposée : le cadre prend cette taille et se centre sur le centre de gravité du
 * dessin (le centre de son `viewBox`, marge symétrique comprise). Le zoom ne change pas. */
export function presetFrame(frame: Frame, box: Box, size: FrameSize): Frame {
  return { ...frame, cx: tidy(box.x + box.width / 2), cy: tidy(box.y + box.height / 2), width: size.width, height: size.height }
}

/** Le cadre à l'ouverture : la première taille proposée, tout le dessin visible. */
export function initialFrame(box: Box, size: FrameSize, limits: FrameLimits): Frame {
  return presetFrame({ cx: 0, cy: 0, zoom: fitZoom(box, size, limits), ...size }, box, size)
}

/** La zone du dessin que montre le cadre. */
export function frameRegion(frame: Frame): Box {
  const width = frame.width / frame.zoom
  const height = frame.height / frame.zoom
  return { x: tidy(frame.cx - width / 2), y: tidy(frame.cy - height / 2), width: tidy(width), height: tidy(height) }
}

export function imageSize(frame: FrameSize, scale: number): FrameSize {
  return { width: frame.width * scale, height: frame.height * scale }
}

/** Glisser le dessin de (dx, dy) pixels affichés, à l'échelle d'affichage `k`. */
export function pan(frame: Frame, dx: number, dy: number, k: number): Frame {
  const unit = frame.zoom * k
  return { ...frame, cx: tidy(frame.cx - dx / unit), cy: tidy(frame.cy - dy / unit) }
}

export function zoomBy(frame: Frame, factor: number, limits: FrameLimits): Frame {
  return { ...frame, zoom: tidy(clampZoom(frame.zoom * factor, limits)) }
}

/** Tirer un bord (ou un coin) du cadre de (dx, dy) pixels affichés depuis `start`, à l'échelle
 * `k` du début du geste : le cadre grandit ou rétrécit des deux côtés, autour de son centre,
 * sans ratio imposé (Gael, 10/12/2026). */
export function resize(start: Frame, edge: Edge, dx: number, dy: number, k: number, limits: FrameLimits): Frame {
  let { width, height } = start
  if (edge.includes('right')) width = start.width + (2 * dx) / k
  if (edge.includes('left')) width = start.width - (2 * dx) / k
  if (edge.includes('bottom')) height = start.height + (2 * dy) / k
  if (edge.includes('top')) height = start.height - (2 * dy) / k
  return { ...start, width: clampSize(width, limits), height: clampSize(height, limits) }
}

/** L'échelle d'affichage : un cadre plus grand que la scène est montré réduit, jamais agrandi. */
export function displayScale(frame: FrameSize, stage: FrameSize, padding: number): number {
  return tidy(Math.min(1, (stage.width - 2 * padding) / frame.width, (stage.height - 2 * padding) / frame.height))
}

/** Où poser l'image du dessin complet dans la scène, le cadre étant centré dans celle-ci. */
export function drawingPlacement(
  box: Box,
  frame: Frame,
  k: number,
  stage: FrameSize,
): { left: number; top: number; width: number; height: number } {
  const unit = frame.zoom * k
  return {
    left: tidy(stage.width / 2 - (frame.cx - box.x) * unit),
    top: tidy(stage.height / 2 - (frame.cy - box.y) * unit),
    width: tidy(box.width * unit),
    height: tidy(box.height * unit),
  }
}

/** Le SVG du cliché : le dessin du composant, gardé tel quel, réduit à la zone du cadre
 * (`viewBox`), annoncé à `scale` fois la taille du cadre, sur fond uni (une zone du cadre hors
 * du dessin ne reste pas transparente). Lève une erreur si `svg` n'est pas un SVG. */
export function cropSvg(svg: string, frame: Frame, scale: number, background = '#ffffff'): string {
  const doc = new DOMParser().parseFromString(svg, 'image/svg+xml')
  const root = doc.documentElement
  if (root.localName !== 'svg' || root.namespaceURI !== SVG_NS || doc.getElementsByTagName('parsererror').length > 0) {
    throw new Error('svg')
  }
  const region = frameRegion(frame)
  const size = imageSize(frame, scale)
  root.setAttribute('viewBox', `${region.x} ${region.y} ${region.width} ${region.height}`)
  root.setAttribute('width', String(size.width))
  root.setAttribute('height', String(size.height))
  const fill = doc.createElementNS(SVG_NS, 'rect')
  fill.setAttribute('x', String(region.x))
  fill.setAttribute('y', String(region.y))
  fill.setAttribute('width', String(region.width))
  fill.setAttribute('height', String(region.height))
  fill.setAttribute('fill', background)
  root.insertBefore(fill, root.firstChild)
  return new XMLSerializer().serializeToString(doc)
}

/** L'image d'un cliché : la zone du cadre dans le dessin, en SVG telle quelle ou rendue en PNG
 * à `scale` fois le cadre. Sert à la prise (ticket 713ea657) et au recalcul à la publication
 * (ticket 417b9411), pour que les deux donnent la même image avec les mêmes paramètres. */
export async function snapshotImage(
  drawingSvg: string,
  frame: Frame,
  scale: number,
  format: 'png' | 'svg',
  raster: (svg: string, size: FrameSize) => Promise<Blob> = rasterize,
): Promise<Blob> {
  const svg = cropSvg(drawingSvg, frame, scale)
  return format === 'svg' ? new Blob([svg], { type: 'image/svg+xml' }) : raster(svg, imageSize(frame, scale))
}

/** Le PNG d'un SVG à cette taille exacte, dessiné par le navigateur (le SVG du composant porte
 * ses styles : rien n'est chargé d'ailleurs). Navigateur seulement : jsdom n'a pas de canevas. */
export async function rasterize(svg: string, size: FrameSize): Promise<Blob> {
  const url = URL.createObjectURL(new Blob([svg], { type: 'image/svg+xml' }))
  try {
    const image = new Image()
    await new Promise<void>((resolve, reject) => {
      image.onload = () => resolve()
      image.onerror = () => reject(new Error('svg'))
      image.src = url
    })
    const canvas = document.createElement('canvas')
    canvas.width = size.width
    canvas.height = size.height
    const context = canvas.getContext('2d')
    if (!context) throw new Error('canvas')
    context.drawImage(image, 0, 0, size.width, size.height)
    return await new Promise<Blob>((resolve, reject) =>
      canvas.toBlob((blob) => (blob ? resolve(blob) : reject(new Error('png'))), 'image/png'),
    )
  } finally {
    URL.revokeObjectURL(url)
  }
}
