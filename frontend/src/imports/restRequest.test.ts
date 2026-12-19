import { describe, expect, it } from 'vitest'
import { EMPTY_AUTH } from './apiAuth'
import { graphqlCurl } from './graphqlRequest'
import { emptyRestRequest, legacyRestRequest, parseRestRequest, requestUrl, restCurl, shellQuote } from './restRequest'

// Requête JSON et équivalent curl d'un import « API REST » (ticket cca4fc61). Depuis le
// ticket 06e4a2f2, la requête porte un chemin sous l'adresse de base de la connexion
// d'API de l'espace, jamais une adresse complète.

const BASE = 'https://api.example.org/v1'

const PAYS = {
  method: 'GET',
  path: '/pays',
  query: [['limit', '20']],
  headers: [['Accept', 'application/json']],
  options: { timeout_ms: 30000 },
}

function parsed(data: unknown) {
  const result = parseRestRequest(JSON.stringify(data))
  if (!result.ok) throw new Error(`refusée : ${result.problem.code} ${result.problem.field}`)
  return result.request
}

describe('parseRestRequest : la vérification du serveur, avant tout envoi', () => {
  it('lit la forme d’urban-http, objets {nom: valeur} compris', () => {
    expect(parsed(PAYS)).toEqual({
      method: 'GET',
      path: '/pays',
      query: [['limit', '20']],
      headers: [['Accept', 'application/json']],
      body: undefined,
      timeout_ms: 30000,
    })
    const short = parsed({ path: '/x', query: { page: 2, actif: true } })
    expect(short.method).toBe('GET')
    expect(short.path).toBe('/x')
    expect(short.query).toEqual([['page', '2'], ['actif', 'true']])
    expect(short.timeout_ms).toBe(30000)
    // Sans chemin : l'adresse de base même.
    expect(parsed({ method: 'GET' }).path).toBe('')
  })

  it('JSON mal formé : le problème vient de l’analyseur', () => {
    const result = parseRestRequest('{"path": "/x",')
    expect(result.ok).toBe(false)
    if (!result.ok) expect(result.problem.code).toBe('json_syntax')
  })

  it.each([
    [[1, 2], 'import_rest_request_invalid', ''],
    [{ ...PAYS, cookies: 'a=b' }, 'import_rest_request_invalid', 'cookies'],
    [{ ...PAYS, method: 'TRACE' }, 'import_rest_request_invalid', 'method'],
    // L'ancien format (adresse complète) n'est plus une clé de la requête.
    [{ ...PAYS, url: 'https://api.example.org/v1/pays' }, 'import_rest_request_invalid', 'url'],
    [{ ...PAYS, path: 3 }, 'import_api_path_invalid', 'path'],
    [{ ...PAYS, path: 'pays' }, 'import_api_path_invalid', 'path'],
    [{ ...PAYS, path: '/pays?actif=1' }, 'import_api_path_invalid', 'path'],
    [{ ...PAYS, path: '/pays#haut' }, 'import_api_path_invalid', 'path'],
    [{ ...PAYS, path: '//autre.example.org/x' }, 'import_api_path_outside', 'path'],
    [{ ...PAYS, path: 'https://autre.example.org/x' }, 'import_api_path_outside', 'path'],
    [{ ...PAYS, path: '/../../x' }, 'import_api_path_outside', 'path'],
    [{ ...PAYS, path: '/%2e%2e/x' }, 'import_api_path_outside', 'path'],
    [{ ...PAYS, query: [['', 'x']] }, 'import_rest_request_invalid', 'query'],
    [{ ...PAYS, query: [['a']] }, 'import_rest_request_invalid', 'query[0]'],
    [{ ...PAYS, headers: [['Bad Name', 'x']] }, 'import_rest_request_invalid', 'headers[0]'],
    [{ ...PAYS, headers: [['X-A', 'a\nb']] }, 'import_rest_request_invalid', 'headers[0]'],
    [{ ...PAYS, headers: [['Authorization', 'Bearer abc']] }, 'import_rest_authorization_header', 'Authorization'],
    [{ ...PAYS, headers: { 'proxy-authorization': 'x' } }, 'import_rest_authorization_header', 'proxy-authorization'],
    [{ ...PAYS, options: { client_cert: '/etc/x' } }, 'import_rest_request_invalid', 'options.client_cert'],
    [{ ...PAYS, options: { timeout_ms: 0 } }, 'import_rest_request_invalid', 'options.timeout_ms'],
    [{ ...PAYS, options: { timeout_ms: 120001 } }, 'import_rest_request_invalid', 'options.timeout_ms'],
    [{ ...PAYS, options: { timeout_ms: 1.5 } }, 'import_rest_request_invalid', 'options.timeout_ms'],
  ])('refuse %j (%s, champ « %s »)', (data, code, field) => {
    const result = parseRestRequest(JSON.stringify(data))
    expect(result.ok).toBe(false)
    if (!result.ok) expect(result.problem).toEqual({ code, field })
  })

  it('la requête par défaut appelle la racine de la connexion', () => {
    const result = parseRestRequest(emptyRestRequest())
    expect(result.ok).toBe(true)
    if (result.ok) expect(result.request.path).toBe('/')
  })
})

describe('legacyRestRequest : l’ancien format proposé en chemin, jamais converti seul', () => {
  it('le chemin de l’adresse, ses paramètres rangés avant ceux de query', () => {
    expect(
      legacyRestRequest({
        method: 'POST',
        url: 'https://api.example.org/v1/pays?actif=1',
        query: [['limit', '20']],
        body: { a: 1 },
      }),
    ).toEqual({ method: 'POST', path: '/v1/pays', query: [['actif', '1'], ['limit', '20']], body: { a: 1 } })
    expect(legacyRestRequest({ url: 'https://api.example.org' })).toEqual({ method: 'GET', path: '', query: [] })
  })

  it('nouveau format ou adresse illisible : rien à proposer', () => {
    expect(legacyRestRequest(PAYS)).toBeNull()
    expect(legacyRestRequest({ url: 'pas une adresse' })).toBeNull()
  })
})

