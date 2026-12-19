import { afterEach, describe, expect, it, test, vi } from 'vitest'
import i18n from './i18n'
import { api } from './apiClient'
import { ApiRequestError, apiErrorBody, errorMessages, isLostResponse, translateError } from './errors'

test('traduit un code connu avec ses paramètres', async () => {
  await i18n.changeLanguage('fr')
  const message = translateError(i18n.t, { error: 'secret_slug_taken', error_args: { slug: 'x' } })
  expect(message).toContain('x')
  expect(message).not.toContain('secret_slug_taken')
})

test('relation d’un diagramme refusée par la règle d’identifiant : nommée, avec la raison de la règle (51f4a51c)', async () => {
  await i18n.changeLanguage('fr')
  const taken = translateError(i18n.t, {
    error: 'carto_model_relation_refused',
    error_args: { key: 'LIT-FACTURE', reason: 'key_rule_key_taken', name: 'Lit la facture', rule_key: 'ACC-001', attempts: 2 },
  })
  expect(taken).toContain('« Lit la facture »')
  expect(taken).toContain('Identifiant déjà pris')
  expect(taken).toContain('ACC-001')
  expect(taken).not.toContain('LIT-FACTURE')
  const failed = translateError(i18n.t, {
    error: 'carto_model_relation_refused',
    error_args: { key: 'K', reason: 'key_rule_failed', name: 'Lit', rule_code: 'inconnu', message: 'propriété absente : trigram' },
  })
  expect(failed).toContain('propriété absente : trigram')
  // Une autre raison garde le message d'avant, qui nomme la clé.
  const other = translateError(i18n.t, {
    error: 'carto_model_relation_refused',
    error_args: { key: 'REL-X', reason: 'object_key_taken' },
  })
  expect(other).toContain('« REL-X »')
})

test('un code inconnu retombe sur un message générique montrant le code', async () => {
  await i18n.changeLanguage('fr')
  const message = translateError(i18n.t, { error: 'code_inexistant' })
  expect(message).toContain('code_inexistant')
})

test('errorMessages liste les erreurs de champ pour invalid_request', async () => {
  await i18n.changeLanguage('fr')
  const err = new ApiRequestError(
    { error: 'invalid_request', error_args: { fields: ['email_invalid', 'password_too_short'] } },
    400,
  )
  const messages = errorMessages(i18n.t, err)
  expect(messages).toHaveLength(2)
  expect(messages[0]).toContain('email')
})

test('errorMessages rend un message unique pour un code simple', async () => {
  await i18n.changeLanguage('fr')
  const err = new ApiRequestError({ error: 'invalid_credentials' }, 401)
  expect(errorMessages(i18n.t, err)).toEqual(['Email ou mot de passe incorrect.'])
})

test('isLostResponse : réponse illisible ou jamais reçue, pas un refus nommé (ticket 00e3c301)', () => {
  expect(isLostResponse(new ApiRequestError({ error: 'server_unreadable', error_args: { status: 504 } }, 504))).toBe(true)
  expect(isLostResponse(new ApiRequestError({ error: 'server_unreachable' }, 0))).toBe(true)
  expect(isLostResponse(new ApiRequestError({ error: 'source_not_found' }, 404))).toBe(false)
  expect(isLostResponse(new TypeError('Failed to fetch'))).toBe(false)
})

