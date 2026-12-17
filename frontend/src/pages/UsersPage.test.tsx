import { render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { MemoryRouter } from 'react-router-dom'
import { afterEach, describe, expect, it, vi } from 'vitest'
import i18n from '../i18n'
import { UsersPage } from './UsersPage'
import { stubSessionFetch } from '../sessionStub'

// Ticket 6b4f9048 : « + Créer une équipe… » en deux appels ; ce qui a été créé se voit,
// même quand le rattachement qui suit échoue.

const USER = {
  id: 'u1', email: 'camille@example.org', display_name: 'Camille', is_oidc: false, last_login_at: null,
  profile_id: null, profile_pinned: false, teams: [], space_rights: [],
}
const DATA = { id: 't-data', name: 'Data', slug: 'data', origin: 'manual' }

type Reply = { status: number; body: unknown }

function setup({ create, attach }: { create: Reply; attach: Reply }): string[] {
  const calls: string[] = []
  let created = false
  stubSessionFetch('fetch', vi.fn((path: string, init?: RequestInit) => {
    const method = init?.method ?? 'GET'
    calls.push(`${method} ${path.split('?')[0]}`)
    let reply: Reply = { status: 200, body: {} }
    if (method === 'POST' && path === '/api/teams') {
      reply = create
      created = create.status < 400
    } else if (method === 'POST' && path === '/api/users/u1/teams') reply = attach
    else if (path === '/api/teams') reply = { status: 200, body: { teams: created ? [{ ...DATA, members: 0 }] : [] } }
    else if (path.startsWith('/api/users')) reply = { status: 200, body: { users: [USER], total: 1 } }
    else if (path === '/api/profiles') reply = { status: 200, body: { profiles: [] } }
    return Promise.resolve({ ok: reply.status < 400, status: reply.status, text: () => Promise.resolve(JSON.stringify(reply.body)) })
  }))
  render(
    <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
      <MemoryRouter>
        <UsersPage />
      </MemoryRouter>
    </QueryClientProvider>,
  )
  return calls
}

const createTeam = async (name: string | null) => {
  vi.spyOn(window, 'prompt').mockReturnValue(name)
  await userEvent.selectOptions(await screen.findByLabelText('Ajouter une équipe…'), '__create__')
}
const teamOptions = (label: string) => within(screen.getByLabelText(label)).queryAllByRole('option').map((o) => o.textContent)

afterEach(() => {
  vi.unstubAllGlobals()
  vi.restoreAllMocks()
})

describe('UsersPage : « + Créer une équipe… »', () => {
  it('création réussie, rattachement en échec : l’erreur s’affiche et l’équipe créée est proposée et filtrable', async () => {
    await i18n.changeLanguage('fr')
    setup({ create: { status: 201, body: DATA }, attach: { status: 404, body: { error: 'user_not_found' } } })
    await createTeam('Data')
    expect(await screen.findByRole('alert')).toBeInTheDocument()
    await waitFor(() => expect(teamOptions('Ajouter une équipe…')).toContain('Data'))
    expect(teamOptions('Filtrer par équipe')).toContain('Data')
  })

  it('les deux appels réussissent : la personne est rattachée et l’équipe paraît', async () => {
    await i18n.changeLanguage('fr')
    const calls = setup({ create: { status: 201, body: DATA }, attach: { status: 200, body: { ok: true } } })
    await createTeam('Data')
    await waitFor(() => expect(calls).toContain('POST /api/users/u1/teams'))
    await waitFor(() => expect(teamOptions('Filtrer par équipe')).toContain('Data'))
    expect(screen.queryByRole('alert')).toBeNull()
  })

  it('création refusée : l’erreur s’affiche, aucun rattachement n’est tenté', async () => {
    await i18n.changeLanguage('fr')
    const calls = setup({ create: { status: 403, body: { error: 'forbidden' } }, attach: { status: 200, body: { ok: true } } })
    await createTeam('Data')
    expect(await screen.findByRole('alert')).toBeInTheDocument()
    expect(calls).not.toContain('POST /api/users/u1/teams')
  })

  it('rattachement refusé faute du droit de gérer les profils : le refus du serveur s’affiche en clair (ticket a3d3957d)', async () => {
    await i18n.changeLanguage('fr')
    setup({ create: { status: 201, body: DATA }, attach: { status: 403, body: { error: 'grant_needs_profiles_write' } } })
    await createTeam('Data')
    expect(await screen.findByRole('alert')).toHaveTextContent('le droit de gérer les profils')
  })

  it('nom déjà pris : demande le rattachement silencieux à l’équipe existante (décision de Gael, ticket acf2b3cc)', async () => {
    await i18n.changeLanguage('fr')
    const calls = setup({
      create: { status: 200, body: { ...DATA, created: false } },
      attach: { status: 200, body: { ok: true } },
    })
    await createTeam('Data')
    await waitFor(() => expect(calls).toContain('POST /api/users/u1/teams'))
    const sent = vi
      .mocked(fetch)
      .mock.calls.find(([path, init]) => path === '/api/teams' && init?.method === 'POST')
    expect(JSON.parse(String(sent?.[1]?.body))).toMatchObject({ name: 'Data', reuse_existing: true })
    expect(screen.queryByRole('alert')).toBeNull()
  })

  it('saisie du nom annulée : aucune requête', async () => {
    await i18n.changeLanguage('fr')
    const calls = setup({ create: { status: 201, body: DATA }, attach: { status: 200, body: { ok: true } } })
    await createTeam(null)
    expect(calls.some((c) => c.startsWith('POST'))).toBe(false)
  })
})

describe('UsersPage : libellé des équipes (décision de Gael, ticket 9b3c392d)', () => {
  it('affiche le libellé de l’équipe, pas la valeur du claim, dans la liste et les choix', async () => {
    await i18n.changeLanguage('fr')
    const team = { id: 't-oidc', name: 'grp-data', label: 'Données', slug: 'grp-data', origin: 'oidc' }
    const member = { ...USER, teams: [{ id: 't-oidc', name: 'grp-data', label: 'Données', origin: 'oidc' }] }
    stubSessionFetch('fetch', vi.fn((path: string) => {
      let body: unknown = {}
      if (path === '/api/teams') body = { teams: [team] }
      else if (path.startsWith('/api/users')) body = { users: [member], total: 1 }
      else if (path === '/api/profiles') body = { profiles: [] }
      return Promise.resolve({ ok: true, status: 200, text: () => Promise.resolve(JSON.stringify(body)) })
    }))
    render(
      <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
        <MemoryRouter>
          <UsersPage />
        </MemoryRouter>
      </QueryClientProvider>,
    )
    // Dans la liste des équipes de la personne (puce), et non sous la valeur du claim.
    const chip = await screen.findByText('Données', { selector: 'li' })
    expect(chip.closest('tr')).not.toBeNull()
    expect(screen.queryByText('grp-data')).not.toBeInTheDocument()
    expect(teamOptions('Filtrer par équipe')).toContain('Données')
  })
})

describe('UsersPage : droits personnels sur un espace (ticket b698df8e)', () => {
  it('montre l’administration et la suppression d’un espace tenues en personne, à part des droits d’équipe', async () => {
    await i18n.changeLanguage('fr')
    const member = {
      ...USER,
      space_rights: [{ space_id: 's1', space_name: 'Entrepôt', profile_name: 'Lecteur', team_name: 'Data' }],
      space_personal_rights: [
        { space_id: 's1', space_name: 'Entrepôt', right: 'spaces:admin' },
        { space_id: 's1', space_name: 'Entrepôt', right: 'spaces:delete' },
      ],
    }
    stubSessionFetch('fetch', vi.fn((path: string) => {
      let body: unknown = {}
      if (path === '/api/teams') body = { teams: [] }
      else if (path.startsWith('/api/users')) body = { users: [member], total: 1 }
      else if (path === '/api/profiles') body = { profiles: [] }
      return Promise.resolve({ ok: true, status: 200, text: () => Promise.resolve(JSON.stringify(body)) })
    }))
    render(
      <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
        <MemoryRouter>
          <UsersPage />
        </MemoryRouter>
      </QueryClientProvider>,
    )
    expect(await screen.findByText('Entrepôt : Administrer l’espace (droit personnel)')).toBeInTheDocument()
    expect(screen.getByText('Entrepôt : Supprimer l’espace (droit personnel)')).toBeInTheDocument()
    expect(screen.getByText('Entrepôt : Lecteur (via Data)')).toBeInTheDocument()
  })
})
