import { describe, expect, it } from 'vitest'
import i18n from '../i18n'
import { EMPTY_AUTH, authChanged, authDocument, authDraftOf, authForKind, checkAuth } from './apiAuth'
import { authNote } from './ApiSourceParts'

// Réglages NON secrets d'une clé d'API et d'un client OAuth2 (ticket 9f2bbf44) : ce que
// l'écran écrit dans la déclaration, et ce qu'il refuse avant tout envoi.

const OAUTH = {
  ...EMPTY_AUTH,
  token_url: ' https://auth.exemple.fr/oauth/token ',
  scope: 'pays:lire',
  client_auth: 'body' as const,
}

describe('authDocument : la forme qu’enregistre le serveur', () => {
  it('rien de réglé : null ; l’emplacement suit le nom, l’envoi de l’identifiant suit l’adresse du jeton', () => {
    expect(authDocument(EMPTY_AUTH)).toBeNull()
    expect(authDocument({ ...EMPTY_AUTH, location: 'query', client_auth: 'body' })).toBeNull()
    expect(authDocument({ ...EMPTY_AUTH, name: ' X-API-Key ' })).toEqual({ name: 'X-API-Key', location: 'header' })
    expect(authDocument(OAUTH)).toEqual({
      token_url: 'https://auth.exemple.fr/oauth/token',
      scope: 'pays:lire',
      client_auth: 'body',
    })
  })

  it('relu tel quel : pas « à enregistrer » ; un champ changé, si', () => {
    const saved = authDocument(OAUTH)
    expect(authDraftOf(saved)).toMatchObject({ token_url: 'https://auth.exemple.fr/oauth/token', client_auth: 'body' })
    expect(authChanged(authDraftOf(saved), saved)).toBe(false)
    expect(authChanged(EMPTY_AUTH, null)).toBe(false)
    expect(authChanged({ ...authDraftOf(saved), audience: 'https://api.exemple.fr' }, saved)).toBe(true)
  })

  it('choisir un autre secret ne garde que les réglages de sa catégorie', () => {
    const both = { ...OAUTH, name: 'api_key', location: 'query' as const }
    expect(authForKind(both, 'apikey')).toEqual({ ...EMPTY_AUTH, name: 'api_key', location: 'query' })
    expect(authForKind(both, 'oauth2')).toEqual({ ...OAUTH, name: '', location: 'header' })
    expect(authForKind(both, 'bearer')).toEqual(EMPTY_AUTH)
    expect(authForKind(both, null)).toEqual(EMPTY_AUTH)
    expect(authForKind(both, 'other')).toBe(both)
  })
})

describe('checkAuth : ce que le serveur refuserait', () => {
  it('nom d’en-tête invalide, nom de paramètre avec espace, adresse du jeton non http(s), retour à la ligne', () => {
    expect(checkAuth({ ...EMPTY_AUTH, name: 'X API Key' })).toEqual([{ field: 'name', code: 'invalid' }])
    expect(checkAuth({ ...EMPTY_AUTH, name: 'api key', location: 'query' })).toEqual([{ field: 'name', code: 'invalid' }])
    expect(checkAuth({ ...EMPTY_AUTH, name: 'api.key', location: 'query' })).toEqual([])
    expect(checkAuth({ ...EMPTY_AUTH, token_url: 'ftp://auth.exemple.fr/token' })).toEqual([{ field: 'token_url', code: 'invalid' }])
    expect(checkAuth({ ...OAUTH, scope: 'a\nb' })).toEqual([{ field: 'scope', code: 'invalid' }])
  })

  it('le réglage qu’exige la catégorie du secret : nom de la clé, adresse du jeton', () => {
    expect(checkAuth(EMPTY_AUTH)).toEqual([])
    expect(checkAuth(EMPTY_AUTH, 'apikey')).toEqual([{ field: 'name', code: 'required' }])
    expect(checkAuth(EMPTY_AUTH, 'oauth2')).toEqual([{ field: 'token_url', code: 'required' }])
    expect(checkAuth(EMPTY_AUTH, 'bearer')).toEqual([])
    expect(checkAuth(OAUTH, 'oauth2')).toEqual([])
  })
})

describe('authNote : la ligne au-dessus du curl d’un client OAuth2', () => {
  it('dit d’où vient le jeton ; rien pour les autres secrets', () => {
    const t = i18n.getFixedT('fr')
    expect(authNote(t, 'oauth2', OAUTH)).toBe(
      '# Le jeton Bearer est obtenu par le serveur auprès de https://auth.exemple.fr/oauth/token (client credentials).',
    )
    expect(authNote(t, 'apikey', OAUTH)).toBe('')
    expect(authNote(t, 'bearer', OAUTH)).toBe('')
  })
})