// Ticket c8d91e9d : une réponse en erreur dont le JSON n'est pas au format de l'application
// (`{"detail": …}` de FastAPI, route inconnue, proxy) s'affichait « Une erreur est survenue () ».
describe('réponse en erreur hors du format de l’application (c8d91e9d)', () => {
  afterEach(() => vi.unstubAllGlobals())

  const reply = (status: number, body: unknown) =>
    vi.stubGlobal(
      'fetch',
      vi.fn(() => Promise.resolve({ ok: false, status, text: () => Promise.resolve(JSON.stringify(body)) })),
    )
  const failure = async (promise: Promise<unknown>) => {
    const error = await promise.then(
      () => null,
      (e: unknown) => e,
    )
    expect(error).toBeInstanceOf(ApiRequestError)
    return error as ApiRequestError
  }

  it('422 de FastAPI à l’inscription : un message traduit avec le statut, jamais « () »', async () => {
    await i18n.changeLanguage('fr')
    reply(422, {
      detail: [{ type: 'string_too_long', loc: ['body', 'display_name'], msg: 'String should have at most 120 characters' }],
    })
    const err = await failure(
      api.signup({ email: 'a@b.fr', display_name: 'x'.repeat(121), password: 'p'.repeat(12), language: 'fr' }),
    )
    expect(err.body).toEqual({ error: 'server_response_unexpected', error_args: { status: 422 } })
    const shown = errorMessages(i18n.t, err)
    expect(shown).toEqual(['Le serveur a refusé la requête sans en donner la raison (statut 422).'])
    expect(shown[0]).not.toMatch(/\(\s*(undefined)?\s*\)/)
  })

  it('404 d’une route inconnue ({"detail": "Not Found"}) : le code n’est jamais undefined', async () => {
    await i18n.changeLanguage('en')
    reply(404, { detail: 'Not Found' })
    const err = await failure(api.getAbout())
    expect(err.body.error).toBe('server_response_unexpected')
    expect(errorMessages(i18n.t, err)).toEqual(['The server refused the request without giving a reason (status 404).'])
    await i18n.changeLanguage('fr')
  })

  it('lecture en flux du compagnon : même garde', async () => {
    reply(405, { detail: 'Method Not Allowed' })
    const err = await failure(api.streamCompanionMessage('github-copilot', { text: 'bonjour' }, () => {}))
    expect(err.body).toEqual({ error: 'server_response_unexpected', error_args: { status: 405 } })
  })

  // Chaque cas dans son tableau : `it.each` étale un tableau en arguments, `[]` serait perdu.
  it.each([[null], [[]], ['texte'], [{}], [{ error: 42 }], [{ error: '' }], [{ detail: 'Not Found' }]])(
    'apiErrorBody(%j) : erreur nommée avec le statut',
    (body: unknown) => {
      expect(apiErrorBody(body, 404)).toEqual({ error: 'server_response_unexpected', error_args: { status: 404 } })
    },
  )

  it('apiErrorBody garde tel quel un corps au format de l’application', () => {
    const body = { error: 'invalid_request', error_args: { fields: ['email_invalid'] } }
    expect(apiErrorBody(body, 400)).toBe(body)
    expect(apiErrorBody({ error: 'source_not_found' }, 404)).toEqual({ error: 'source_not_found' })
  })

  it('un refus nommé n’est pas une réponse perdue : l’écran ne relit pas l’état', () => {
    expect(isLostResponse(new ApiRequestError(apiErrorBody({ detail: 'Not Found' }, 404), 404))).toBe(false)
  })
})

describe('refus de forme du serveur, au format de l’application (c8d91e9d)', () => {
  const refused = (problems: { field: string; type: string }[]) =>
    new ApiRequestError({ error: 'invalid_request', error_args: { problems } }, 422)

  it('nomme le champ en cause', async () => {
    await i18n.changeLanguage('fr')
    const err = refused([{ field: 'display_name', type: 'string_too_long' }])
    expect(errorMessages(i18n.t, err)).toEqual(['Requête invalide : valeur refusée pour « display_name ».'])
    expect(translateError(i18n.t, err.body)).toBe('Requête invalide : valeur refusée pour « display_name ».')
  })

  it('plusieurs champs, chacun une fois', async () => {
    await i18n.changeLanguage('fr')
    const err = refused([
      { field: 'name', type: 'string_too_long' },
      { field: 'password', type: 'extra_forbidden' },
      { field: 'name', type: 'string_pattern_mismatch' },
    ])
    expect(errorMessages(i18n.t, err)).toEqual(['Requête invalide : valeur refusée pour « name, password ».'])
  })

  it('sans champ désigné (JSON illisible, corps absent) : « Requête invalide. »', async () => {
    await i18n.changeLanguage('fr')
    expect(errorMessages(i18n.t, refused([{ field: '', type: 'json_invalid' }]))).toEqual(['Requête invalide.'])
    expect(errorMessages(i18n.t, refused([]))).toEqual(['Requête invalide.'])
  })

  it('les codes de champ traduits (`fields`) gardent leur sens', async () => {
    await i18n.changeLanguage('fr')
    const err = new ApiRequestError(
      { error: 'invalid_request', error_args: { fields: ['email_invalid'], problems: [{ field: 'x', type: 'missing' }] } },
      400,
    )
    expect(errorMessages(i18n.t, err)).toEqual([i18n.t('fields.email_invalid')])
  })
})
