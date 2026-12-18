// La requête JSON d'un import « API REST » (ticket cca4fc61, epic « Imports par API ») et
// son équivalent curl. Gael : « En dessous apparaît un JSON de requêtage […] et
// l'équivalent d'appel REST, un curl. » La vérification reprend celle du serveur
// (`backend/src/ossie_studio/imports/rest_request.py`) pour désactiver « Tester » et
// dire l'erreur sous le champ avant tout envoi ; le serveur reste juge. Le curl est
// calculé ici, à chaque frappe ; le secret n'y est jamais écrit (`***`) : l'écran ne le
// connaît pas, et l'appel part toujours du serveur.
//
// Depuis le ticket 06e4a2f2, la requête porte un **chemin** (`path`) sous l'adresse de base
// de la connexion d'API de l'espace que cite l'import, jamais une adresse complète.

import type { AuthDraft } from './apiAuth'
import { checkPath, joinBase, splitLegacyUrl } from './apiTarget'
import type { PathProblem } from './apiTarget'

export const REST_METHODS = ['GET', 'POST', 'PUT', 'PATCH', 'DELETE', 'HEAD', 'OPTIONS']
export const REST_DEFAULT_TIMEOUT_MS = 30_000
export const REST_MAX_TIMEOUT_MS = 120_000
const KEYS = ['method', 'path', 'query', 'headers', 'body', 'options']
const OPTIONS = ['timeout_ms']
const AUTH_HEADERS = ['authorization', 'proxy-authorization']
// Nom d'en-tête HTTP (RFC 9110, « token »).
const HEADER_NAME = /^[!#$%&'*+.^_`|~0-9A-Za-z-]+$/
/** Ce que le curl montre à la place du secret. */
export const SECRET_MASK = '***'

export type RestPair = [string, string]

export interface RestRequest {
  method: string
  /** Le chemin sous l'adresse de base de la connexion ; vide : l'adresse de base même. */
  path: string
  query: RestPair[]
  headers: RestPair[]
  /** undefined ou null : pas de corps ; un texte : tel quel ; autre : envoyé en JSON. */
  body: unknown
  timeout_ms: number
}

/** Pourquoi la requête ne convient pas : `code` est celui du serveur (`errors.<code>`),
 * `field` le champ en cause ; `detail` : le message de l'analyseur JSON. */
export interface RestRequestProblem {
  code: 'json_syntax' | 'import_rest_request_invalid' | 'import_rest_authorization_header' | PathProblem
  field: string
  detail?: string
}

export type RestParse =
  | { ok: true; request: RestRequest; data: Record<string, unknown> }
  | { ok: false; problem: RestRequestProblem }

class Invalid extends Error {
  constructor(readonly problem: RestRequestProblem) {
    super(problem.code)
  }
}

const invalid = (field: string) => new Invalid({ code: 'import_rest_request_invalid', field })

function isObject(value: unknown): value is Record<string, unknown> {
  return typeof value === 'object' && value !== null && !Array.isArray(value)
}

function scalar(value: unknown, field: string): string {
  if (typeof value === 'boolean') return value ? 'true' : 'false'
  if (typeof value === 'string' || typeof value === 'number') return String(value)
  throw invalid(field)
}

/** Des paires `[nom, valeur]`, ou un objet `{nom: valeur}`. */
function pairs(value: unknown, field: string): RestPair[] {
  if (value === undefined || value === null) return []
  if (isObject(value)) return Object.entries(value).map(([k, v]) => [k, scalar(v, `${field}.${k}`)])
  if (!Array.isArray(value)) throw invalid(field)
  return value.map((pair, rank) => {
    if (!Array.isArray(pair) || pair.length !== 2 || typeof pair[0] !== 'string') throw invalid(`${field}[${rank}]`)
    return [pair[0], scalar(pair[1], `${field}[${rank}]`)]
  })
}

export function isHttpUrl(url: string): boolean {
  try {
    const parsed = new URL(url)
    return (parsed.protocol === 'http:' || parsed.protocol === 'https:') && parsed.hostname !== ''
  } catch {
    return false
  }
}

/** Lit et vérifie la requête JSON, comme le serveur. */
export function parseRestRequest(text: string): RestParse {
  let data: unknown
  try {
    data = JSON.parse(text)
  } catch (error) {
    return { ok: false, problem: { code: 'json_syntax', field: '', detail: error instanceof Error ? error.message : '' } }
  }
  try {
    return { ok: true, request: check(data), data: data as Record<string, unknown> }
  } catch (error) {
    if (error instanceof Invalid) return { ok: false, problem: error.problem }
    throw error
  }
}

function check(data: unknown): RestRequest {
  if (!isObject(data)) throw invalid('')
  const unknown = Object.keys(data).filter((k) => !KEYS.includes(k)).sort()
  if (unknown.length > 0) throw invalid(unknown[0])
  const method = data.method ?? 'GET'
  if (typeof method !== 'string' || !REST_METHODS.includes(method.toUpperCase())) throw invalid('method')
  const path = data.path ?? ''
  if (typeof path !== 'string') throw new Invalid({ code: 'import_api_path_invalid', field: 'path' })
  const pathProblem = checkPath(path)
  if (pathProblem !== null) throw new Invalid({ code: pathProblem, field: 'path' })
  const query = pairs(data.query, 'query')
  if (query.some(([name]) => !name)) throw invalid('query')
  const headers = pairs(data.headers, 'headers')
  headers.forEach(([name, value], rank) => {
    if (!HEADER_NAME.test(name) || /[\r\n]/.test(value)) throw invalid(`headers[${rank}]`)
    if (AUTH_HEADERS.includes(name.toLowerCase()))
      throw new Invalid({ code: 'import_rest_authorization_header', field: name })
  })
  const options = data.options ?? {}
  if (!isObject(options)) throw invalid('options')
  const other = Object.keys(options).filter((k) => !OPTIONS.includes(k)).sort()
  if (other.length > 0) throw invalid(`options.${other[0]}`)
  const timeout = options.timeout_ms ?? REST_DEFAULT_TIMEOUT_MS
  if (typeof timeout !== 'number' || !Number.isInteger(timeout) || timeout <= 0 || timeout > REST_MAX_TIMEOUT_MS)
    throw invalid('options.timeout_ms')
  return { method: method.toUpperCase(), path, query, headers, body: data.body, timeout_ms: timeout }
}

/** Un argument du shell entre apostrophes (une apostrophe s'écrit '\''). */
export function shellQuote(text: string): string {
  return `'${text.replace(/'/g, `'\\''`)}'`
}

/** L'adresse appelée : l'adresse de base de la connexion suivie du chemin, les paramètres
 * `query` ajoutés, comme le fait le serveur. */
export function requestUrl(request: RestRequest, base: string): string {
  const url = joinBase(base, request.path)
  if (request.query.length === 0) return url
  return `${url}?${new URLSearchParams(request.query).toString()}`
}

/** L'authentification que porte la connexion choisie : Bearer, Basic, clé d'API, client
 * OAuth2 (ticket 9f2bbf44), ou un mode que l'écran ne connaît pas (`other`) ; null sans
 * authentification. */
export type ApiAuthKind = 'bearer' | 'basic' | 'apikey' | 'oauth2'
export type RestAuth = ApiAuthKind | 'other' | null

/** Le paramètre d'une clé d'API ajouté à l'adresse, valeur `***`, sauf s'il y est déjà
 * (le serveur ne l'écrase pas : urban-http, emplacement « query »). */
function withKeyParam(url: string, name: string): string {
  let present = false
  try {
    present = new URL(url).searchParams.has(name)
  } catch {
    present = false
  }
  if (present) return url
  return `${url}${url.includes('?') ? '&' : '?'}${encodeURIComponent(name)}=${SECRET_MASK}`
}

/** L'équivalent curl de la requête sous l'adresse de base `base` de la connexion, le
 * secret écrit `***`. `settings` : les réglages non secrets de l'authentification de la
 * connexion (ticket 9f2bbf44) : une clé d'API va dans l'en-tête ou le paramètre nommé
 * (`-H 'X-API-Key: ***'`, `?api_key=***`) ; un client OAuth2 donne
 * `Authorization: Bearer ***` (le jeton, obtenu par le serveur : `authNote`). */
export function restCurl(request: RestRequest, base: string, auth: RestAuth, settings?: AuthDraft): string {
  // La première ligne : la méthode (GET par défaut) et l'adresse.
  const verb = request.method === 'HEAD' ? ' --head' : request.method === 'GET' ? '' : ` -X ${request.method}`
  const keyName = auth === 'apikey' && settings ? settings.name.trim() : ''
  const inQuery = settings?.location === 'query'
  let url = requestUrl(request, base)
  if (keyName && inQuery) url = withKeyParam(url, keyName)
  const parts = [`curl${verb} ${shellQuote(url)}`]
  const headers = [...request.headers]
  let body: string | null = null
  if (request.body !== undefined && request.body !== null) {
    if (typeof request.body === 'string') body = request.body
    else {
      body = JSON.stringify(request.body)
      if (!headers.some(([name]) => name.toLowerCase() === 'content-type')) headers.push(['Content-Type', 'application/json'])
    }
  }
  // Un en-tête de clé d'API déjà écrit dans la requête n'est pas doublé (règle d'urban-http).
  const keyHeader =
    keyName && !inQuery && !headers.some(([name]) => name.toLowerCase() === keyName.toLowerCase())
  for (const [name, value] of headers) parts.push(`-H ${shellQuote(`${name}: ${value}`)}`)
  if (auth === 'bearer' || auth === 'oauth2') parts.push(`-H ${shellQuote(`Authorization: Bearer ${SECRET_MASK}`)}`)
  else if (auth === 'basic') parts.push(`-H ${shellQuote(`Authorization: Basic ${SECRET_MASK}`)}`)
  else if (keyHeader) parts.push(`-H ${shellQuote(`${keyName}: ${SECRET_MASK}`)}`)
  else if (auth === 'other') parts.push(`-H ${shellQuote(`Authorization: ${SECRET_MASK}`)}`)
  if (body !== null) parts.push(`--data-raw ${shellQuote(body)}`)
  // Pas de --location : le serveur ne suit pas les redirections.
  parts.push(`--max-time ${Math.ceil(request.timeout_ms / 1000)}`)
  return parts.join(' \\\n  ')
}

/** La requête affichée par défaut d'un import sans requête : à compléter. */
export function emptyRestRequest(): string {
  return JSON.stringify(
    {
      method: 'GET',
      path: '/',
      query: [],
      headers: [['Accept', 'application/json']],
      options: { timeout_ms: REST_DEFAULT_TIMEOUT_MS },
    },
    null,
    2,
  )
}

/** La requête d'une déclaration de l'ancien format (adresse complète `url`, ticket
 * 06e4a2f2), récrite avec le chemin de l'adresse et ses paramètres rangés dans `query`,
 * pour être enregistrée avec une connexion d'API de l'espace ; null au nouveau format. */
export function legacyRestRequest(request: Record<string, unknown>): Record<string, unknown> | null {
  if (typeof request.url !== 'string') return null
  const { url, ...rest } = request
  const split = splitLegacyUrl(url)
  if (!split) return null
  let saved: RestPair[] = []
  try {
    saved = pairs(rest.query, 'query')
  } catch {
    saved = []
  }
  const ordered: Record<string, unknown> = { method: rest.method ?? 'GET', path: split.path }
  for (const [key, value] of Object.entries(rest)) if (key !== 'method') ordered[key] = value
  ordered.query = [...split.query, ...saved]
  return ordered
}
