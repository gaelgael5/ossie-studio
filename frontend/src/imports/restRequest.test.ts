import { describe, expect, it } from 'vitest'
import { EMPTY_AUTH } from './apiAuth'
import { graphqlCurl } from './graphqlRequest'
import { emptyRestRequest, parseRestRequest, requestUrl, restCurl, shellQuote } from './restRequest'

// Requête JSON et équivalent curl d'un import « API REST » (ticket cca4fc61).

const PAYS = {
  method: 'GET',
  url: 'https://api.exemple.fr/v1/pays',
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
      url: 'https://api.exemple.fr/v1/pays',
      query: [['limit', '20']],
      headers: [['Accept', 'application/json']],
      body: undefined,
      timeout_ms: 30000,
    })
    const short = parsed({ url: ' http://h/x ', query: { page: 2, actif: true } })
    expect(short.method).toBe('GET')
    expect(short.url).toBe('http://h/x')
    expect(short.query).toEqual([['page', '2'], ['actif', 'true']])
    expect(short.timeout_ms).toBe(30000)
  })

  it('JSON mal formé : le problème vient de l’analyseur', () => {
    const result = parseRestRequest('{"url": "https://x",')
    expect(result.ok).toBe(false)
    if (!result.ok) expect(result.problem.code).toBe('json_syntax')
  })

  it.each([
    [[1, 2], 'import_rest_request_invalid', ''],
    [{ ...PAYS, cookies: 'a=b' }, 'import_rest_request_invalid', 'cookies'],
    [{ ...PAYS, method: 'TRACE' }, 'import_rest_request_invalid', 'method'],
    [{ ...PAYS, url: 'ftp://h/x' }, 'import_rest_request_invalid', 'url'],
    [{ ...PAYS, url: 'https://' }, 'import_rest_request_invalid', 'url'],
    [{ ...PAYS, url: '/pays' }, 'import_rest_request_invalid', 'url'],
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

  it('la requête par défaut est à compléter (adresse vide)', () => {
    const result = parseRestRequest(emptyRestRequest())
    expect(result.ok).toBe(false)
    if (!result.ok) expect(result.problem.field).toBe('url')
  })
})

describe('restCurl : l’équivalent curl, le secret jamais écrit', () => {
  it('jeton : Authorization: Bearer ***, paramètres dans l’adresse, délai', () => {
    expect(restCurl(parsed(PAYS), 'bearer')).toBe(
      [
        "curl 'https://api.exemple.fr/v1/pays?limit=20'",
        "-H 'Accept: application/json'",
        "-H 'Authorization: Bearer ***'",
        '--max-time 30',
      ].join(' \\\n  '),
    )
  })

  it('Basic, sans secret, ou secret de catégorie inconnue', () => {
    expect(restCurl(parsed(PAYS), 'basic')).toContain("-H 'Authorization: Basic ***'")
    expect(restCurl(parsed(PAYS), null)).not.toContain('Authorization')
    expect(restCurl(parsed(PAYS), 'other')).toContain("-H 'Authorization: ***'")
  })

  it('changer l’URL du JSON change le curl', () => {
    const before = restCurl(parsed(PAYS), 'bearer')
    const after = restCurl(parsed({ ...PAYS, url: 'https://autre.exemple.fr/v2/pays?actif=1' }), 'bearer')
    expect(before).toContain('https://api.exemple.fr/v1/pays?limit=20')
    expect(after).toContain("'https://autre.exemple.fr/v2/pays?actif=1&limit=20'")
  })

  it('corps JSON : Content-Type ajouté, apostrophes échappées pour le shell', () => {
    const curl = restCurl(parsed({ method: 'POST', url: 'https://h/x', body: { nom: "l'Ain" } }), null)
    expect(curl).toContain('-X POST')
    expect(curl).toContain("-H 'Content-Type: application/json'")
    expect(curl).toContain(`--data-raw '{"nom":"l'\\''Ain"}'`)
    expect(restCurl(parsed({ method: 'HEAD', url: 'https://h/x' }), null)).toContain('--head')
  })

  it('outils : guillemets du shell, adresse avec paramètres', () => {
    expect(shellQuote("a'b")).toBe(`'a'\\''b'`)
    expect(requestUrl(parsed({ url: 'https://h/x?a=1', query: [['b', 'deux mots']] }))).toBe('https://h/x?a=1&b=deux+mots')
  })
})

// Clé d'API et client OAuth2 (ticket 9f2bbf44) : l'en-tête ou le paramètre nommé par les
// réglages non secrets, la valeur toujours ***.
describe('restCurl : clé d’API et client OAuth2', () => {
  const header = { ...EMPTY_AUTH, name: 'X-API-Key' }
  const query = { ...EMPTY_AUTH, name: 'api_key', location: 'query' as const }

  it('clé d’API en en-tête : -H "X-API-Key: ***", pas d’Authorization', () => {
    const curl = restCurl(parsed(PAYS), 'apikey', header)
    expect(curl).toContain("-H 'X-API-Key: ***'")
    expect(curl).not.toContain('Authorization')
    expect(curl).toContain("curl 'https://api.exemple.fr/v1/pays?limit=20'")
  })

  it('clé d’API en paramètre : ?api_key=*** dans l’adresse, aucun en-tête', () => {
    const curl = restCurl(parsed(PAYS), 'apikey', query)
    expect(curl).toContain("curl 'https://api.exemple.fr/v1/pays?limit=20&api_key=***'")
    expect(curl).not.toContain('X-API-Key')
    expect(curl).not.toContain('Authorization')
    expect(restCurl(parsed({ ...PAYS, query: [] }), 'apikey', query)).toContain("'https://api.exemple.fr/v1/pays?api_key=***'")
  })

  it('déjà écrit dans la requête : pas doublé (comme le serveur)', () => {
    const inUrl = restCurl(parsed({ ...PAYS, query: [['api_key', 'public']] }), 'apikey', query)
    expect(inUrl).toContain("'https://api.exemple.fr/v1/pays?api_key=public'")
    expect(inUrl).not.toContain('***')
    const inHeaders = restCurl(parsed({ ...PAYS, headers: [['X-API-Key', 'public']] }), 'apikey', header)
    expect(inHeaders.match(/X-API-Key/g)).toHaveLength(1)
  })

  it('nom pas encore saisi : ni en-tête ni paramètre', () => {
    const curl = restCurl(parsed(PAYS), 'apikey', EMPTY_AUTH)
    expect(curl).not.toContain('***')
  })

  it('client OAuth2 : Authorization: Bearer *** (le jeton) ; GraphQL de même', () => {
    const settings = { ...EMPTY_AUTH, token_url: 'https://auth.exemple.fr/token' }
    expect(restCurl(parsed(PAYS), 'oauth2', settings)).toContain("-H 'Authorization: Bearer ***'")
    const gql = graphqlCurl({ url: 'https://api.exemple.fr/graphql', query: '{ pays { code } }' }, 'apikey', query)
    expect(gql).toContain("'https://api.exemple.fr/graphql?api_key=***'")
    expect(graphqlCurl({ url: 'https://api.exemple.fr/graphql', query: '{ pays { code } }' }, 'oauth2', settings)).toContain(
      "-H 'Authorization: Bearer ***'",
    )
  })
})
