// Un collage HTML dans une description Markdown (Gael, 18/12/2026 : « J'ai collé une mise en
// page html dans la description markdown. il faudrait le convertir à la volée »). Le texte
// arrive de deux façons : en HTML par le presse-papiers (une page web, un traitement de texte),
// ou en texte brut qui porte des balises (une note Mermaid et ses `<br/>`). Les deux passent ici
// et deviennent du Markdown ; un texte sans balise reste tel quel.
//
// Le HTML est lu par le navigateur (`DOMParser`, qui n'exécute rien) puis parcouru : aucune
// balise n'est recopiée, seul le texte et sa forme passent. Ce qui n'a pas d'équivalent
// (tableau, couleur, police) garde son texte, sans la mise en forme.

/** Une balise HTML connue dans un texte brut : seule une vraie balise déclenche la conversion,
 * pas un « a < b » ni un « <nom> » écrit à la main. */
const TAG = /<\/?(?:br|p|div|span|b|strong|i|em|u|code|pre|a|ul|ol|li|h[1-6]|blockquote|hr|table|tr|td|th|font)\b[^>]*>/i

export function looksLikeHtml(text: string): boolean {
  return TAG.test(text)
}

// `lines` : un texte brut à balises, dont les vrais retours à la ligne comptent (une note
// écrite sur plusieurs lignes), à l'inverse du source d'une page HTML.
type Ctx = { list: ('ul' | 'ol')[]; counters: number[]; pre: boolean; lines: boolean }

function inline(node: Node, ctx: Ctx): string {
  return Array.from(node.childNodes)
    .map((child) => convert(child, ctx))
    .join('')
}

function wrap(mark: string, text: string): string {
  // Le gras ou l'italique d'un texte vide, ou fait d'espaces, n'écrirait que des astérisques.
  const trimmed = text.trim()
  if (!trimmed) return text
  const before = text.slice(0, text.indexOf(trimmed))
  const after = text.slice(text.indexOf(trimmed) + trimmed.length)
  return `${before}${mark}${trimmed}${mark}${after}`
}

function block(text: string): string {
  return `\n\n${text.trim()}\n\n`
}

