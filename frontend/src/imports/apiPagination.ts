// Le réglage de pagination d'un import par API (ticket 1d19915c, epic « Imports par API »).
// Gael : « gère la pagination dès le début ». Le serveur lit toutes les pages et les
// cumule en une seule réponse (`backend/src/ossie_studio/imports/pagination.py` et
// `api_pages.py`) ; l'écran règle le mode, vérifie le réglage comme le serveur (pour dire
// l'erreur sous le champ et retenir « Tester », l'essai et l'import), et montre le curl de
// la première page. Aucun appel ne part du navigateur.
//
// Décision de Gael du 3 décembre 2026 : le chemin des éléments désigne les enregistrements
// (aperçu, essai, import : un par élément du tableau désigné), avec ou sans pagination. Il
// se règle donc aussi en mode « Aucune » : `{ mode: 'none', items }`, seule clé de ce mode.

import type { RestRequest } from './restRequest'

export type PaginationMode = 'none' | 'page' | 'offset' | 'cursor' | 'link' | 'relay'
export type ApiFormat = 'rest' | 'graphql'

/** Les modes de chaque format : numéro de page, décalage, curseur, en-tête Link pour REST ;
 * connexion Relay pour GraphQL. */
export const PAGINATION_MODES: Record<ApiFormat, PaginationMode[]> = {
  rest: ['none', 'page', 'offset', 'cursor', 'link'],
  graphql: ['none', 'relay'],
}
export const PAGINATION_DEFAULT_MAX_PAGES = 100
export const PAGINATION_MAX_PAGES = 1000
export const PAGINATION_MAX_SIZE = 10_000
const MAX_TEXT = 200
const GRAPHQL_NAME = /^[_A-Za-z][_0-9A-Za-z]*$/

/** Le réglage tel que l'écran le tient : les nombres tels que tapés. */
export interface PaginationDraft {
  mode: PaginationMode
  /** Chemin des éléments : le tableau des enregistrements, cumulé de page en page, réglable
   * dans tous les modes ; vide : la réponse elle-même. */
  items: string
  /** Paramètre du numéro de page, du décalage ou du curseur. */
  param: string
  first: string
  sizeParam: string
  size: string
  /** Chemin du curseur suivant dans la réponse (curseur). */
  cursor: string
  /** Chemin de `pageInfo` dans `data`, et variable qui reçoit `endCursor` (Relay). */
  pageInfo: string
  variable: string
  maxPages: string
}

/** Les champs du réglage, tels que le serveur les nomme (`pagination.<champ>`). */
export type PaginationField =
  | 'mode'
  | 'items'
  | 'param'
  | 'first'
  | 'size_param'
  | 'size'
  | 'cursor'
  | 'page_info'
  | 'variable'
  | 'max_pages'

export const NO_PAGINATION: PaginationDraft = {
  mode: 'none',
  items: '',
  param: '',
  first: '1',
  sizeParam: '',
  size: '',
  cursor: '',
  pageInfo: '',
  variable: 'after',
  maxPages: String(PAGINATION_DEFAULT_MAX_PAGES),
}

function text(value: unknown): string {
  return typeof value === 'string' ? value : typeof value === 'number' ? String(value) : ''
}

/** Le réglage enregistré (`pagination` de la déclaration), tel que l'écran l'affiche ;
 * « Aucune » garde son chemin des éléments. */
export function paginationDraftOf(saved: Record<string, unknown> | null | undefined): PaginationDraft {
  if (!saved || typeof saved.mode !== 'string') return NO_PAGINATION
  if (saved.mode === 'none') return { ...NO_PAGINATION, items: text(saved.items) }
  return {
    mode: saved.mode as PaginationMode,
    items: text(saved.items),
    param: text(saved.param),
    first: saved.first === undefined ? '1' : text(saved.first),
    sizeParam: text(saved.size_param),
    size: text(saved.size),
    cursor: text(saved.cursor),
    pageInfo: text(saved.page_info),
    variable: text(saved.variable) || 'after',
    maxPages: saved.max_pages === undefined ? String(PAGINATION_DEFAULT_MAX_PAGES) : text(saved.max_pages),
  }
}

/** Changer de mode : les valeurs courantes de ce mode sont proposées (`page` et `per_page`,
 * `offset` et `limit`, `cursor`, `after`), ce qui est déjà tapé est gardé. */
export function withMode(draft: PaginationDraft, mode: PaginationMode): PaginationDraft {
  const next = { ...draft, mode }
  if (mode === 'page') return { ...next, param: draft.param || 'page' }
  if (mode === 'offset')
    return { ...next, param: draft.param || 'offset', sizeParam: draft.sizeParam || 'limit', size: draft.size || '50' }
  if (mode === 'cursor') return { ...next, param: draft.param || 'cursor' }
  if (mode === 'relay') return { ...next, variable: draft.variable || 'after' }
  return next
}

function pathSteps(path: string): string[] {
  let rest = path.trim()
  if (rest.startsWith('$')) rest = rest.slice(1).replace(/^\./, '')
  return rest ? rest.split('.') : []
}

function badText(value: string): boolean {
  return value.length > MAX_TEXT || /[\r\n\t]/.test(value)
}

