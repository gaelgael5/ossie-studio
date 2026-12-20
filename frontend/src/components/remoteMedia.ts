// Images et vidéos distantes (ticket 06cf8e16, décision de Gael du 20/12/2026) : une image,
// une vidéo ou un son d'une autre origine que l'application n'est jamais chargé par le
// navigateur du lecteur. Il est remplacé par un lien vers son adresse, que le lecteur ouvre
// s'il le veut. Sans cela, un texte d'Ossie (Markdown, diagramme Mermaid, contrat Swagger)
// ferait appeler un hôte tiers à chaque lecture : qui lit quoi, et quand, se lirait chez lui.
// La politique de contenu de l'écran (`img-src`/`media-src` sans hôte tiers, nginx.conf)
// le garantit aussi ; ce module donne le lien à la place d'une image cassée.
//
// Règle unique, quelle que soit la source du texte : une adresse est locale si elle est
// relative, de la même origine que l'écran, ou embarquée (`data:`, `blob:`).

import type { DOMPurify } from 'dompurify'

const SVG_NS = 'http://www.w3.org/2000/svg'
const XLINK_NS = 'http://www.w3.org/1999/xlink'

function here(): string {
  return typeof window === 'undefined' ? 'http://localhost/' : window.location.href
}

/** L'adresse ferait-elle appeler un autre hôte que l'application ? */
export function isRemoteUrl(url: string | null | undefined, base: string = here()): boolean {
  const text = (url ?? '').trim()
  if (!text) return false
  let parsed: URL
  try {
    parsed = new URL(text, base)
  } catch {
    // Une adresse illisible n'est chargée par aucun navigateur.
    return false
  }
  if (parsed.protocol === 'data:' || parsed.protocol === 'blob:') return false
  return parsed.origin !== new URL(base).origin
}

/** Les adresses d'un `srcset` (`a.png 1x, b.png 2x`). */
function srcsetUrls(value: string | null): string[] {
  return (value ?? '')
    .split(',')
    .map((part) => part.trim().split(/\s+/)[0])
    .filter(Boolean)
}

const MEDIA = new Set(['img', 'video', 'audio', 'image', 'input'])

/** Les adresses qu'un élément de média ferait charger, sources enfants comprises. */
function mediaUrls(element: Element): string[] {
  const tag = element.localName.toLowerCase()
  if (tag === 'input' && element.getAttribute('type')?.toLowerCase() !== 'image') return []
  const urls = [
    element.getAttribute('src'),
    element.getAttribute('poster'),
    element.getAttribute('href'),
    element.getAttributeNS(XLINK_NS, 'href'),
    element.getAttribute('xlink:href'),
    ...srcsetUrls(element.getAttribute('srcset')),
  ]
  for (const child of Array.from(element.querySelectorAll('source, track'))) {
    urls.push(child.getAttribute('src'), ...srcsetUrls(child.getAttribute('srcset')))
  }
  return urls.filter((url): url is string => !!url && url.trim() !== '')
}

/** L'adresse distante d'un élément de média, ou `null` s'il ne charge rien d'ailleurs. */
export function remoteMediaUrl(element: Element, base: string = here()): string | null {
  if (!MEDIA.has(element.localName.toLowerCase())) return null
  return mediaUrls(element).find((url) => isRemoteUrl(url, base)) ?? null
}

/** Le lien qui remplace un média distant : il s'ouvre à part, sans donner la main sur
 *  Ossie. Une adresse qui n'est pas http(s) reste du texte, jamais un lien actif. */
export function remoteLink(doc: Document, url: string, label: string, svg = false): Element {
  const text = label.trim() || url
  const linkable = /^https?:$/i.test(safeProtocol(url))
  if (svg) {
    const out = doc.createElementNS(SVG_NS, linkable ? 'a' : 'text')
    if (linkable) {
      out.setAttribute('href', url)
      out.setAttribute('target', '_blank')
      out.setAttribute('rel', 'noopener noreferrer')
      const inner = doc.createElementNS(SVG_NS, 'text')
      inner.textContent = text
      out.append(inner)
    } else {
      out.textContent = text
    }
    out.setAttribute('class', 'remote-media')
    return out
  }
  const out = doc.createElement(linkable ? 'a' : 'span')
  if (linkable) {
    out.setAttribute('href', url)
    out.setAttribute('target', '_blank')
    out.setAttribute('rel', 'noopener noreferrer')
  }
  out.className = 'remote-media'
  out.textContent = text
  return out
}