function convert(node: Node, ctx: Ctx): string {
  if (node.nodeType === Node.TEXT_NODE) {
    const text = node.textContent ?? ''
    // Hors d'un bloc de code, les retours à la ligne du source HTML ne sont pas des retours.
    if (ctx.pre) return text
    return ctx.lines ? text.replace(/[ \t]+/g, ' ') : text.replace(/\s+/g, ' ')
  }
  if (node.nodeType !== Node.ELEMENT_NODE) return ''
  const el = node as Element
  const tag = el.tagName.toLowerCase()
  switch (tag) {
    case 'br':
      return '\n'
    case 'script':
    case 'style':
    case 'head':
    case 'title':
      return ''
    case 'b':
    case 'strong':
      return wrap('**', inline(el, ctx))
    case 'i':
    case 'em':
      return wrap('*', inline(el, ctx))
    case 'code':
      return ctx.pre ? inline(el, ctx) : `\`${inline(el, ctx)}\``
    case 'pre':
      return `\n\n\`\`\`\n${inline(el, { ...ctx, pre: true }).replace(/\n+$/, '')}\n\`\`\`\n\n`
    case 'a': {
      const text = inline(el, ctx)
      const href = el.getAttribute('href') ?? ''
      // Seuls les liens web et les ancres : un `javascript:` n'a rien à faire dans le Markdown.
      return /^(https?:|mailto:|#|\/)/i.test(href) && text.trim() ? `[${text.trim()}](${href})` : text
    }
    case 'h1':
    case 'h2':
    case 'h3':
    case 'h4':
    case 'h5':
    case 'h6':
      return block(`${'#'.repeat(Number(tag[1]))} ${inline(el, ctx).trim()}`)
    case 'p':
    case 'div':
      return block(inline(el, ctx))
    case 'blockquote':
      return block(
        inline(el, ctx)
          .trim()
          .split('\n')
          .map((line) => `> ${line}`)
          .join('\n'),
      )
    case 'hr':
      return block('---')
    case 'ul':
    case 'ol': {
      const inner = { ...ctx, list: [...ctx.list, tag], counters: [...ctx.counters, 0] } as Ctx
      return `\n${inline(el, inner)}\n`
    }
    case 'li': {
      const depth = Math.max(ctx.list.length - 1, 0)
      const kind = ctx.list.at(-1) ?? 'ul'
      if (kind === 'ol') ctx.counters[ctx.counters.length - 1] += 1
      const marker = kind === 'ol' ? `${ctx.counters.at(-1)}.` : '-'
      const text = inline(el, ctx).trim().replace(/\n{2,}/g, '\n')
      return `\n${'  '.repeat(depth)}${marker} ${text}`
    }
    case 'tr':
      return `\n${inline(el, ctx).trim()}`
    case 'td':
    case 'th':
      return `${inline(el, ctx).trim()} `
    default:
      return inline(el, ctx)
  }
}

/** Le Markdown d'un fragment HTML : titres, paragraphes, retours à la ligne, gras, italique,
 * code, liens, listes, citations. Les lignes vides en trop sont réduites à une. */
export function htmlToMarkdown(html: string, { keepLines = false }: { keepLines?: boolean } = {}): string {
  const doc = new DOMParser().parseFromString(html, 'text/html')
  const out = convert(doc.body, { list: [], counters: [], pre: false, lines: keepLines })
  return out
    .replace(/[ \t]+\n/g, '\n')
    .replace(/\n{3,}/g, '\n\n')
    .trim()
}

// Les balises d'une simple mise en couleur : un éditeur de code met chaque ligne dans une
// `<div>` (ou tout le texte dans un `<pre>`), et les mots dans des `<span>` colorés. Aucune
// ne porte de mise en page (titre, gras, liste, lien) : le texte brut dit tout (ticket E11).
const COLORING_TAGS = new Set(['div', 'span', 'br', 'pre', 'code', 'font', 'meta', 'style'])

/** Vrai quand le HTML du presse-papiers ne fait que colorer le texte brut, ligne par ligne :
 * seulement des balises de mise en couleur, et le même texte que le texte brut (espaces mis
 * à part). Une vraie mise en page, ou un texte différent, garde la conversion. */
function isColoringOf(html: string, text: string): boolean {
  if (!text) return false
  const body = new DOMParser().parseFromString(html, 'text/html').body
  if (Array.from(body.querySelectorAll('*')).some((el) => !COLORING_TAGS.has(el.tagName.toLowerCase()))) return false
  const bare = (value: string) => value.replace(/\s+/g, '')
  const shown = Array.from(body.childNodes)
    .map((node) => (node.nodeName.toLowerCase() === 'style' ? '' : (node.textContent ?? '')))
    .join('')
  return bare(shown) === bare(text)
}

/** Le texte à coller dans un champ Markdown : le HTML du presse-papiers converti, ou le texte
 * brut converti s'il porte des balises ; le texte brut tel quel quand le HTML n'est que sa mise
 * en couleur (un éditeur de code) ; null quand rien n'est à convertir (le collage ordinaire du
 * navigateur se fait). */
export function markdownFromClipboard(data: Pick<DataTransfer, 'getData'>): string | null {
  const html = data.getData('text/html')
  const text = data.getData('text/plain')
  if (html && looksLikeHtml(html)) return isColoringOf(html, text) ? text : htmlToMarkdown(html)
  if (text && looksLikeHtml(text)) return htmlToMarkdown(text, { keepLines: true })
  return null
}

/** Le collage dans une zone de texte Markdown (textarea) : remplace la sélection par le Markdown converti
 * et rend la nouvelle valeur ; ne fait rien (collage ordinaire) sans HTML à convertir. */
export function pasteMarkdown(
  event: { clipboardData: Pick<DataTransfer, 'getData'>; currentTarget: HTMLTextAreaElement; preventDefault: () => void },
  onValue: (value: string) => void,
): void {
  const converted = markdownFromClipboard(event.clipboardData)
  if (converted === null) return
  event.preventDefault()
  const area = event.currentTarget
  const start = area.selectionStart ?? area.value.length
  const end = area.selectionEnd ?? start
  const next = area.value.slice(0, start) + converted + area.value.slice(end)
  onValue(next)
  // Le curseur après le texte collé, une fois la valeur rendue par React.
  const caret = start + converted.length
  requestAnimationFrame(() => area.setSelectionRange(caret, caret))
}
