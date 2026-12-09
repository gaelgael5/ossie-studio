import { render, screen, waitFor } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { MemoryRouter } from 'react-router-dom'
import { afterEach, describe, expect, it, vi } from 'vitest'
import i18n from '../i18n'
import { TeamsPage } from './TeamsPage'

const ADMIN = { id: 'p-admin', name: 'Administrateur', is_admin: true, capabilities: [], kind_rights: {} }

const TEAMS = {
  teams: [
    { id: 't1', name: 'grp-data', slug: 'grp-data', origin: 'oidc', profile_id: null },
    { id: 't2', name: 'Équipe à la main', slug: 'manuelle', origin: 'manual', profile_id: null },
  ],
}

function mockApi() {
  vi.stubGlobal(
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
  it('ne propose pas de renommer une équipe venue de l’annuaire (ticket 9b3c392d)', async () => {
    mockApi()
    const client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
    render(
      <QueryClientProvider client={client}>
        <MemoryRouter>
          <TeamsPage />
        </MemoryRouter>
      </QueryClientProvider>,
    )
    await waitFor(() => expect(screen.getByText('Équipe à la main')).toBeInTheDocument())
    const [oidc, manual] = screen.getAllByRole('button', { name: 'Renommer' })
    expect(oidc).toBeDisabled()
    expect(oidc).toHaveAttribute('title', expect.stringContaining('claim OIDC'))
    expect(manual).toBeEnabled()
  })

  it('profil Administrateur refusé à une équipe d’inscription : le refus du serveur s’affiche (ticket ffdb14e7)', async () => {
    await i18n.changeLanguage('fr')
    vi.stubGlobal(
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
