// Les réglages NON secrets de l'authentification d'un import par API (ticket 9f2bbf44,
// epic « Imports par API ») : nom et emplacement d'une clé d'API ; adresse du jeton,
// portée, audience et envoi de l'identifiant d'un client OAuth2. Ils sont écrits dans la
// déclaration de l'import (`auth`), à côté de la RÉFÉRENCE du secret ; la valeur de la
// clé, l'identifiant et le secret du client restent dans le magasin de secrets. Le
// document reprend la forme qu'écrit le serveur (`backend/src/ossie_studio/imports/
// api_auth.py`, `auth_document`), pour comparer ce qui est affiché à ce qui est enregistré.

import { isHttpUrl } from './restRequest'
import type { RestAuth } from './restRequest'

export type ApiKeyLocation = 'header' | 'query'
export type OAuthClientAuth = 'basic' | 'body'

/** Ce que l'écran tient en attente jusqu'à « Enregistrer ». */
export interface AuthDraft {
  name: string
  location: ApiKeyLocation
  token_url: string
  scope: string
  audience: string
  client_auth: OAuthClientAuth
}

export const EMPTY_AUTH: AuthDraft = {
  name: '',
  location: 'header',
  token_url: '',
  scope: '',
  audience: '',
  client_auth: 'basic',
}

// Nom d'en-tête HTTP (RFC 9110, « token »), comme le serveur.
const HEADER_NAME = /^[!#$%&'*+.^_`|~0-9A-Za-z-]+$/

function text(value: unknown): string {
  return typeof value === 'string' ? value : ''
}

/** Les réglages enregistrés (ou absents), tels que l'écran les montre. */
export function authDraftOf(doc: Record<string, unknown> | null | undefined): AuthDraft {
  const data = doc ?? {}
  return {
    name: text(data.name),
    location: data.location === 'query' ? 'query' : 'header',
    token_url: text(data.token_url),
    scope: text(data.scope),
    audience: text(data.audience),
    client_auth: data.client_auth === 'body' ? 'body' : 'basic',
  }
}

/** Le document qu'enregistre le serveur : l'emplacement suit le nom, l'envoi de
 * l'identifiant suit l'adresse du jeton ; null sans réglage. */
export function authDocument(draft: AuthDraft): Record<string, unknown> | null {
  const out: Record<string, unknown> = {}
  const name = draft.name.trim()
  const tokenUrl = draft.token_url.trim()
  if (name) {
    out.name = name
    out.location = draft.location
  }
  if (tokenUrl) {
    out.token_url = tokenUrl
    if (draft.scope.trim()) out.scope = draft.scope.trim()
    if (draft.audience.trim()) out.audience = draft.audience.trim()
    out.client_auth = draft.client_auth
  }
  return Object.keys(out).length > 0 ? out : null
}

/** Les réglages affichés diffèrent-ils de ceux enregistrés ? */
export function authChanged(draft: AuthDraft, saved: Record<string, unknown> | null | undefined): boolean {
  return JSON.stringify(authDocument(draft)) !== JSON.stringify(authDocument(authDraftOf(saved)))
}

/** Choisir un autre secret : ne garder que les réglages de sa catégorie (une clé d'API ne
 * garde pas l'adresse d'un jeton, un jeton Bearer n'en garde aucun). Catégorie inconnue de
 * l'écran (`other`) : tout est gardé. */
export function authForKind(draft: AuthDraft, kind: RestAuth): AuthDraft {
  if (kind === 'other') return draft
  if (kind === 'apikey') return { ...EMPTY_AUTH, name: draft.name, location: draft.location }
  if (kind === 'oauth2')
    return {
      ...EMPTY_AUTH,
      token_url: draft.token_url,
      scope: draft.scope,
      audience: draft.audience,
      client_auth: draft.client_auth,
    }
  return EMPTY_AUTH
}

export type AuthField = 'name' | 'token_url' | 'scope' | 'audience'

export interface AuthProblem {
  field: AuthField
  /** `required` : la catégorie du secret l'exige ; `invalid` : le serveur le refuserait. */
  code: 'required' | 'invalid'
}

/** Ce qui ne va pas : un champ mal formé (le serveur refuserait l'enregistrement) ; et, si
 * la catégorie du secret est donnée, le réglage qu'elle exige (nom de la clé, adresse du
 * jeton), sans lequel aucun appel ne part. */
export function checkAuth(draft: AuthDraft, kind: RestAuth = null): AuthProblem[] {
  const problems: AuthProblem[] = []
  const name = draft.name.trim()
  const tokenUrl = draft.token_url.trim()
  if (name && (draft.location === 'header' ? !HEADER_NAME.test(name) : /\s/.test(name)))
    problems.push({ field: 'name', code: 'invalid' })
  else if (!name && kind === 'apikey') problems.push({ field: 'name', code: 'required' })
  if (tokenUrl && !isHttpUrl(tokenUrl)) problems.push({ field: 'token_url', code: 'invalid' })
  else if (!tokenUrl && kind === 'oauth2') problems.push({ field: 'token_url', code: 'required' })
  for (const field of ['scope', 'audience'] as const)
    if (hasControl(draft[field])) problems.push({ field, code: 'invalid' })
  return problems
}

/** Un caractère de contrôle (retour à la ligne, tabulation…) : le serveur le refuse. */
function hasControl(value: string): boolean {
  return [...value].some((c) => c.charCodeAt(0) < 32 || c.charCodeAt(0) === 127)
}
