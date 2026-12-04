// La requête d'un import « GraphQL » (ticket 28032759, epic « Imports par API ») et son
// équivalent curl. Reprend le format « API REST » (`restRequest.ts`) : l'adresse se
// vérifie de même, et le curl est celui du `POST` que fait le serveur, corps
// `{"query": …, "variables": …}`, secret écrit `***`. La syntaxe GraphQL et la
// conformité au contrat se vérifient sur le serveur (`checkGraphql`), qui reste juge.

import type { ReferentielImportDetail } from '../apiClient'
import { authDraftOf } from './apiAuth'
import type { AuthDraft } from './apiAuth'
import { paginationDraftOf } from './apiPagination'
import type { PaginationDraft } from './apiPagination'
import { REST_DEFAULT_TIMEOUT_MS, isHttpUrl, restCurl } from './restRequest'
import type { RestAuth, RestPair, RestRequest } from './restRequest'

/** Ce que l'écran tient en attente jusqu'à « Enregistrer ». */
export interface GraphqlDraft {
  contract: string
  /** Le champ racine de `Query` choisi dans le contrat. */
  operation: string
  /** L'adresse du point d'accès (un contrat GraphQL ne la porte pas). */
  url: string
  query: string
  /** Les variables telles que tapées (JSON, peut être mal formé). */
  variables: string
  secret: string
  /** Ce que l'écran ne montre pas, gardé tel quel : en-têtes et options enregistrés. */
  extra: Record<string, unknown>
  /** Le réglage de pagination (ticket 1d19915c) ; absent : « Aucune ». */
  pagination?: PaginationDraft
  /** Les réglages non secrets de l'authentification (ticket 9f2bbf44) ; absents : aucun. */
  auth?: AuthDraft
}

export type GraphqlField = 'url' | 'query' | 'variables'

export interface GraphqlProblem {
  field: GraphqlField
  code: 'required' | 'url' | 'json_syntax' | 'not_object'
  detail?: string
}

export type GraphqlParse =
  | { ok: true; request: Record<string, unknown> }
  | { ok: false; problems: GraphqlProblem[] }

function isObject(value: unknown): value is Record<string, unknown> {
  return typeof value === 'object' && value !== null && !Array.isArray(value)
}

/** La requête enregistrée, telle que la zone « GraphQL » l'affiche. */
export function graphqlDraftOf(detail: ReferentielImportDetail): GraphqlDraft {
  const request = detail.request ?? {}
  const extra: Record<string, unknown> = {}
  if (request.headers !== undefined) extra.headers = request.headers
  if (request.options !== undefined) extra.options = request.options
  return {
    contract: detail.contract ?? '',
    operation: detail.operation ?? '',
    url: typeof request.url === 'string' ? request.url : '',
    query: typeof request.query === 'string' ? request.query : '',
    variables: JSON.stringify(isObject(request.variables) ? request.variables : {}, null, 2),
    secret: detail.secret ?? '',
    extra,
    pagination: paginationDraftOf(detail.pagination),
    auth: authDraftOf(detail.auth),
  }
}

/** L'adresse, la requête ou les variables ont-elles changé depuis l'enregistrement ? */
export function graphqlTextChanged(draft: GraphqlDraft, saved: GraphqlDraft): boolean {
  return draft.url !== saved.url || draft.query !== saved.query || draft.variables !== saved.variables
}

/** Vérifie ce qui se vérifie dans le navigateur : adresse http(s), requête non vide,
 * variables en objet JSON. La requête prête à envoyer au serveur, ou les problèmes. */
export function parseGraphqlDraft(draft: GraphqlDraft): GraphqlParse {
  const problems: GraphqlProblem[] = []
  if (!draft.url.trim()) problems.push({ field: 'url', code: 'required' })
  else if (!isHttpUrl(draft.url.trim())) problems.push({ field: 'url', code: 'url' })
  if (!draft.query.trim()) problems.push({ field: 'query', code: 'required' })
  let variables: unknown = {}
  if (draft.variables.trim()) {
    try {
      variables = JSON.parse(draft.variables)
      if (variables === null) variables = {}
      else if (!isObject(variables)) problems.push({ field: 'variables', code: 'not_object' })
    } catch (error) {
      problems.push({ field: 'variables', code: 'json_syntax', detail: error instanceof Error ? error.message : '' })
    }
  }
  if (problems.length > 0) return { ok: false, problems }
  return { ok: true, request: { ...draft.extra, url: draft.url.trim(), query: draft.query, variables } }
}

function pairs(value: unknown): RestPair[] {
  if (Array.isArray(value)) return value.filter((p): p is RestPair => Array.isArray(p) && p.length === 2).map(([n, v]) => [String(n), String(v)])
  if (isObject(value)) return Object.entries(value).map(([n, v]) => [n, String(v)])
  return []
}

/** Le `POST` que fait le serveur (`graphql_api.to_rest`) : corps `{"query", "variables"}`
 * en JSON, `Accept: application/json` s'il manque. */
export function graphqlHttp(request: Record<string, unknown>): RestRequest {
  const headers = pairs(request.headers)
  if (!headers.some(([name]) => name.toLowerCase() === 'accept')) headers.push(['Accept', 'application/json'])
  const options = isObject(request.options) ? request.options : {}
  const timeout = typeof options.timeout_ms === 'number' ? options.timeout_ms : REST_DEFAULT_TIMEOUT_MS
  return {
    method: 'POST',
    url: String(request.url ?? ''),
    query: [],
    headers,
    body: { query: request.query, variables: request.variables ?? {} },
    timeout_ms: timeout,
  }
}

/** L'équivalent curl de la requête GraphQL, le secret écrit `***` (`settings` : les réglages
 * non secrets de l'authentification, ticket 9f2bbf44). */
export function graphqlCurl(request: Record<string, unknown>, auth: RestAuth, settings?: AuthDraft): string {
  return restCurl(graphqlHttp(request), auth, settings)
}
