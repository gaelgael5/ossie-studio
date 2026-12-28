import { render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { MemoryRouter } from 'react-router'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import i18n from '../i18n'
import { SpaceConnectionsSection } from './SpaceConnectionsSection'

// Connexions de l'espace (ticket bafcd5de, décisions de Gael des 17 et 18/12/2026) : qui
// administre l'espace les gère ; qui y déclare des sources les voit et les teste ; le
// secret se saisit et ne se relit jamais. Connexions d'API (ticket 06e4a2f2) : l'adresse
// de base, l'authentification et le secret que citent les imports par API de l'espace.

type Reply = { status: number; body: unknown }
type Call = { method: string; path: string; body: string | undefined }

function mockApi(replies: Record<string, Reply>): Call[] {
  const calls: Call[] = []
  vi.stubGlobal(
    'fetch',
    vi.fn((path: string, init?: RequestInit) => {
      const method = init?.method ?? 'GET'
      calls.push({ method, path, body: init?.body as string | undefined })
      const reply = replies[`${method} ${path}`] ?? { status: 404, body: { error: 'not_found' } }
      return Promise.resolve({
        ok: reply.status < 400,
        status: reply.status,
        text: () => Promise.resolve(reply.body === null ? '' : JSON.stringify(reply.body)),
      })
    }),
  )
  return calls
}

function renderSection() {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  return render(
    <QueryClientProvider client={client}>
      <MemoryRouter>
        <SpaceConnectionsSection spaceId="s1" />
      </MemoryRouter>
    </QueryClientProvider>,
  )
}

const BASE = '/api/spaces/s1/connections'
const FORGE = {
  id: 'f1',
  label: 'Forge A',
  slug: 'forge-a',
  forge: 'gitlab',
  url: 'https://forge-a.example.org',
  identity: 'robot',
  last_status: 'valid',
  last_error_code: null,
  last_checked_at: null,
  used_by_sources: 2,
  is_repo: false,
  needs_feed_token: true,
  has_feed_token: true,
}
// La connexion du dépôt de l'espace (ticket fd8c350e).
const REPO = {
  ...FORGE,
  id: 'r1',
  label: 'Dépôt',
  slug: 'depot',
  forge: 'github',
  url: 'https://github.com',
  used_by_sources: 0,
  is_repo: true,
  needs_feed_token: false,
  has_feed_token: false,
}
const DATABASE = {
  id: 'd1',
  label: 'Catalogue',
  slug: 'catalogue',
  engine: 'postgres',
  target: '192.0.2.10',
  identity: 'lecteur',
  server_version: '16',
  last_status: 'valid',
  last_error_code: null,
  last_checked_at: null,
  details: {},
  params: {},
  used_by_sources: 0,
}
// Connexions d'API de l'espace (ticket 06e4a2f2).
const API = {
  id: 'a1',
  label: 'API pays',
  slug: 'api-pays',
  base_url: 'https://api.example.org/v1',
  auth_mode: 'bearer',
  auth: {},
  has_secret: true,
  last_status: 'valid',
  last_error_code: null,
  last_checked_at: null,
  used_by_imports: 2,
}
const OAUTH = {
  ...API,
  id: 'a2',
  label: 'Client pays',
  slug: 'client-pays',
  base_url: 'https://api.example.org',
  auth_mode: 'oauth2',
  auth: { token_url: 'https://auth.example.org/oauth/token', client_auth: 'basic' },
  used_by_imports: 1,
}
const KINDS = {
  forges: [{ forge: 'gitlab', default_url: 'https://gitlab.com', url_required: false, secret_category: 'gitlab' }],
  engines: [
    {
      engine: 'postgres',
      secret_category: 'postgres',
      secret_kind: 'masked',
      target_field: 'host',
      fields: [{ name: 'host', kind: 'text', default: '', required: true, options: [] }],
    },
  ],
}
const me = (capabilities: string[]) => ({ status: 200, body: { capabilities } })
const listed = (canManage: boolean, params: Record<string, string> = {}) => ({
  status: 200,
  body: { can_manage: canManage, forges: [FORGE], databases: [{ ...DATABASE, params }], apis: [API, OAUTH] },
})
const SECRET = 's3cr3t-pays'

beforeEach(async () => {
  await i18n.changeLanguage('fr')
})
afterEach(() => vi.unstubAllGlobals())

describe('SpaceConnectionsSection', () => {
  it('reste cachée à qui ne déclare ni n’administre dans l’espace, sans lire les connexions', async () => {
    const calls = mockApi({ 'GET /api/spaces/s1/me': me(['spaces:read', 'sources:read']) })
    renderSection()
    await waitFor(() => expect(calls.some((c) => c.path === '/api/spaces/s1/me')).toBe(true))
    expect(screen.queryByRole('heading', { name: 'Connexions de l’espace' })).toBeNull()
    expect(calls.some((c) => c.path.startsWith(BASE))).toBe(false)
  })

  it('montre à qui déclare les connexions de l’espace, et le laisse tester sans gérer', async () => {
    const calls = mockApi({
      'GET /api/spaces/s1/me': me(['spaces:read', 'sources:declare']),
      [`GET ${BASE}`]: listed(false),
      [`POST ${BASE}/forges/f1/test`]: { status: 200, body: FORGE },
    })
    renderSection()
    const row = (await screen.findByText('forge-a')).closest('tr')
    expect(row).toHaveTextContent('https://forge-a.example.org')
    expect(row).toHaveTextContent('Utilisée par : 2 source(s)')
    expect(row).toHaveTextContent('Jeton de flux GitLab posé')
    expect(screen.getByText('192.0.2.10')).toBeInTheDocument()
    expect(screen.getByText(i18n.t('spaceConnectionsIntroUse'))).toBeInTheDocument()
    expect(screen.queryByRole('button', { name: /Modifier|Supprimer|Ajouter/ })).toBeNull()
    // Les connexions d'API aussi : visibles et testables, sans les gérer.
    expect((await screen.findByText('api-pays')).closest('tr')).toHaveTextContent('https://api.example.org/v1')
    expect(screen.getByRole('button', { name: 'Tester la connexion API pays' })).toBeInTheDocument()
    expect(screen.queryByRole('button', { name: 'Ajouter une connexion d’API' })).toBeNull()
    await userEvent.click(screen.getByRole('button', { name: 'Tester la connexion Forge A' }))
    await waitFor(() => expect(calls.some((c) => c.method === 'POST' && c.path === `${BASE}/forges/f1/test`)).toBe(true))
    // Les forges et moteurs proposés à la création ne sont lus que pour qui gère.
    expect(calls.some((c) => c.path === `${BASE}/kinds`)).toBe(false)
  })

  it('laisse l’administrateur de l’espace ajouter une forge, secret saisi en valeur', async () => {
    const calls = mockApi({
      'GET /api/spaces/s1/me': me(['spaces:read', 'spaces:admin']),
      [`GET ${BASE}`]: { status: 200, body: { can_manage: true, forges: [], databases: [] } },
      [`GET ${BASE}/kinds`]: { status: 200, body: KINDS },
      [`POST ${BASE}/forges`]: { status: 201, body: FORGE },
    })
    const user = userEvent.setup()
    renderSection()
    await user.click(await screen.findByRole('button', { name: 'Ajouter une forge GitLab' }))
    const dialog = screen.getByRole('dialog', { name: 'Nouvelle connexion GitLab' })
    await user.type(within(dialog).getByLabelText('Libellé'), 'Forge A')
    const url = within(dialog).getByLabelText('URL de la forge ou de l’organisation')
    await user.clear(url)
    await user.type(url, 'https://forge-a.example.org')
    const secret = within(dialog).getByLabelText("Jeton d'accès personnel")
    expect(secret).toHaveAttribute('type', 'password')
    await user.type(secret, 'jeton-a')
    await user.click(within(dialog).getByRole('button', { name: 'Enregistrer' }))
    await waitFor(() => expect(calls.some((c) => c.method === 'POST' && c.path === `${BASE}/forges`)).toBe(true))
    const post = calls.find((c) => c.method === 'POST' && c.path === `${BASE}/forges`)
    expect(JSON.parse(post?.body ?? '{}')).toEqual({
      label: 'Forge A',
      slug: 'forge-a',
      forge: 'gitlab',
      url: 'https://forge-a.example.org',
      secret: 'jeton-a',
    })
    await waitFor(() => expect(screen.queryByRole('dialog')).toBeNull())
  })

  it('modifie une base sans redonner le secret, et dit le refus quand l’adresse change', async () => {
    const calls = mockApi({
      'GET /api/spaces/s1/me': me(['spaces:admin']),
      [`GET ${BASE}`]: listed(true, { host: '192.0.2.10' }),
      [`GET ${BASE}/kinds`]: { status: 200, body: KINDS },
      [`PUT ${BASE}/databases/d1`]: {
        status: 400,
        body: { error: 'invalid_request', error_args: { fields: ['secret_required_new_address'] } },
      },
    })
    const user = userEvent.setup()
    renderSection()
    await user.click(await screen.findByRole('button', { name: 'Modifier la connexion Catalogue' }))
    const dialog = screen.getByRole('dialog', { name: 'Modifier la connexion Catalogue' })
    expect(within(dialog).getByText(i18n.t('spaceConnectionSecretKeep'))).toBeInTheDocument()
    const host = within(dialog).getByLabelText('Hôte')
    expect(host).toHaveValue('192.0.2.10')
    await user.clear(host)
    await user.type(host, '192.0.2.20')
    await user.click(within(dialog).getByRole('button', { name: 'Enregistrer' }))
    expect(await within(dialog).findByRole('alert')).toHaveTextContent(i18n.t('fields.secret_required_new_address'))
    const put = calls.find((c) => c.method === 'PUT')
    expect(JSON.parse(put?.body ?? '{}')).toEqual({ label: 'Catalogue', params: { host: '192.0.2.20' }, secret: '' })
  })

  it('supprime une connexion après confirmation seulement', async () => {
    const calls = mockApi({
      'GET /api/spaces/s1/me': me(['spaces:admin']),
      [`GET ${BASE}`]: listed(true),
      [`GET ${BASE}/kinds`]: { status: 200, body: KINDS },
      [`DELETE ${BASE}/forges/f1`]: { status: 204, body: null },
    })
    const user = userEvent.setup()
    renderSection()
    await user.click(await screen.findByRole('button', { name: 'Supprimer la connexion Forge A' }))
    expect(calls.some((c) => c.method === 'DELETE')).toBe(false)
    expect(screen.getByText('Supprimer « Forge A » ? Son secret est supprimé avec elle.')).toBeInTheDocument()
    await user.click(screen.getByRole('button', { name: 'Confirmer la suppression' }))
    await waitFor(() => expect(calls.some((c) => c.method === 'DELETE' && c.path === `${BASE}/forges/f1`)).toBe(true))
  })

  it('affiche le refus de suppression d’une connexion citée', async () => {
    mockApi({
      'GET /api/spaces/s1/me': me(['spaces:admin']),
      [`GET ${BASE}`]: listed(true),
      [`GET ${BASE}/kinds`]: { status: 200, body: KINDS },
      [`DELETE ${BASE}/forges/f1`]: {
        status: 409,
        body: { error: 'connection_used_by_sources', error_args: { count: 1, sources: 'Livres' } },
      },
    })
    const user = userEvent.setup()
    renderSection()
    await user.click(await screen.findByRole('button', { name: 'Supprimer la connexion Forge A' }))
    await user.click(screen.getByRole('button', { name: 'Confirmer la suppression' }))
    expect(await screen.findByRole('alert')).toHaveTextContent(
      i18n.t('errors.connection_used_by_sources', { count: 1, sources: 'Livres' }),
    )
  })

  it('la connexion du dépôt de l’espace : badge, modifiable, jamais supprimable (fd8c350e)', async () => {
    const calls = mockApi({
      'GET /api/spaces/s1/me': me(['spaces:admin']),
      [`GET ${BASE}`]: { status: 200, body: { can_manage: true, forges: [REPO, FORGE], databases: [] } },
      [`GET ${BASE}/kinds`]: {
        status: 200,
        body: { ...KINDS, forges: [...KINDS.forges, { ...KINDS.forges[0], forge: 'github' }] },
      },
      [`PUT ${BASE}/forges/r1`]: {
        status: 400,
        body: {
          error: 'invalid_request',
          error_args: { fields: ['space_repo_outside_connection'], repo_url: 'https://github.com/acme/livres' },
        },
      },
    })
    const user = userEvent.setup()
    renderSection()
    const row = (await screen.findByText('depot')).closest('tr')!
    expect(within(row).getByText('Dépôt de l’espace')).toBeInTheDocument()
    expect(within(row).queryByRole('button', { name: 'Supprimer la connexion Dépôt' })).toBeNull()
    expect(screen.getByRole('button', { name: 'Supprimer la connexion Forge A' })).toBeInTheDocument()

    await user.click(within(row).getByRole('button', { name: 'Modifier la connexion Dépôt' }))
    const dialog = screen.getByRole('dialog', { name: 'Modifier la connexion Dépôt' })
    expect(within(dialog).getByText(i18n.t('spaceConnectionRepoNote'))).toBeInTheDocument()
    expect(within(dialog).queryByLabelText('Jeton de flux GitLab (facultatif)')).toBeNull()
    const url = within(dialog).getByLabelText('URL de la forge ou de l’organisation')
    await user.clear(url)
    await user.type(url, 'https://forge-b.example.org')
    await user.type(within(dialog).getByLabelText("Jeton d'accès personnel"), 'jeton-b')
    await user.click(within(dialog).getByRole('button', { name: 'Enregistrer' }))
    expect(await within(dialog).findByRole('alert')).toHaveTextContent(
      'Cette connexion sert le dépôt de l’espace (https://github.com/acme/livres) : son adresse doit rester celle de la forge du dépôt.',
    )
    const put = calls.find((c) => c.method === 'PUT')
    expect(JSON.parse(put?.body ?? '{}')).toEqual({
      label: 'Dépôt',
      url: 'https://forge-b.example.org',
      secret: 'jeton-b',
    })
  })

  it('GitLab : l’administrateur pose, garde ou retire le jeton de flux, jamais relu (fd8c350e)', async () => {
    const calls = mockApi({
      'GET /api/spaces/s1/me': me(['spaces:admin']),
      [`GET ${BASE}`]: listed(true),
      [`GET ${BASE}/kinds`]: { status: 200, body: KINDS },
      [`PUT ${BASE}/forges/f1`]: { status: 200, body: FORGE },
    })
    const user = userEvent.setup()
    renderSection()
    await user.click(await screen.findByRole('button', { name: 'Modifier la connexion Forge A' }))
    let dialog = screen.getByRole('dialog', { name: 'Modifier la connexion Forge A' })
    const feed = within(dialog).getByLabelText('Jeton de flux GitLab (facultatif)')
    expect(feed).toHaveAttribute('type', 'password')
    expect(feed).toHaveValue('')
    expect(within(dialog).getByText(i18n.t('spaceConnectionFeedTokenKeep'))).toBeInTheDocument()
    await user.type(feed, 'glft-nouveau')
    await user.click(within(dialog).getByRole('button', { name: 'Enregistrer' }))
    await waitFor(() => expect(screen.queryByRole('dialog')).toBeNull())
    const puts = () => calls.filter((c) => c.method === 'PUT').map((c) => JSON.parse(c.body ?? '{}'))
    expect(puts()[0]).toEqual({
      label: 'Forge A',
      url: 'https://forge-a.example.org',
      secret: '',
      feed_secret: 'glft-nouveau',
      remove_feed_secret: false,
    })

    await user.click(screen.getByRole('button', { name: 'Modifier la connexion Forge A' }))
    dialog = screen.getByRole('dialog', { name: 'Modifier la connexion Forge A' })
    await user.click(within(dialog).getByLabelText('Retirer le jeton de flux'))
    expect(within(dialog).getByLabelText('Jeton de flux GitLab (facultatif)')).toBeDisabled()
    await user.click(within(dialog).getByRole('button', { name: 'Enregistrer' }))
    await waitFor(() => expect(puts()).toHaveLength(2))
    expect(puts()[1]).toMatchObject({ feed_secret: '', remove_feed_secret: true })
  })

  it('GitLab : le jeton de flux se saisit dès la création de la forge (fd8c350e)', async () => {
    const calls = mockApi({
      'GET /api/spaces/s1/me': me(['spaces:admin']),
      [`GET ${BASE}`]: { status: 200, body: { can_manage: true, forges: [], databases: [] } },
      [`GET ${BASE}/kinds`]: {
        status: 200,
        body: { ...KINDS, forges: [{ ...KINDS.forges[0], needs_feed_token: true }] },
      },
      [`POST ${BASE}/forges`]: { status: 201, body: FORGE },
    })
    const user = userEvent.setup()
    renderSection()
    await user.click(await screen.findByRole('button', { name: 'Ajouter une forge GitLab' }))
    const dialog = screen.getByRole('dialog', { name: 'Nouvelle connexion GitLab' })
    await user.type(within(dialog).getByLabelText('Libellé'), 'Forge A')
    await user.type(within(dialog).getByLabelText("Jeton d'accès personnel"), 'jeton-a')
    await user.type(within(dialog).getByLabelText('Jeton de flux GitLab (facultatif)'), 'glft-a')
    expect(within(dialog).queryByLabelText('Retirer le jeton de flux')).toBeNull()
    await user.click(within(dialog).getByRole('button', { name: 'Enregistrer' }))
    await waitFor(() => expect(calls.some((c) => c.method === 'POST')).toBe(true))
    const post = calls.find((c) => c.method === 'POST')
    expect(JSON.parse(post?.body ?? '{}')).toMatchObject({ forge: 'gitlab', secret: 'jeton-a', feed_secret: 'glft-a' })
  })
})

describe('SpaceConnectionsSection — connexions d’API (ticket 06e4a2f2)', () => {
  const manage = (extra: Record<string, Reply> = {}) =>
    mockApi({
      'GET /api/spaces/s1/me': me(['spaces:admin']),
      [`GET ${BASE}`]: listed(true),
      [`GET ${BASE}/kinds`]: { status: 200, body: KINDS },
      ...extra,
    })
  const sent = (calls: Call[], method: string, path: string) =>
    JSON.parse(calls.find((c) => c.method === method && c.path === path)?.body ?? '{}') as Record<string, unknown>
  const openNew = async (user: ReturnType<typeof userEvent.setup>) => {
    await user.click(await screen.findByRole('button', { name: 'Ajouter une connexion d’API' }))
    return screen.getByRole('dialog', { name: 'Nouvelle connexion d’API' })
  }

  it('liste les connexions d’API : libellé, slug, adresse de base, mode, imports qui la citent', async () => {
    manage()
    renderSection()
    expect(await screen.findByRole('heading', { name: 'API' })).toBeInTheDocument()
    const row = (await screen.findByText('api-pays')).closest('tr')!
    expect(row).toHaveTextContent('API pays')
    expect(row).toHaveTextContent('https://api.example.org/v1')
    expect(row).toHaveTextContent('Jeton (Bearer)')
    expect(row).toHaveTextContent('Citée par 2 imports publiés')
    const oauth = screen.getByText('client-pays').closest('tr')!
    expect(oauth).toHaveTextContent('Client OAuth2 (client credentials)')
    expect(oauth).toHaveTextContent('Citée par 1 import publié')
    // Le secret ne se relit jamais : rien n'en est montré.
    expect(row).not.toHaveTextContent('***')
  })

  it('sans connexion d’API : le dit, et l’administrateur peut en ajouter une', async () => {
    mockApi({
      'GET /api/spaces/s1/me': me(['spaces:admin']),
      [`GET ${BASE}`]: { status: 200, body: { can_manage: true, forges: [], databases: [], apis: [] } },
      [`GET ${BASE}/kinds`]: { status: 200, body: KINDS },
    })
    renderSection()
    expect(await screen.findByText('Aucune connexion d’API dans cet espace.')).toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Ajouter une connexion d’API' })).toBeInTheDocument()
  })

  it('l’administrateur crée une connexion Bearer ; le secret saisi ne part qu’à la création', async () => {
    const calls = manage({ [`POST ${BASE}/apis`]: { status: 201, body: API } })
    const user = userEvent.setup()
    renderSection()
    const dialog = await openNew(user)
    await user.type(within(dialog).getByLabelText('Libellé'), 'API pays')
    await user.type(within(dialog).getByLabelText('Adresse de base'), ' https://api.example.org/v1 ')
    expect(within(dialog).getByLabelText('Authentification')).toHaveValue('bearer')
    // Un jeton Bearer n'a pas de réglage non secret ni d'identifiant.
    expect(within(dialog).queryByRole('group')).toBeNull()
    expect(within(dialog).queryByLabelText('Identifiant')).toBeNull()
    const secret = within(dialog).getByLabelText('Jeton')
    expect(secret).toHaveAttribute('type', 'password')
    // À la création, aucun secret en place à garder.
    expect(within(dialog).queryByText(i18n.t('spaceConnectionSecretKeep'))).toBeNull()
    await user.type(secret, SECRET)
    await user.click(within(dialog).getByRole('button', { name: 'Enregistrer' }))
    await waitFor(() => expect(calls.some((c) => c.method === 'POST' && c.path === `${BASE}/apis`)).toBe(true))
    expect(sent(calls, 'POST', `${BASE}/apis`)).toEqual({
      label: 'API pays',
      slug: 'api-pays',
      base_url: 'https://api.example.org/v1',
      auth_mode: 'bearer',
      auth: null,
      identifier: '',
      secret: SECRET,
    })
    await waitFor(() => expect(screen.queryByRole('dialog')).toBeNull())
    expect(calls.filter((c) => c.body?.includes(SECRET)).map((c) => `${c.method} ${c.path}`)).toEqual([`POST ${BASE}/apis`])
    expect(document.body.textContent).not.toContain(SECRET)
  })

  it('clé d’API : le nom est exigé sous le champ ; seuls les réglages du mode partent', async () => {
    const calls = manage({ [`POST ${BASE}/apis`]: { status: 201, body: API } })
    const user = userEvent.setup()
    renderSection()
    const dialog = await openNew(user)
    await user.type(within(dialog).getByLabelText('Libellé'), 'Clé pays')
    await user.type(within(dialog).getByLabelText('Adresse de base'), 'https://api.example.org')
    // Un réglage d'OAuth2 saisi puis abandonné ne suit pas la clé d'API.
    await user.selectOptions(within(dialog).getByLabelText('Authentification'), 'oauth2')
    await user.type(within(dialog).getByLabelText('Adresse du jeton'), 'https://auth.example.org/oauth/token')
    await user.selectOptions(within(dialog).getByLabelText('Authentification'), 'apikey')
    const key = within(dialog).getByRole('group', { name: 'Clé d’API : où l’envoyer' })
    expect(within(key).getByRole('alert')).toHaveTextContent('Nom de l’en-tête : obligatoire pour ce mode.')
    expect(within(dialog).queryByLabelText('Identifiant')).toBeNull()
    // Un champ à corriger : « Enregistrer » ne part pas.
    expect(within(dialog).getByRole('button', { name: 'Enregistrer' })).toBeDisabled()
    expect(calls.some((c) => c.method === 'POST')).toBe(false)
    await user.type(within(key).getByLabelText('Nom de l’en-tête'), 'X-API-Key')
    expect(within(key).queryByRole('alert')).toBeNull()
    await user.type(within(dialog).getByLabelText('Clé d’API'), SECRET)
    await user.click(within(dialog).getByRole('button', { name: 'Enregistrer' }))
    await waitFor(() => expect(calls.some((c) => c.method === 'POST' && c.path === `${BASE}/apis`)).toBe(true))
    expect(sent(calls, 'POST', `${BASE}/apis`)).toEqual({
      label: 'Clé pays',
      slug: 'cle-pays',
      base_url: 'https://api.example.org',
      auth_mode: 'apikey',
      auth: { name: 'X-API-Key', location: 'header' },
      identifier: '',
      secret: SECRET,
    })
  })

  it('client OAuth2 : adresse du jeton exigée, identifiant et secret du client saisis ensemble', async () => {
    const calls = manage({ [`POST ${BASE}/apis`]: { status: 201, body: OAUTH } })
    const user = userEvent.setup()
    renderSection()
    const dialog = await openNew(user)
    await user.type(within(dialog).getByLabelText('Libellé'), 'Client pays')
    await user.type(within(dialog).getByLabelText('Adresse de base'), 'https://api.example.org')
    await user.selectOptions(within(dialog).getByLabelText('Authentification'), 'oauth2')
    const oauth = within(dialog).getByRole('group', { name: 'Client OAuth2 : obtention du jeton' })
    expect(within(oauth).getByRole('alert')).toHaveTextContent('Adresse du jeton : obligatoire pour ce mode.')
    await user.type(within(oauth).getByLabelText('Adresse du jeton'), 'https://auth.example.org/oauth/token')
    await user.type(within(oauth).getByLabelText('Portée (scope)'), 'pays:lire')
    expect(within(oauth).getByLabelText('Envoi de l’identifiant du client')).toHaveValue('basic')
    await user.type(within(dialog).getByLabelText('Identifiant du client'), 'client-1')
    const secret = within(dialog).getByLabelText('Secret du client')
    expect(secret).toHaveAttribute('type', 'password')
    await user.type(secret, SECRET)
    await user.click(within(dialog).getByRole('button', { name: 'Enregistrer' }))
    await waitFor(() => expect(calls.some((c) => c.method === 'POST' && c.path === `${BASE}/apis`)).toBe(true))
    expect(sent(calls, 'POST', `${BASE}/apis`)).toEqual({
      label: 'Client pays',
      slug: 'client-pays',
      base_url: 'https://api.example.org',
      auth_mode: 'oauth2',
      auth: { token_url: 'https://auth.example.org/oauth/token', scope: 'pays:lire', client_auth: 'basic' },
      identifier: 'client-1',
      secret: SECRET,
    })
  })

  it('le refus de l’API à la création est dit ; rien n’est fermé', async () => {
    manage({
      [`POST ${BASE}/apis`]: { status: 400, body: { error: 'api_connection_auth_refused', error_args: { http_status: 401 } } },
    })
    const user = userEvent.setup()
    renderSection()
    const dialog = await openNew(user)
    await user.type(within(dialog).getByLabelText('Libellé'), 'API pays')
    await user.type(within(dialog).getByLabelText('Adresse de base'), 'https://api.example.org/v1')
    await user.type(within(dialog).getByLabelText('Jeton'), SECRET)
    await user.click(within(dialog).getByRole('button', { name: 'Enregistrer' }))
    expect(await within(dialog).findByRole('alert')).toHaveTextContent(
      i18n.t('errors.api_connection_auth_refused', { http_status: 401 }),
    )
    expect(screen.getByRole('dialog', { name: 'Nouvelle connexion d’API' })).toBeInTheDocument()
  })

  it('modifie sans redonner le secret ; le serveur l’exige quand l’adresse change', async () => {
    const calls = manage({
      [`PUT ${BASE}/apis/a1`]: {
        status: 400,
        body: { error: 'invalid_request', error_args: { fields: ['secret_required_new_address'] } },
      },
    })
    const user = userEvent.setup()
    renderSection()
    await user.click(await screen.findByRole('button', { name: 'Modifier la connexion API pays' }))
    const dialog = screen.getByRole('dialog', { name: 'Modifier la connexion API pays' })
    expect(within(dialog).getByText(i18n.t('spaceConnectionSecretKeep'))).toBeInTheDocument()
    expect(within(dialog).getByLabelText('Jeton')).toHaveValue('')
    expect(within(dialog).getByLabelText('Authentification')).toHaveValue('bearer')
    const base = within(dialog).getByLabelText('Adresse de base')
    expect(base).toHaveValue('https://api.example.org/v1')
    await user.clear(base)
    await user.type(base, 'https://api.example.org/v2')
    await user.click(within(dialog).getByRole('button', { name: 'Enregistrer' }))
    expect(await within(dialog).findByRole('alert')).toHaveTextContent(i18n.t('fields.secret_required_new_address'))
    expect(sent(calls, 'PUT', `${BASE}/apis/a1`)).toEqual({
      label: 'API pays',
      base_url: 'https://api.example.org/v2',
      auth_mode: 'bearer',
      auth: null,
      identifier: '',
      secret: '',
    })
  })

  it('changer de mode à la modification : le secret en place ne sert plus, l’identifiant se saisit avec le nouveau', async () => {
    const calls = manage({ [`PUT ${BASE}/apis/a1`]: { status: 200, body: { ...API, auth_mode: 'basic' } } })
    const user = userEvent.setup()
    renderSection()
    await user.click(await screen.findByRole('button', { name: 'Modifier la connexion API pays' }))
    const dialog = screen.getByRole('dialog', { name: 'Modifier la connexion API pays' })
    await user.selectOptions(within(dialog).getByLabelText('Authentification'), 'basic')
    expect(within(dialog).queryByText(i18n.t('spaceConnectionSecretKeep'))).toBeNull()
    await user.type(within(dialog).getByLabelText('Identifiant'), 'lecteur')
    await user.type(within(dialog).getByLabelText('Mot de passe'), SECRET)
    await user.click(within(dialog).getByRole('button', { name: 'Enregistrer' }))
    await waitFor(() => expect(screen.queryByRole('dialog')).toBeNull())
    expect(sent(calls, 'PUT', `${BASE}/apis/a1`)).toEqual({
      label: 'API pays',
      base_url: 'https://api.example.org/v1',
      auth_mode: 'basic',
      auth: null,
      identifier: 'lecteur',
      secret: SECRET,
    })
  })

  it('l’OAuth2 enregistré se relit dans le formulaire ; l’identifiant se garde avec le secret', async () => {
    manage()
    const user = userEvent.setup()
    renderSection()
    await user.click(await screen.findByRole('button', { name: 'Modifier la connexion Client pays' }))
    const dialog = screen.getByRole('dialog', { name: 'Modifier la connexion Client pays' })
    expect(within(dialog).getByLabelText('Adresse du jeton')).toHaveValue('https://auth.example.org/oauth/token')
    expect(within(dialog).getByLabelText('Identifiant du client')).toHaveValue('')
    expect(within(dialog).getByText(i18n.t('spaceApiIdentifierKeep'))).toBeInTheDocument()
  })

  it('« Tester » interroge le serveur ; la suppression refusée nomme les imports qui la citent', async () => {
    const imports = 'pays / Depuis l’API (main), livres / Catalogue (main)'
    const calls = manage({
      [`POST ${BASE}/apis/a1/test`]: { status: 200, body: API },
      [`DELETE ${BASE}/apis/a1`]: { status: 409, body: { error: 'connection_used_by_imports', error_args: { count: 2, imports } } },
    })
    const user = userEvent.setup()
    renderSection()
    await user.click(await screen.findByRole('button', { name: 'Tester la connexion API pays' }))
    await waitFor(() => expect(calls.some((c) => c.method === 'POST' && c.path === `${BASE}/apis/a1/test`)).toBe(true))
    await user.click(screen.getByRole('button', { name: 'Supprimer la connexion API pays' }))
    expect(calls.some((c) => c.method === 'DELETE')).toBe(false)
    await user.click(screen.getByRole('button', { name: 'Confirmer la suppression' }))
    await waitFor(() => expect(calls.some((c) => c.method === 'DELETE' && c.path === `${BASE}/apis/a1`)).toBe(true))
    const alert = await screen.findByRole('alert')
    expect(alert).toHaveTextContent(i18n.t('errors.connection_used_by_imports', { count: 2, imports }))
    expect(alert).toHaveTextContent('livres / Catalogue (main)')
  })

  it('supprime une connexion d’API qu’aucun import ne cite, après confirmation', async () => {
    const calls = manage({ [`DELETE ${BASE}/apis/a2`]: { status: 204, body: null } })
    const user = userEvent.setup()
    renderSection()
    await user.click(await screen.findByRole('button', { name: 'Supprimer la connexion Client pays' }))
    await user.click(screen.getByRole('button', { name: 'Confirmer la suppression' }))
    await waitFor(() => expect(calls.some((c) => c.method === 'DELETE' && c.path === `${BASE}/apis/a2`)).toBe(true))
  })

  it('qui déclare des sources voit et teste les connexions d’API, sans les gérer', async () => {
    const calls = mockApi({
      'GET /api/spaces/s1/me': me(['sources:declare']),
      [`GET ${BASE}`]: listed(false),
      [`POST ${BASE}/apis/a2/test`]: { status: 200, body: OAUTH },
    })
    const user = userEvent.setup()
    renderSection()
    const row = (await screen.findByText('client-pays')).closest('tr')!
    expect(row).toHaveTextContent('https://api.example.org')
    expect(within(row).queryByRole('button', { name: /Modifier|Supprimer/ })).toBeNull()
    expect(screen.queryByRole('button', { name: 'Ajouter une connexion d’API' })).toBeNull()
    await user.click(within(row).getByRole('button', { name: 'Tester la connexion Client pays' }))
    await waitFor(() => expect(calls.some((c) => c.method === 'POST' && c.path === `${BASE}/apis/a2/test`)).toBe(true))
  })
})

describe('SpaceConnectionsSection — partagées ou personnelles (afb659c1)', () => {
  const session = (capabilities: string[]) => ({
    status: 200,
    body: { bootstrap_required: false, authenticated: true, user: null, capabilities },
  })
  const mount = (capabilities: string[]) => {
    mockApi({
      'GET /api/session': session(capabilities),
      'GET /api/spaces/s1/me': me(['sources:declare']),
      [`GET ${BASE}`]: listed(false),
    })
    renderSection()
  }

  it('dit que les connexions sont partagées, avec un lien vers la page des connexions personnelles', async () => {
    mount(['connections:read'])
    expect(await screen.findByText(/Les connexions de l’espace sont partagées/)).toHaveTextContent(
      'Chacun peut aussi déclarer ses connexions personnelles pour cet espace',
    )
    expect(await screen.findByRole('link', { name: 'Forges et connexions' })).toHaveAttribute('href', '/forges')
  })

  it('sans le droit de lire ses connexions : le texte reste, sans lien', async () => {
    mount([])
    expect(await screen.findByText(/Les connexions de l’espace sont partagées/)).toBeInTheDocument()
    expect(screen.queryByRole('link')).toBeNull()
  })
})
