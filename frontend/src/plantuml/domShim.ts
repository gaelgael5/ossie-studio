// Le DOM minimal dont le moteur @plantuml/core a besoin dans un Web Worker (ticket docflow
// 035c5fe0).
//
// Pourquoi : le moteur (PlantUML compilé en JavaScript par TeaVM) construit son SVG avec
// `document.createElementNS` et mesure le texte avec un canevas. Un Web Worker n'a pas de
// `document`. Le paquet propose des iframes cachées, mais une iframe de la même origine
// partage le fil de la page : elle la figerait pendant le rendu (jusqu'à 1,5 s, étude
// 9b17aa42). Le moteur n'utilise qu'une petite partie du DOM, relevée dans
// `plantuml.js` 1.2026.10 : la voici, sans dépendance. Un changement de version du moteur
// se vérifie par le banc des genres (`engine.bench.test.ts`).
//
// Les mesures de texte passent par `OffscreenCanvas`, disponible dans un worker. Sans lui
// (Node, pour le banc), une approximation à 0,6 em par caractère : le dessin est moins
// juste, le rendu a lieu quand même.

const SVG_NS = 'http://www.w3.org/2000/svg'

interface Metrics {
  width: number
  actualBoundingBoxAscent: number
  actualBoundingBoxDescent: number
  fontBoundingBoxAscent: number
  fontBoundingBoxDescent: number
}

interface MeasureContext {
  font: string
  measureText(text: string): Metrics
}

let canvasContext: MeasureContext | null | undefined

function measure(text: string, family: string, size: number): Metrics {
  if (canvasContext === undefined) {
    const Offscreen = (globalThis as { OffscreenCanvas?: new (w: number, h: number) => { getContext(kind: '2d'): unknown } })
      .OffscreenCanvas
    canvasContext = Offscreen ? (new Offscreen(1, 1).getContext('2d') as MeasureContext | null) : null
  }
  if (canvasContext) {
    canvasContext.font = `${size}px ${family}`
    return canvasContext.measureText(text)
  }
  return {
    width: text.length * size * 0.6,
    actualBoundingBoxAscent: size * 0.8,
    actualBoundingBoxDescent: size * 0.2,
    fontBoundingBoxAscent: size * 0.8,
    fontBoundingBoxDescent: size * 0.2,
  }
}

function escapeText(value: string): string {
  return value.replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;')
}

