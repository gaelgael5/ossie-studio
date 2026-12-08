import { render, screen, waitFor } from '@testing-library/react'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { MemoryRouter, useLocation } from 'react-router-dom'
import { afterEach, describe, expect, it, vi } from 'vitest'
import { WorkspaceProvider, useWorkspace } from './workspace'

// Un lien vers un document porte son espace (`?espace=<slug>`, 08/12/2026) : appliqué à
// l'ouverture, puis retiré de l'adresse.

function Probe() {
  const { spaceId } = useWorkspace()
  const location = useLocation()
  return <p>{`${spaceId ?? '-'} ${location.pathname}${location.search}`}</p>
}

afterEach(() => {
  vi.unstubAllGlobals()
  localStorage.clear()
})

describe('WorkspaceProvider', () => {
  it('?espace=<slug> choisit l’espace puis disparaît de l’adresse', async () => {
    localStorage.setItem('ossie.space', 's1')
    vi.stubGlobal(
      'fetch',
      vi.fn((url: string) => {
        let body: unknown = {}
        if (url === '/api/session') body = { authenticated: true, capabilities: [] }
        else if (url === '/api/spaces')
          body = {
            spaces: [
              { id: 's1', name: 'Un', slug: 'un' },
              { id: 's2', name: 'Carto pickup', slug: 'carto-pickup' },
            ],
          }
        else if (url.startsWith('/api/spaces/')) body = { branches: [], viewed_branch_id: null }
        return Promise.resolve({ ok: true, status: 200, text: () => Promise.resolve(JSON.stringify(body)) })
      }),
    )
    render(
      <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
        <MemoryRouter initialEntries={['/themes/perimetre?espace=carto-pickup&x=1']}>
          <WorkspaceProvider>
            <Probe />
          </WorkspaceProvider>
        </MemoryRouter>
      </QueryClientProvider>,
    )
    await waitFor(() => expect(screen.getByText('s2 /themes/perimetre?x=1')).toBeInTheDocument())
  })
})
