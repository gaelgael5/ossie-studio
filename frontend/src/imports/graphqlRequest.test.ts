import { describe, expect, it } from 'vitest'
import type { ReferentielImportDetail } from '../apiClient'
import { graphqlCurl, graphqlDraftOf, graphqlTextChanged, parseGraphqlDraft } from './graphqlRequest'
import type { GraphqlDraft } from './graphqlRequest'

// Requête d'un import « GraphQL » et son équivalent curl (ticket 28032759) : le `POST`
// que fait le serveur, corps `{"query", "variables"}`, secret écrit `***`. Depuis le
// ticket 06e4a2f2, la requête porte le chemin du point d'accès sous l'adresse de base de la
// connexion d'API de l'espace.

const BASE = 'https://api.example.org'

const QUERY = 'query($code: String!) {\n  unPays(code: $code) {\n    code\n    nom\n  }\n}\n'

function draft(over: Partial<GraphqlDraft> = {}): GraphqlDraft {
  return {
    contract: 'CTR-GQL',
    operation: 'unPays',
    connection: 'api-pays',
    path: '/graphql',
    query: QUERY,
    variables: '{"code": "FR"}',
    extra: {},
    ...over,
  }
}

function request(over: Partial<GraphqlDraft> = {}): Record<string, unknown> {
  const parsed = parseGraphqlDraft(draft(over))
  if (!parsed.ok) throw new Error(JSON.stringify(parsed.problems))
  return parsed.request
}

describe('parseGraphqlDraft : ce qui se vérifie dans le navigateur', () => {
  it('rend la requête prête à envoyer, en-têtes et options enregistrés gardés', () => {
    const extra = { headers: [['X-Tenant', 'a']], options: { timeout_ms: 5000 } }
    expect(request({ extra, path: '  /graphql ' })).toEqual({
      ...extra,
      path: '/graphql',
      query: QUERY,
      variables: { code: 'FR' },
    })
  })

  it('chemin vide : l’adresse de base même', () => {
    expect(request({ path: '' }).path).toBe('')
  })

  it('variables vides ou null : un objet vide', () => {
    expect(request({ variables: '' }).variables).toEqual({})
    expect(request({ variables: 'null' }).variables).toEqual({})
  })

  it.each([
    [{ path: 'graphql' }, 'path', 'import_api_path_invalid'],
    [{ path: '/graphql?x=1' }, 'path', 'import_api_path_invalid'],
    [{ path: '//autre.example.org/graphql' }, 'path', 'import_api_path_outside'],
    [{ path: 'https://autre.example.org/graphql' }, 'path', 'import_api_path_outside'],
    [{ path: '/../graphql' }, 'path', 'import_api_path_outside'],
    [{ path: '/%252e%252e/graphql' }, 'path', 'import_api_path_outside'],
    [{ query: '  ' }, 'query', 'required'],
    [{ variables: '{"code":' }, 'variables', 'json_syntax'],
    [{ variables: '[1, 2]' }, 'variables', 'not_object'],
  ] as const)('refuse %j (champ « %s », %s)', (over, field, code) => {
    const parsed = parseGraphqlDraft(draft(over))
    expect(parsed.ok).toBe(false)
    if (!parsed.ok) expect(parsed.problems).toContainEqual(expect.objectContaining({ field, code }))
  })
})

describe('graphqlCurl : le POST du serveur, le secret jamais écrit', () => {
  it('POST, corps {"query", "variables"} en JSON, Accept ajouté, Bearer ***', () => {
    const curl = graphqlCurl(request(), BASE, 'bearer')
    expect(curl).toContain("curl -X POST 'https://api.example.org/graphql'")
    expect(curl).toContain("-H 'Accept: application/json'")
    expect(curl).toContain("-H 'Content-Type: application/json'")
    expect(curl).toContain("-H 'Authorization: Bearer ***'")
    const body = /--data-raw '(.*)'/.exec(curl)![1]
    expect(JSON.parse(body)).toEqual({ query: QUERY, variables: { code: 'FR' } })
    expect(curl).not.toContain('--location')
  })

  it('Basic *** ; sans secret, aucun en-tête Authorization ; Accept donné gardé', () => {
    expect(graphqlCurl(request(), BASE, 'basic')).toContain("-H 'Authorization: Basic ***'")
    const curl = graphqlCurl(request({ extra: { headers: [['accept', 'application/graphql-response+json']] } }), BASE, null)
    expect(curl).not.toContain('Authorization')
    expect(curl).toContain("-H 'accept: application/graphql-response+json'")
    expect(curl).not.toContain("'Accept: application/json'")
  })

  it('le chemin et la connexion font l’adresse ; le délai enregistré devient --max-time', () => {
    const curl = graphqlCurl(request({ path: '/v2/graphql', extra: { options: { timeout_ms: 5000 } } }), 'https://autre.example.org/', null)
    expect(curl).toContain("curl -X POST 'https://autre.example.org/v2/graphql'")
    expect(curl).not.toContain('api.example.org')
    expect(curl).toContain('--max-time 5')
  })
})

describe('graphqlDraftOf et graphqlTextChanged', () => {
  it('relit la requête enregistrée ; seul un changement de texte compte', () => {
    const detail = {
      contract: 'CTR-GQL',
      operation: 'unPays',
      connection: 'api-pays',
      request: { path: '/graphql', query: QUERY, variables: { code: 'FR' }, options: { timeout_ms: 30000 } },
    } as unknown as ReferentielImportDetail
    const saved = graphqlDraftOf(detail)
    expect(saved).toMatchObject({ contract: 'CTR-GQL', operation: 'unPays', connection: 'api-pays', path: '/graphql', query: QUERY })
    expect(JSON.parse(saved.variables)).toEqual({ code: 'FR' })
    expect(saved.extra).toEqual({ options: { timeout_ms: 30000 } })
    // La connexion se compare à part (ImportsTab) : ce n'est pas un changement de texte.
    expect(graphqlTextChanged({ ...saved, connection: 'autre' }, saved)).toBe(false)
    expect(graphqlTextChanged({ ...saved, variables: '{"code": "DE"}' }, saved)).toBe(true)
    expect(graphqlTextChanged({ ...saved, path: '/v2/graphql' }, saved)).toBe(true)
  })

  it('ancien format : le chemin de l’adresse est proposé ; relu tel quel avec savedOnly', () => {
    const detail = {
      contract: 'CTR-GQL',
      operation: 'unPays',
      request: { url: 'https://api.example.org/v1/graphql', query: QUERY },
      legacy: ['secret', 'request.url'],
    } as unknown as ReferentielImportDetail
    expect(graphqlDraftOf(detail)).toMatchObject({ connection: '', path: '/v1/graphql' })
    expect(graphqlDraftOf(detail, true).path).toBe('')
    expect(graphqlTextChanged(graphqlDraftOf(detail), graphqlDraftOf(detail, true))).toBe(true)
  })
})
