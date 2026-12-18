import { render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import i18n from '../i18n'
import { SpaceConnectionsSection } from './SpaceConnectionsSection'

// Connexions de l'espace (ticket bafcd5de, décisions de Gael des 17 et 18/12/2026) : qui
// administre l'espace les gère ; qui y déclare des sources les voit et les teste ; le
// secret se saisit et ne se relit jamais.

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
      <SpaceConnectionsSection spaceId="s1" />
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
  body: { can_manage: canManage, forges: [FORGE], databases: [{ ...DATABASE, params }] },
})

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