function escapeAttribute(value: string): string {
  return escapeText(value).replace(/"/g, '&quot;')
}

abstract class ShimNode {
  parentNode: ShimElement | null = null
  constructor(readonly ownerDocument: ShimDocument) {}
  abstract get textContent(): string
  abstract serialize(): string
  abstract clone(deep: boolean): ShimNode
}

class ShimText extends ShimNode {
  readonly nodeType = 3
  constructor(
    ownerDocument: ShimDocument,
    public data: string,
  ) {
    super(ownerDocument)
  }
  get textContent(): string {
    return this.data
  }
  serialize(): string {
    return escapeText(this.data)
  }
  clone(): ShimNode {
    return new ShimText(this.ownerDocument, this.data)
  }
}

class ShimProcessingInstruction extends ShimNode {
  readonly nodeType = 7
  constructor(
    ownerDocument: ShimDocument,
    readonly target: string,
    readonly data: string,
  ) {
    super(ownerDocument)
  }
  get textContent(): string {
    return this.data
  }
  serialize(): string {
    return `<?${this.target} ${this.data}?>`
  }
  clone(): ShimNode {
    return new ShimProcessingInstruction(this.ownerDocument, this.target, this.data)
  }
}

export class ShimElement extends ShimNode {
  readonly nodeType = 1
  readonly childNodes: ShimNode[] = []
  readonly attrs = new Map<string, string>()
  readonly style: Record<string, string> = {}
  constructor(
    ownerDocument: ShimDocument,
    readonly namespaceURI: string | null,
    readonly tagName: string,
  ) {
    super(ownerDocument)
  }
  get localName(): string {
    return this.tagName
  }
  get firstChild(): ShimNode | null {
    return this.childNodes[0] ?? null
  }
  appendChild<T extends ShimNode>(child: T): T {
    child.parentNode?.removeChild(child)
    this.childNodes.push(child)
    child.parentNode = this
    return child
  }
  removeChild<T extends ShimNode>(child: T): T {
    const index = this.childNodes.indexOf(child)
    if (index >= 0) this.childNodes.splice(index, 1)
    child.parentNode = null
    return child
  }
  get textContent(): string {
    return this.childNodes.map((c) => c.textContent).join('')
  }
  set textContent(value: string | null) {
    this.childNodes.splice(0).forEach((c) => (c.parentNode = null))
    if (value) this.appendChild(new ShimText(this.ownerDocument, String(value)))
  }
  setAttribute(name: string, value: unknown): void {
    this.attrs.set(name, String(value))
  }
  // Le moteur passe le nom qualifié (`xlink:href`) : l'espace de noms est déclaré à la racine.
  setAttributeNS(_namespace: string | null, name: string, value: unknown): void {
    this.attrs.set(name, String(value))
  }
  getAttribute(name: string): string | null {
    return this.attrs.get(name) ?? null
  }
  removeAttribute(name: string): void {
    this.attrs.delete(name)
  }
  /** Boîte d'un `<text>` : la seule que le moteur demande (mesure d'un libellé). */
  getBBox(): { x: number; y: number; width: number; height: number } {
    const size = Number(this.getAttribute('font-size')) || 12
    const m = measure(this.textContent, this.getAttribute('font-family') || 'sans-serif', size)
    const height = m.actualBoundingBoxAscent + m.actualBoundingBoxDescent || size * 1.2
    return { x: 0, y: -m.actualBoundingBoxAscent, width: m.width, height }
  }
  clone(deep: boolean): ShimElement {
    const copy = new ShimElement(this.ownerDocument, this.namespaceURI, this.tagName)
    this.attrs.forEach((value, name) => copy.attrs.set(name, value))
    if (deep) this.childNodes.forEach((c) => copy.appendChild(c.clone(true)))
    return copy
  }
  serialize(root = false): string {
    const xmlns = root && this.namespaceURI && !this.attrs.has('xmlns') ? ` xmlns="${this.namespaceURI}"` : ''
    const attrs = [...this.attrs].map(([name, value]) => ` ${name}="${escapeAttribute(value)}"`).join('')
    if (this.childNodes.length === 0) return `<${this.tagName}${xmlns}${attrs}/>`
    const inner = this.childNodes.map((c) => c.serialize()).join('')
    return `<${this.tagName}${xmlns}${attrs}>${inner}</${this.tagName}>`
  }
}

// --- Canevas ------------------------------------------------------------------------------

const CRC_TABLE = (() => {
  const table = new Uint32Array(256)
  for (let n = 0; n < 256; n += 1) {
    let c = n
    for (let k = 0; k < 8; k += 1) c = c & 1 ? 0xedb88320 ^ (c >>> 1) : c >>> 1
    table[n] = c >>> 0
  }
  return table
})()

function crc32(bytes: Uint8Array): number {
  let c = 0xffffffff
  for (const b of bytes) c = CRC_TABLE[(c ^ b) & 0xff] ^ (c >>> 8)
  return (c ^ 0xffffffff) >>> 0
}

function u32(value: number): number[] {
  return [(value >>> 24) & 0xff, (value >>> 16) & 0xff, (value >>> 8) & 0xff, value & 0xff]
}

function pngChunk(type: string, data: Uint8Array): number[] {
  const body = new Uint8Array(4 + data.length)
  body.set([...type].map((c) => c.charCodeAt(0)))
  body.set(data, 4)
  return [...u32(data.length), ...body, ...u32(crc32(body))]
}

/** PNG (RVBA 8 bits) d'une image, en blocs deflate « stockés » : sans bibliothèque de
 * compression. Le moteur s'en sert pour les sprites bitmap (icônes de C4…), petits ; le
 * PNG est plus lourd qu'au navigateur, le dessin est le même. */
export function encodePng(width: number, height: number, rgba: Uint8ClampedArray): string {
  const stride = width * 4 + 1
  const raw = new Uint8Array(height * stride)
  for (let y = 0; y < height; y += 1) {
    // Octet de filtre de la ligne : 0, aucun filtre.
    raw.set(rgba.subarray(y * width * 4, (y + 1) * width * 4), y * stride + 1)
  }
  const deflate: number[] = [0x78, 0x01]
  let offset = 0
  do {
    const block = raw.subarray(offset, offset + 65535)
    offset += block.length
    const last = offset >= raw.length ? 1 : 0
    deflate.push(last, block.length & 0xff, block.length >>> 8, ~block.length & 0xff, (~block.length >>> 8) & 0xff)
    for (const byte of block) deflate.push(byte)
  } while (offset < raw.length)
  let a = 1
  let b = 0
  for (const byte of raw) {
    a = (a + byte) % 65521
    b = (b + a) % 65521
  }
  deflate.push(...u32(((b << 16) | a) >>> 0))
  const header = new Uint8Array([...u32(width), ...u32(height), 8, 6, 0, 0, 0])
  const png = [
    ...[0x89, 0x50, 0x4e, 0x47, 0x0d, 0x0a, 0x1a, 0x0a],
    ...pngChunk('IHDR', header),
    ...pngChunk('IDAT', new Uint8Array(deflate)),
    ...pngChunk('IEND', new Uint8Array()),
  ]
  let binary = ''
  for (const byte of png) binary += String.fromCharCode(byte)
  return `data:image/png;base64,${btoa(binary)}`
}

interface ShimImageData {
  width: number
  height: number
  data: Uint8ClampedArray
}

/** Le canevas que le moteur demande à `document.createElement('canvas')` : mesurer un
 * texte, ou convertir un sprite bitmap en PNG (`toDataURL`, absent d'OffscreenCanvas). */
class ShimCanvas {
  width = 1
  height = 1
  private pixels: ShimImageData | null = null
  getContext(): MeasureContext & {
    createImageData(width: number, height: number): ShimImageData
    putImageData(image: ShimImageData): void
  } {
    let font = '12px sans-serif'
    return {
      get font() {
        return font
      },
      set font(value: string) {
        font = value
      },
      measureText(text: string) {
        const m = /([\d.]+)px\s+(.*)$/.exec(font)
        return measure(text, m ? m[2] : 'sans-serif', m ? Number(m[1]) : 12)
      },
      createImageData: (width: number, height: number) => ({
        width,
        height,
        data: new Uint8ClampedArray(width * height * 4),
      }),
      putImageData: (image: ShimImageData) => {
        this.pixels = image
      },
    }
  }
  toDataURL(): string {
    const image = this.pixels ?? {
      width: this.width,
      height: this.height,
      data: new Uint8ClampedArray(this.width * this.height * 4),
    }
    return encodePng(image.width, image.height, image.data)
  }
}

export class ShimDocument {
  readonly body: ShimElement
  readonly head: ShimElement
  documentElement: ShimElement | null = null
  // Graphviz (viz-global.js) lit l'adresse du script courant pour situer ses fichiers.
  readonly currentScript = null
  readonly baseURI: string
  constructor(baseURI: string) {
    this.baseURI = baseURI
    this.body = new ShimElement(this, null, 'body')
    this.head = new ShimElement(this, null, 'head')
  }
  createElementNS(namespace: string | null, name: string): ShimElement {
    return new ShimElement(this, namespace, name)
  }
  // Un `<script>` ajouté ici n'est jamais exécuté : le repli du moteur pour charger une
  // bibliothèque par balise (sans PLANTUML_STDLIB_LOADER) ne peut rien télécharger.
  createElement(name: string): ShimElement | ShimCanvas {
    return name === 'canvas' ? new ShimCanvas() : new ShimElement(this, null, name)
  }
  createTextNode(text: string): ShimText {
    return new ShimText(this, text)
  }
  createProcessingInstruction(target: string, data: string): ShimProcessingInstruction {
    return new ShimProcessingInstruction(this, target, data)
  }
  importNode(node: ShimNode, deep: boolean): ShimNode {
    return node.clone(deep)
  }
  getElementById(): null {
    return null
  }
}

function decodeEntities(text: string): string {
  return text
    .replace(/&#(\d+);/g, (_m, n: string) => String.fromCodePoint(Number(n)))
    .replace(/&#x([0-9a-f]+);/gi, (_m, n: string) => String.fromCodePoint(parseInt(n, 16)))
    .replace(/&lt;/g, '<')
    .replace(/&gt;/g, '>')
    .replace(/&quot;/g, '"')
    .replace(/&apos;/g, "'")
    .replace(/&amp;/g, '&')
}

const XML_TOKEN =
  /<!--[\s\S]*?-->|<\?[\s\S]*?\?>|<!\[CDATA\[([\s\S]*?)\]\]>|<!DOCTYPE[^>]*>|<\/([^\s>]+)\s*>|<([^\s/>]+)((?:\s+[^\s=/>]+\s*=\s*(?:"[^"]*"|'[^']*'))*)\s*(\/?)>|([^<]+)/g
const XML_ATTRIBUTE = /([^\s=/>]+)\s*=\s*(?:"([^"]*)"|'([^']*)')/g

/** Lecture d'un fragment SVG : le moteur s'en sert pour insérer une image SVG (sprite). */
export function parseSvg(source: string, baseURI: string): ShimDocument {
  const doc = new ShimDocument(baseURI)
  const root = new ShimElement(doc, null, '#root')
  const stack: ShimElement[] = [root]
  for (const m of source.matchAll(XML_TOKEN)) {
    const top = stack[stack.length - 1]
    if (m[1] !== undefined) top.appendChild(new ShimText(doc, m[1]))
    else if (m[2] !== undefined) {
      if (stack.length > 1) stack.pop()
    } else if (m[3] !== undefined) {
      const element = new ShimElement(doc, SVG_NS, m[3])
      for (const a of (m[4] ?? '').matchAll(XML_ATTRIBUTE)) element.attrs.set(a[1], decodeEntities(a[2] ?? a[3] ?? ''))
      top.appendChild(element)
      if (!m[5]) stack.push(element)
    } else if (m[6] !== undefined && m[6].trim()) top.appendChild(new ShimText(doc, decodeEntities(m[6])))
  }
  doc.documentElement = (root.childNodes.find((c) => c instanceof ShimElement) as ShimElement | undefined) ?? null
  return doc
}

/** Pose le DOM minimal sur `scope` (le worker, ou `globalThis` pour le banc). */
export function installDomShim(scope: Record<string, unknown>, baseURI: string): void {
  // Les paquets des bibliothèques (c4.min.js…) écrivent dans `window.PLANTUML_STDLIB`.
  scope.window = scope
  scope.document = new ShimDocument(baseURI)
  scope.DOMParser = class {
    parseFromString(source: string): ShimDocument {
      return parseSvg(source, baseURI)
    }
  }
  scope.XMLSerializer = class {
    serializeToString(node: ShimNode): string {
      return node instanceof ShimElement ? node.serialize(true) : node.serialize()
    }
  }
}