function badPath(value: string, required: boolean): boolean {
  const steps = pathSteps(value)
  return badText(value) || steps.includes('') || (required && steps.length === 0)
}

function integer(value: string, low: number, high: number): number | null {
  if (!/^\d+$/.test(value.trim())) return null
  const n = Number(value.trim())
  return n >= low && n <= high ? n : null
}

/** Les champs à corriger, comme le serveur (`parse_pagination`) ; vide : le réglage est bon. */
export function checkPagination(draft: PaginationDraft, format: ApiFormat): PaginationField[] {
  const out: PaginationField[] = []
  const { mode } = draft
  if (!PAGINATION_MODES[format].includes(mode)) return ['mode']
  // « Aucune » : seul le chemin des éléments compte (facultatif).
  if (mode === 'none') return badPath(draft.items, false) ? ['items'] : out
  if (integer(draft.maxPages, 1, PAGINATION_MAX_PAGES) === null) out.push('max_pages')
  if (badPath(draft.items, mode === 'relay')) out.push('items')
  const needs = (value: string, field: PaginationField) => {
    if (!value.trim() || badText(value)) out.push(field)
  }
  if (mode === 'page') {
    needs(draft.param, 'param')
    if (draft.first !== '0' && draft.first !== '1') out.push('first')
    const sized = draft.size.trim() !== ''
    if (sized && integer(draft.size, 1, PAGINATION_MAX_SIZE) === null) out.push('size')
    if (badText(draft.sizeParam) || (draft.sizeParam.trim() !== '') !== sized) out.push(sized ? 'size_param' : 'size')
  } else if (mode === 'offset') {
    needs(draft.param, 'param')
    needs(draft.sizeParam, 'size_param')
    if (integer(draft.size, 1, PAGINATION_MAX_SIZE) === null) out.push('size')
  } else if (mode === 'cursor') {
    if (badPath(draft.cursor, true)) out.push('cursor')
    needs(draft.param, 'param')
  } else if (mode === 'relay') {
    if (badPath(draft.pageInfo, true)) out.push('page_info')
    if (!GRAPHQL_NAME.test(draft.variable.trim() || 'after')) out.push('variable')
  }
  return [...new Set(out)]
}

/** Le réglage tel que le serveur l'écrit (`pagination_document`) : les seules clés du mode,
 * dans le même ordre ; « Aucune » : le chemin des éléments seul s'il est renseigné, null
 * sinon. Le réglage est supposé vérifié. */
export function paginationDocument(draft: PaginationDraft): Record<string, unknown> | null {
  const { mode } = draft
  if (mode === 'none') return draft.items.trim() ? { mode, items: draft.items.trim() } : null
  const out: Record<string, unknown> = { mode, items: draft.items.trim() }
  if (mode === 'page') {
    out.param = draft.param.trim()
    out.first = Number(draft.first)
    if (draft.sizeParam.trim()) {
      out.size_param = draft.sizeParam.trim()
      out.size = Number(draft.size)
    }
  } else if (mode === 'offset') {
    out.param = draft.param.trim()
    out.size_param = draft.sizeParam.trim()
    out.size = Number(draft.size)
  } else if (mode === 'cursor') {
    out.cursor = draft.cursor.trim()
    out.param = draft.param.trim()
  } else if (mode === 'relay') {
    out.page_info = draft.pageInfo.trim()
    out.variable = draft.variable.trim() || 'after'
  }
  out.max_pages = Number(draft.maxPages)
  return out
}

/** Deux réglages au même effet (le document du serveur). */
export function samePagination(a: Record<string, unknown> | null | undefined, b: Record<string, unknown> | null | undefined): boolean {
  return JSON.stringify(a ?? null) === JSON.stringify(b ?? null)
}

/** Le paramètre `name` à `value` dans les paramètres : à sa place s'il y est, ajouté sinon ;
 * retiré de l'adresse s'il y était écrit (comme `api_pages._with_param`). */
function withParam(request: RestRequest, name: string, value: string): RestRequest {
  let url = request.url
  try {
    const parsed = new URL(url)
    if (parsed.searchParams.has(name)) {
      parsed.searchParams.delete(name)
      url = parsed.toString()
    }
  } catch {
    // Adresse illisible : laissée telle quelle (le serveur la refuserait de toute façon).
  }
  const query: RestRequest['query'] = []
  for (const [n, v] of request.query) {
    if (n !== name) query.push([n, v])
    else if (!query.some(([q]) => q === name)) query.push([n, value])
  }
  if (!query.some(([q]) => q === name)) query.push([name, value])
  return { ...request, url, query }
}

/** La requête de la première page, comme le serveur l'envoie (`api_pages.first_request`) :
 * numéro de page (première valeur) ou décalage (0), et la taille demandée. */
export function firstPageRequest(request: RestRequest, doc: Record<string, unknown> | null): RestRequest {
  if (!doc) return request
  let out = request
  if (doc.mode === 'page') out = withParam(out, String(doc.param), String(doc.first))
  else if (doc.mode === 'offset') out = withParam(out, String(doc.param), '0')
  if ((doc.mode === 'page' || doc.mode === 'offset') && doc.size_param)
    out = withParam(out, String(doc.size_param), String(doc.size))
  return out
}
