import { render, screen, waitFor } from '@testing-library/react'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { MemoryRouter } from 'react-router-dom'
import { afterEach, describe, expect, it, vi } from 'vitest'
import { TeamsPage } from './TeamsPage'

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
})
