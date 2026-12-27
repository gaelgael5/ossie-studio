import type { ReactNode } from 'react'
import { useTranslation } from 'react-i18next'
import { Link } from 'react-router'

// Rendu Markdown SÛR pour les documents d'un dépôt (couche raw) : il produit
// directement des éléments React, sans jamais injecter de HTML. Une balise ou
// un script écrit dans le document s'affiche comme du texte ; seuls les liens
// http(s) et mailto sont suivis ; les images et liens relatifs (non copiés dans
// raw/docs/) apparaissent comme « ressource non copiée ». Volontairement
// minimal (titres, paragraphes, listes, citations, code, emphase, liens) :
// pas de dépendance à ajouter, et rien d'exécutable par construction.

const SAFE_LINK = /^(https?:\/\/|mailto:)/i

function escapeRegExp(text: string): string {
  return text.replace(/[.*+?^${}()|[\]\\]/g, '\\$&')
}

/** Surligne `term` (insensible à la casse) dans un texte brut. */
function highlight(text: string, term: string, keyBase: string): ReactNode[] {
  if (!term) return [text]
  const parts = text.split(new RegExp(`(${escapeRegExp(term)})`, 'gi'))
  return parts.map((part, i) =>
    part.toLowerCase() === term.toLowerCase() ? <mark key={`${keyBase}-m${i}`}>{part}</mark> : part,
  )
}

