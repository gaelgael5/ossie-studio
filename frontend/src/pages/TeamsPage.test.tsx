import { render, screen, waitFor } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { MemoryRouter } from 'react-router-dom'
import { afterEach, describe, expect, it, vi } from 'vitest'
import i18n from '../i18n'
import { TeamsPage } from './TeamsPage'
import { stubSessionFetch } from '../sessionStub'

const ADMIN = { id: 'p-admin', name: 'Administrateur', is_admin: true, capabilities: [], kind_rights: {} }

const TEAMS = {
  teams: [
    { id: 't1', name: 'grp-data', slug: 'grp-data', origin: 'oidc', profile_id: null },
    { id: 't2', name: 'Équipe à la main', slug: 'manuelle', origin: 'manual', profile_id: null },
  ],
}

function mockApi() {
  stubSessionFetch(
    'fetch',
    vi.fn((path: string) => {
      const body = path === '/api/teams' ? TEAMS : { profiles: [], catalog: [] }
      return Promise.resolve({
        ok: true,
        status: 200,
        text: () => Promise.resolve(JSON.stringify(body)),
      })
    }),
  )
}

afterEach(() => vi.unstubAllGlobals())

describe('TeamsPage', () => {
  it('équipe de l’annuaire : affiche son libellé, garde la valeur du claim, se renomme (décision 9b3c392d)', async () => {
    await i18n.changeLanguage('fr')
    const calls: { method: string; path: string; body?: string }[] = []
    const labelled = {
      teams: [
        { id: 't1', name: 'grp-data', label: 'Données', slug: 'grp-data', origin: 'oidc', profile_id: null },
        { id: 't2', name: 'Équipe à la main', label: 'Équipe à la main', slug: 'manuelle', origin: 'manual', profile_id: null },
      ],
    }
    stubSessionFetch(
      'fetch',
      vi.fn((path: string, init?: RequestInit) => {
        calls.push({ method: init?.method ?? 'GET', path, body: init?.body as string | undefined })
        const body = path === '/api/teams' ? labelled : path.startsWith('/api/teams/') ? { ok: true } : { profiles: [], catalog: [] }
        return Promise.resolve({ ok: true, status: 200, text: () => Promise.resolve(JSON.stringify(body)) })
      }),
    )
    render(
      <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
        <MemoryRouter>
          <TeamsPage />
        </MemoryRouter>
      </QueryClientProvider>,
    )
    await waitFor(() => expect(screen.getByText(/Données/)).toBeInTheDocument())
    expect(screen.getByText('Valeur du claim : grp-data')).toBeInTheDocument()
    // Pas de seconde ligne pour une équipe dont le libellé est le nom.
    expect(screen.queryByText('Valeur du claim : Équipe à la main')).not.toBeInTheDocument()
    const [oidc, manual] = screen.getAllByRole('button', { name: 'Renommer' })
    expect(oidc).toBeEnabled()
    expect(oidc).toHaveAttribute('title', expect.stringContaining('« grp-data »'))
    expect(manual).toBeEnabled()
    const prompt = vi.spyOn(window, 'prompt').mockReturnValue('Data')
    await userEvent.click(oidc!)
    expect(prompt).toHaveBeenCalledWith('Nouveau nom de l’équipe', 'Données')
    await waitFor(() => expect(calls.some((c) => c.method === 'PUT' && c.path === '/api/teams/t1')).toBe(true))
    const put = calls.find((c) => c.method === 'PUT' && c.path === '/api/teams/t1')
    expect(JSON.parse(put!.body!)).toEqual({ name: 'Data' })
  })

  it('serveur sans libellé : le nom est affiché (repli)', async () => {
    mockApi()
    render(
      <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
        <MemoryRouter>
          <TeamsPage />
        </MemoryRouter>
      </QueryClientProvider>,
    )
    await waitFor(() => expect(screen.getAllByText(/grp-data/).length).toBeGreaterThan(0))
    expect(screen.queryByText(/Valeur du claim/)).not.toBeInTheDocument()
  })

  it('profil Administrateur refusé à une équipe d’inscription : le refus du serveur s’affiche (ticket ffdb14e7)', async () => {
    await i18n.changeLanguage('fr')
    stubSessionFetch(
      'fetch',
      vi.fn((path: string, init?: RequestInit) => {
        let reply: { status: number; body: unknown } = { status: 200, body: { profiles: [ADMIN], catalog: [] } }
        if (path === '/api/teams') reply = { status: 200, body: TEAMS }
        else if (init?.method === 'PUT' && path === '/api/teams/t2/profile')
          reply = { status: 409, body: { error: 'team_profile_admin_in_signup_config', error_args: { count: 1 } } }
        return Promise.resolve({ ok: reply.status < 400, status: reply.status, text: () => Promise.resolve(JSON.stringify(reply.body)) })
      }),
    )
    render(
      <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
        <MemoryRouter>
          <TeamsPage />
        </MemoryRouter>
      </QueryClientProvider>,
    )
    await waitFor(() => expect(screen.getAllByRole('option', { name: 'Administrateur' })).toHaveLength(2))
    await userEvent.selectOptions(screen.getAllByLabelText('Profil')[1]!, 'p-admin')
    expect(await screen.findByRole('alert')).toHaveTextContent('une inscription ne fait jamais un administrateur')
  })
})