function safeProtocol(url: string): string {
  try {
    return new URL(url, here()).protocol
  } catch {
    return ''
  }
}

function labelOf(element: Element, url: string): string {
  return element.getAttribute('alt') || element.getAttribute('title') || element.getAttribute('aria-label') || url
}

/** Remplace l'élément par le lien vers son adresse distante ; `false` s'il est local. */
export function replaceIfRemote(element: Element, base: string = here()): boolean {
  const url = remoteMediaUrl(element, base)
  if (url === null) return false
  const svg = element.namespaceURI === SVG_NS
  const link = remoteLink(element.ownerDocument, url, labelOf(element, url), svg)
  if (svg) {
    // Un `<image>` du dessin : le lien prend sa place, à sa position.
    const text = link.localName === 'a' ? link.firstElementChild : link
    const x = Number(element.getAttribute('x') ?? 0)
    const y = Number(element.getAttribute('y') ?? 0)
    const height = Number(element.getAttribute('height') ?? 0)
    text?.setAttribute('x', String(x))
    text?.setAttribute('y', String(y + (height > 0 ? height / 2 : 0)))
  }
  element.replaceWith(link)
  return true
}

/** Remplace chaque média distant d'un arbre par un lien ; rend le nombre remplacé. */
export function replaceRemoteMedia(root: Element | Document | DocumentFragment, base: string = here()): number {
  let count = 0
  // Une `<source>` distante d'une `<picture>` : retirée (l'`<img>` de la `<picture>` reste
  // jugée pour elle-même).
  for (const source of Array.from(root.querySelectorAll('picture > source'))) {
    if (srcsetUrls(source.getAttribute('srcset')).some((url) => isRemoteUrl(url, base)) || isRemoteUrl(source.getAttribute('src'), base)) {
      source.remove()
    }
  }
  for (const element of Array.from(root.querySelectorAll('img, video, audio, image, input'))) {
    // Un média déjà parti avec son parent remplacé (une `<img>` dans une `<video>`) est sauté.
    if (root.contains(element) && replaceIfRemote(element, base)) count += 1
  }
  return count
}

/** Le même balisage (SVG ou HTML), sans média distant. Lu dans un document inerte : rien
 *  n'y est chargé. */
export function withoutRemoteMedia(markup: string, type: 'image/svg+xml' | 'text/html', base: string = here()): string {
  const doc = new DOMParser().parseFromString(markup, type)
  if (type === 'text/html') {
    if (replaceRemoteMedia(doc.body, base) === 0) return markup
    return doc.body.innerHTML
  }
  const root = doc.documentElement
  if (root.localName === 'parsererror' || replaceRemoteMedia(root, base) === 0) return markup
  return new XMLSerializer().serializeToString(root)
}

const guarded = new WeakSet<object>()

/** Pose la règle sur une instance de DOMPurify : un média distant d'un texte nettoyé est
 *  remplacé par un lien avant d'être inséré dans la page. Sans effet si déjà posée.
 *  L'instance par défaut est celle de Mermaid et de Swagger UI. */
export function guardSanitizer(purify: DOMPurify): void {
  if (guarded.has(purify)) return
  guarded.add(purify)
  purify.addHook('afterSanitizeAttributes', (node) => {
    if (node.nodeType === 1) replaceIfRemote(node as Element)
  })
}

/** Un HTML dont chaque adresse de média distant est remplacée par une adresse locale vide
 *  et unique (`data:,…`), avec de quoi retrouver l'adresse d'origine. Pour un analyseur qui
 *  lit le HTML dans un élément de la page (BlockNote) : le navigateur y chargerait l'image
 *  avant même son affichage. */
export function placeholdRemoteMedia(html: string, base: string = here()): { html: string; originals: Map<string, string> } {
  const originals = new Map<string, string>()
  const body = new DOMParser().parseFromString(html, 'text/html').body
  const swap = (element: Element, attribute: string) => {
    const value = element.getAttribute(attribute)
    if (!isRemoteUrl(value, base)) return
    const token = `data:,ossie-remote-${originals.size}`
    originals.set(token, (value ?? '').trim())
    element.setAttribute(attribute, token)
  }
  for (const element of Array.from(body.querySelectorAll('img, video, audio, source, track, input'))) {
    swap(element, 'src')
    swap(element, 'poster')
    if (srcsetUrls(element.getAttribute('srcset')).some((url) => isRemoteUrl(url, base))) element.removeAttribute('srcset')
  }
  return originals.size === 0 ? { html, originals } : { html: body.innerHTML, originals }
}