// Un nom technique (`ligne_de_commande`, `_id`, `*_id`) garde ses tirets bas et ses étoiles :
// comme en CommonMark, un tiret bas collé à une lettre des deux côtés n'ouvre ni ne ferme un
// italique, et un italique ne finit pas par un blanc. Le dernier groupe prend chaque mot en
// entier pour qu'aucun italique ne commence au milieu ; il remplace un regard en arrière
// (`(?<!…)`), que tous les navigateurs ne lisent pas, et garde une lecture en un seul passage
// sur un mot interminable. `__x__` reste du texte : en faire un gras viderait `__init__`.
const INLINE =
  /(`[^`]+`)|(!\[[^\]]*\]\([^)]*\))|(\[[^\]]+\]\([^)]*\))|(\*\*[^*]+\*\*)|(\*[^*\s](?:[^*\s]|\s(?!\*))*\*|_(?=[^_\s])(?:[\p{L}\p{N}\p{M}](?:_+(?=[\p{L}\p{N}]))?|[^\p{L}\p{N}\p{M}_\s]|\s(?!_))+_(?![\p{L}\p{N}_]))|((?:__|[\p{L}\p{N}])[\p{L}\p{N}\p{M}_]*)/gu

/** Un lien vers une page de l'application elle-même (chemin `/…` ou même origine) : le
 * chemin à ouvrir dans l'IHM, sinon null. */
function appPath(href: string): string | null {
  if (href.startsWith('/') && !href.startsWith('//')) return href
  const origin = typeof window === 'undefined' ? '' : window.location.origin
  return origin && href.startsWith(`${origin}/`) ? href.slice(origin.length) : null
}

function inline(text: string, term: string, notCopied: string, keyBase: string, appLinks = false): ReactNode[] {
  const out: ReactNode[] = []
  let last = 0
  let i = 0
  for (const match of text.matchAll(INLINE)) {
    // Un mot ordinaire : il reste dans le texte courant, d'un seul tenant pour le surlignage.
    if (match[6]) continue
    const start = match.index ?? 0
    if (start > last) out.push(...highlight(text.slice(last, start), term, `${keyBase}-t${i}`))
    const token = match[0]
    const key = `${keyBase}-i${i}`
    if (match[1]) {
      out.push(<code key={key}>{highlight(token.slice(1, -1), term, key)}</code>)
    } else if (match[2]) {
      out.push(
        <span key={key} className="md-missing">
          {notCopied}
        </span>,
      )
    } else if (match[3]) {
      const label = token.slice(1, token.indexOf(']('))
      const href =
        token
          .slice(token.indexOf('](') + 2, -1)
          .trim()
          .split(/\s+/)[0] ?? ''
      // Réponse d'un compagnon (`appLinks`) : un lien vers une page de l'application s'y
      // ouvre sur place, le volet restant ouvert (get_document_url, 08/12/2026).
      const inApp = appLinks ? appPath(href) : null
      out.push(
        inApp !== null ? (
          <Link key={key} to={inApp}>
            {highlight(label, term, key)}
          </Link>
        ) : SAFE_LINK.test(href) ? (
          <a key={key} href={href} target="_blank" rel="noreferrer noopener">
            {highlight(label, term, key)}
          </a>
        ) : (
          <span key={key} title={notCopied}>
            {highlight(label, term, key)} <span className="md-missing">{notCopied}</span>
          </span>
        ),
      )
    } else if (match[4]) {
      out.push(<strong key={key}>{highlight(token.slice(2, -2), term, key)}</strong>)
    } else {
      out.push(<em key={key}>{highlight(token.slice(1, -1), term, key)}</em>)
    }
    last = start + token.length
    i += 1
  }
  if (last < text.length) out.push(...highlight(text.slice(last), term, `${keyBase}-end`))
  return out
}

/** Sections (titres) sous lesquelles `term` apparaît dans le document. */
export function sectionsMentioning(markdown: string, term: string): string[] {
  if (!term) return []
  const needle = term.toLowerCase()
  const found: string[] = []
  let current = ''
  for (const line of markdown.split('\n')) {
    const heading = /^#{1,6}\s+(.+?)\s*#*\s*$/.exec(line)
    if (heading) {
      current = heading[1]
      if (current.toLowerCase().includes(needle) && !found.includes(current)) found.push(current)
    } else if (line.toLowerCase().includes(needle)) {
      const label = current || '—'
      if (!found.includes(label)) found.push(label)
    }
  }
  return found
}

export function SafeMarkdown({
  markdown,
  highlightTerm = '',
  appLinks = false,
}: {
  markdown: string
  highlightTerm?: string
  /** Les liens vers l'application s'ouvrent sur place (rendu dans un routeur). */
  appLinks?: boolean
}) {
  const { t } = useTranslation()
  const notCopied = t('mdNotCopied')
  const lines = markdown.replace(/\r\n?/g, '\n').split('\n')
  const blocks: ReactNode[] = []
  let i = 0
  let k = 0
  const key = () => `b${k++}`
  while (i < lines.length) {
    const line = lines[i]
    if (/^\s*```/.test(line)) {
      const body: string[] = []
      i += 1
      while (i < lines.length && !/^\s*```/.test(lines[i])) body.push(lines[i++])
      i += 1
      const kb = key()
      blocks.push(
        <pre key={kb} className="md-code">
          <code>{highlight(body.join('\n'), highlightTerm, kb)}</code>
        </pre>,
      )
      continue
    }
    const heading = /^(#{1,6})\s+(.+?)\s*#*\s*$/.exec(line)
    if (heading) {
      const level = Math.min(6, heading[1].length + 2)
      const Tag = `h${level}` as 'h3'
      const kb = key()
      blocks.push(<Tag key={kb}>{inline(heading[2], highlightTerm, notCopied, kb, appLinks)}</Tag>)
      i += 1
      continue
    }
    if (/^\s*([-*+]|\d+[.)])\s+/.test(line)) {
      const ordered = /^\s*\d+[.)]/.test(line)
      const items: string[] = []
      while (i < lines.length && /^\s*([-*+]|\d+[.)])\s+/.test(lines[i])) {
        items.push(lines[i].replace(/^\s*([-*+]|\d+[.)])\s+/, ''))
        i += 1
      }
      const kb = key()
      const children = items.map((item, j) => (
        <li key={`${kb}-${j}`}>{inline(item, highlightTerm, notCopied, `${kb}-${j}`, appLinks)}</li>
      ))
      blocks.push(ordered ? <ol key={kb}>{children}</ol> : <ul key={kb}>{children}</ul>)
      continue
    }
    if (/^\s*>/.test(line)) {
      const quote: string[] = []
      while (i < lines.length && /^\s*>/.test(lines[i]))
        quote.push(lines[i++].replace(/^\s*>\s?/, ''))
      const kb = key()
      blocks.push(
        <blockquote key={kb}>{inline(quote.join(' '), highlightTerm, notCopied, kb, appLinks)}</blockquote>,
      )
      continue
    }
    if (!line.trim()) {
      i += 1
      continue
    }
    // La ligne courante entre toujours dans le paragraphe (ticket 10e0e82c) : une ligne que
    // la garde ci-dessous prend pour un début de bloc sans qu'aucun bloc l'ait prise
    // (« ## » sans texte, « # » indenté) faisait zéro tour, `i` n'avançait plus et l'onglet
    // gelait. Aligner les seules expressions du titre laisserait revenir le défaut à la
    // prochaine divergence ; on garantit plutôt que chaque tour consomme une ligne.
    const para: string[] = [lines[i++].trim()]
    while (
      i < lines.length &&
      lines[i].trim() &&
      !/^\s*(```|#{1,6}\s|>|[-*+]\s|\d+[.)]\s)/.test(lines[i])
    ) {
      para.push(lines[i++].trim())
    }
    const kb = key()
    blocks.push(<p key={kb}>{inline(para.join(' '), highlightTerm, notCopied, kb, appLinks)}</p>)
  }
  return <div className="md">{blocks}</div>
}
