import { describe, expect, it } from 'vitest'
import { PATH_INVALID, PATH_OUTSIDE, checkPath, joinBase, pathUnder, splitLegacyUrl } from './apiTarget'

// Le chemin d'un import par API sous l'adresse de base de sa connexion (ticket 06e4a2f2) :
// l'écran le vérifie comme le serveur (`imports/api_target.py`), qui reste juge, pour dire
// l'erreur avant tout envoi.

describe('checkPath : le chemin reste sous l’adresse de base', () => {
  it.each(['', '/', '/v1/livres', '/livres/%C3%A9t%C3%A9', '/a%20b', '/a/.cache/b', '/v1.2/livres'])('accepte « %s »', (path) => {
    expect(checkPath(path)).toBeNull()
  })

  it.each([
    '//autre.example.org/x',
    'https://autre.example.org/x',
    'http:x',
    '/../../x',
    // Tout segment « . » ou « .. » est refusé, même resté sous la base : comme le serveur.
    '/a/./b',
    '/a/b/..',
    '/v1/../../x',
    '/%2e%2e/x',
    '/%2E%2E%2Fx',
    '/.%2e/x',
    '/%252e%252e/x',
    '/%2f%2fautre.example.org/x',
    '/a\\..\\x',
  ])('refuse « %s » (hors de la base)', (path) => {
    expect(checkPath(path)).toBe(PATH_OUTSIDE)
  })

  it.each(['livres', '/livres?x=1', '/livres#haut', '/a\nb', '/a b', '/a%00b'])('refuse « %j » (mal formé)', (path) => {
    expect(checkPath(path)).toBe(PATH_INVALID)
  })
})

describe('joinBase et pathUnder', () => {
  it('joint la base et le chemin sans doubler la barre', () => {
    expect(joinBase('https://api.example.org/v1/', '/livres')).toBe('https://api.example.org/v1/livres')
    expect(joinBase('https://api.example.org/v1', '')).toBe('https://api.example.org/v1')
  })

  it('rapporte l’adresse d’un contrat à la base de la connexion', () => {
    expect(pathUnder('https://api.example.org/v1/livres', 'https://api.example.org/v1')).toBe('/livres')
    expect(pathUnder('https://api.example.org/v1/livres', 'https://api.example.org/')).toBe('/v1/livres')
    expect(pathUnder('https://api.example.org/v1', 'https://api.example.org/v1/')).toBe('')
    expect(pathUnder('https://API.example.org/v1/livres', 'https://api.example.org')).toBe('/v1/livres')
  })

  it.each([
    ['https://autre.example.org/v1/livres', 'https://api.example.org/v1'],
    ['http://api.example.org/v1/livres', 'https://api.example.org/v1'],
    ['https://api.example.org:8443/v1/livres', 'https://api.example.org/v1'],
    ['https://api.example.org/v1-admin/livres', 'https://api.example.org/v1'],
    ['https://api.example.org/v2/livres', 'https://api.example.org/v1'],
    ['https://api.example.org/v1/livres?x=1', 'https://api.example.org/v1'],
    ['/v1/livres', 'https://api.example.org/v1'],
  ])('%s n’est pas sous %s', (url, base) => {
    expect(pathUnder(url, base)).toBeNull()
  })
})

describe('splitLegacyUrl : l’ancien format proposé en chemin', () => {
  it('le chemin seul, les paramètres à part', () => {
    expect(splitLegacyUrl('https://api.example.org/v1/livres?actif=1&tri=nom')).toEqual({
      path: '/v1/livres',
      query: [
        ['actif', '1'],
        ['tri', 'nom'],
      ],
    })
    expect(splitLegacyUrl('https://api.example.org')).toEqual({ path: '', query: [] })
    expect(splitLegacyUrl('pas une adresse')).toBeNull()
  })
})
