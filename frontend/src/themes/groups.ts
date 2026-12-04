import type { ThemeDetail, ThemeElement, ThemeLocalDocument } from '../apiClient'
import { asciiLower } from '../slug'
import { THEME_ELEMENT_TYPES, isThemeElementType } from './paths'

// Les répertoires de l'écran d'un thème (ticket eae7f3df) : ses éléments rangés par type,
// dans l'ordre du format. Les documents locaux au thème se rangent avec les documents
// référencés, dans « Documents » ; une référence dont le type n'est pas connu (écrite à
// la main) va dans un répertoire à part, qui n'existe que s'il le faut.

/** Le répertoire des références dont le type n'est pas connu. */
export const OTHER_TYPE = 'autre'

export type ThemeRow =
  | { kind: 'element'; key: string; title: string; element: ThemeElement }
  | { kind: 'local'; key: string; title: string; document: ThemeLocalDocument }

export interface ThemeGroup {
  /** Un type d'élément, ou `OTHER_TYPE`. */
  type: string
  rows: ThemeRow[]
}

/** La clé d'une ligne : une référence et un document local ne se confondent pas. */
export function elementKey(element: { type: string; id: string }): string {
  return `ref:${element.type}:${element.id}`
}

export function localKey(document: { slug: string }): string {
  return `local:${document.slug}`
}

function elementRow(element: ThemeElement): ThemeRow {
  // Une référence cassée, ou qu'on ne peut pas lire, n'a pas de titre : son identité en tient lieu.
  return { kind: 'element', key: elementKey(element), title: element.title || element.id, element }
}

function localRow(document: ThemeLocalDocument): ThemeRow {
  return { kind: 'local', key: localKey(document), title: document.title || document.slug, document }
}

/** Tous les mots cherchés se lisent dans le titre, l'identité ou le nom du type de
 *  l'objet — sans casse ni accents. */
export function rowMatches(row: ThemeRow, text: string): boolean {
  const words = asciiLower(text).split(/\s+/).filter(Boolean)
  if (words.length === 0) return true
  const read =
    row.kind === 'element'
      ? [row.title, row.element.id, row.element.object_type_title ?? '']
      : [row.title, row.document.slug]
  const haystack = asciiLower(read.join(' '))
  return words.every((word) => haystack.includes(word))
}

function byTitle(a: ThemeRow, b: ThemeRow): number {
  return a.title.localeCompare(b.title, undefined, { sensitivity: 'base' }) || a.key.localeCompare(b.key)
}

/** Les répertoires qui ont quelque chose à montrer, dans l'ordre du format ; `text` : le
 *  filtre de l'écran. */
export function themeGroups(theme: Pick<ThemeDetail, 'elements' | 'documents'>, text = ''): ThemeGroup[] {
  const rows = new Map<string, ThemeRow[]>()
  const put = (type: string, row: ThemeRow) => {
    if (!rowMatches(row, text)) return
    rows.set(type, [...(rows.get(type) ?? []), row])
  }
  for (const element of theme.elements) put(isThemeElementType(element.type) ? element.type : OTHER_TYPE, elementRow(element))
  for (const document of theme.documents) put('documentation', localRow(document))
  return [...THEME_ELEMENT_TYPES, OTHER_TYPE]
    .filter((type) => rows.has(type))
    .map((type) => ({ type, rows: [...rows.get(type)!].sort(byTitle) }))
}

/** Ce que le thème contient : ses références et ses documents locaux. */
export function themeSize(theme: Pick<ThemeDetail, 'elements' | 'documents'>): number {
  return theme.elements.length + theme.documents.length
}