describe('restCurl : l’équivalent curl, le secret jamais écrit', () => {
  it('jeton : Authorization: Bearer ***, paramètres dans l’adresse, délai', () => {
    expect(restCurl(parsed(PAYS), BASE, 'bearer')).toBe(
      [
        "curl 'https://api.example.org/v1/pays?limit=20'",
        "-H 'Accept: application/json'",
        "-H 'Authorization: Bearer ***'",
        '--max-time 30',
      ].join(' \\\n  '),
    )
  })

  it('Basic, sans secret, ou secret de catégorie inconnue', () => {
    expect(restCurl(parsed(PAYS), BASE, 'basic')).toContain("-H 'Authorization: Basic ***'")
    expect(restCurl(parsed(PAYS), BASE, null)).not.toContain('Authorization')
    expect(restCurl(parsed(PAYS), BASE, 'other')).toContain("-H 'Authorization: ***'")
  })

  it('le chemin et la connexion font l’adresse du curl', () => {
    const before = restCurl(parsed(PAYS), BASE, 'bearer')
    const after = restCurl(parsed({ ...PAYS, path: '/regions' }), BASE, 'bearer')
    const other = restCurl(parsed(PAYS), 'https://autre.example.org/', 'bearer')
    expect(before).toContain("'https://api.example.org/v1/pays?limit=20'")
    expect(after).toContain("'https://api.example.org/v1/regions?limit=20'")
    expect(other).toContain("'https://autre.example.org/pays?limit=20'")
  })

  it('corps JSON : Content-Type ajouté, apostrophes échappées pour le shell', () => {
    const curl = restCurl(parsed({ method: 'POST', path: '/x', body: { nom: "l'Ain" } }), 'https://h', null)
    expect(curl).toContain('-X POST')
    expect(curl).toContain("-H 'Content-Type: application/json'")
    expect(curl).toContain(`--data-raw '{"nom":"l'\\''Ain"}'`)
    expect(restCurl(parsed({ method: 'HEAD', path: '/x' }), 'https://h', null)).toContain('--head')
  })

  it('outils : guillemets du shell, adresse avec paramètres', () => {
    expect(shellQuote("a'b")).toBe(`'a'\\''b'`)
    expect(requestUrl(parsed({ path: '/x', query: [['a', '1'], ['b', 'deux mots']] }), 'https://h/')).toBe(
      'https://h/x?a=1&b=deux+mots',
    )
    expect(requestUrl(parsed({}), 'https://h/v1')).toBe('https://h/v1')
  })
})

// Clé d'API et client OAuth2 (ticket 9f2bbf44) : l'en-tête ou le paramètre nommé par les
// réglages non secrets, la valeur toujours ***.
describe('restCurl : clé d’API et client OAuth2', () => {
  const header = { ...EMPTY_AUTH, name: 'X-API-Key' }
  const query = { ...EMPTY_AUTH, name: 'api_key', location: 'query' as const }

  it('clé d’API en en-tête : -H "X-API-Key: ***", pas d’Authorization', () => {
    const curl = restCurl(parsed(PAYS), BASE, 'apikey', header)
    expect(curl).toContain("-H 'X-API-Key: ***'")
    expect(curl).not.toContain('Authorization')
    expect(curl).toContain("curl 'https://api.example.org/v1/pays?limit=20'")
  })

  it('clé d’API en paramètre : ?api_key=*** dans l’adresse, aucun en-tête', () => {
    const curl = restCurl(parsed(PAYS), BASE, 'apikey', query)
    expect(curl).toContain("curl 'https://api.example.org/v1/pays?limit=20&api_key=***'")
    expect(curl).not.toContain('X-API-Key')
    expect(curl).not.toContain('Authorization')
    expect(restCurl(parsed({ ...PAYS, query: [] }), BASE, 'apikey', query)).toContain("'https://api.example.org/v1/pays?api_key=***'")
  })

  it('déjà écrit dans la requête : pas doublé (comme le serveur)', () => {
    const inUrl = restCurl(parsed({ ...PAYS, query: [['api_key', 'public']] }), BASE, 'apikey', query)
    expect(inUrl).toContain("'https://api.example.org/v1/pays?api_key=public'")
    expect(inUrl).not.toContain('***')
    const inHeaders = restCurl(parsed({ ...PAYS, headers: [['X-API-Key', 'public']] }), BASE, 'apikey', header)
    expect(inHeaders.match(/X-API-Key/g)).toHaveLength(1)
  })

  it('nom pas encore saisi : ni en-tête ni paramètre', () => {
    const curl = restCurl(parsed(PAYS), BASE, 'apikey', EMPTY_AUTH)
    expect(curl).not.toContain('***')
  })

  it('client OAuth2 : Authorization: Bearer *** (le jeton) ; GraphQL de même', () => {
    const settings = { ...EMPTY_AUTH, token_url: 'https://auth.example.org/token' }
    expect(restCurl(parsed(PAYS), BASE, 'oauth2', settings)).toContain("-H 'Authorization: Bearer ***'")
    const gql = graphqlCurl({ path: '/graphql', query: '{ pays { code } }' }, 'https://api.example.org', 'apikey', query)
    expect(gql).toContain("'https://api.example.org/graphql?api_key=***'")
    expect(graphqlCurl({ path: '', query: '{ pays { code } }' }, 'https://api.example.org/graphql', 'oauth2', settings)).toContain(
      "-H 'Authorization: Bearer ***'",
    )
  })
})
