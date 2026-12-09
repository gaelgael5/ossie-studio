import { render, screen, waitFor } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { MemoryRouter, Route, Routes } from 'react-router-dom'
import { afterEach, describe, expect, it, vi } from 'vitest'
import i18n from '../i18n'
import { WorkspaceProvider } from '../workspace'
import { SpaceDetailPage } from './SpaceDetailPage'

// Ticket 86597a46 : sans branche regardée enregistrée, la fiche de l'espace retient la même
// branche de repli que WorkspaceProvider et affiche « Mon brouillon » et « Versions ».

const MAIN = { id: 'b1', label: 'main', slug: 'main', kind: 'base', git_ref: 'main' }
const WORK = { id: 'b2', label: 'work/alice', slug: 'work-alice', kind: 'child', git_ref: 'work/alice' }
const SPACE = { id: 's1', name: 'Espace', slug: 'espace', connection_id: 'c1', repo_url: 'u', last_probe_status: null, last_probe_at: null }

afterEach(() => {
  vi.unstubAllGlobals()
  localStorage.clear()
})

function stub(branches: unknown[], viewed: string | null): string[] {
  const calls: string[] = []
  vi.stubGlobal('fetch', vi.fn((path: string, init?: RequestInit) => {
    const method = init?.method ?? 'GET'
    calls.push(`${method} ${path}`)
    let body: unknown = {}
    if (path === '/api/session') body = { bootstrap_required: false, authenticated: true, user: { email: 'a@b.fr', role: 'admin' }, capabilities: ['spaces:read'] }
    else if (path === '/api/spaces') body = { spaces: [SPACE] }
    else if (path === '/api/spaces/s1/branches') body = { branches, viewed_branch_id: viewed }
    else if (path === '/api/spaces/s1/teams') body = { teams: [] }
    else if (path.endsWith('/versions') && method === 'GET') body = { versions: [] }
    else if (path.endsWith('/versions')) body = { number: 1, commit: 'abc', already_exists: false }
    else if (path.endsWith('/draft')) body = { count: 0, items: [] }
    return Promise.resolve({ ok: true, status: 200, text: () => Promise.resolve(JSON.stringify(body)) })
  }))
  return calls
}

function renderPage({ withWorkspace = false } = {}) {
  const page = (
    <Routes>
      <Route path="/spaces/:spaceId" element={<SpaceDetailPage />} />
    </Routes>
  )
  render(
    <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
      <MemoryRouter initialEntries={['/spaces/s1']}>{withWorkspace ? <WorkspaceProvider>{page}</WorkspaceProvider> : page}</MemoryRouter>
    </QueryClientProvider>,
  )
}

async function shownBranch(): Promise<string | undefined> {
  const select = (await screen.findByLabelText('Branche regardée')) as HTMLSelectElement
  return select.value
}

describe('SpaceDetailPage : aucune branche regardée enregistrée', () => {
  it('espace à une seule branche : « Mon brouillon » et « Versions » portent sur elle, et l’on peut enregistrer une version', async () => {
    await i18n.changeLanguage('fr')
    const calls = stub([MAIN], null)
    renderPage()
    expect(await shownBranch()).toBe('b1')
    expect(await screen.findByRole('heading', { name: 'Versions' })).toBeInTheDocument()
    expect(screen.getByRole('heading', { name: 'Mon brouillon' })).toBeInTheDocument()
    await waitFor(() => expect(calls).toContain('GET /api/spaces/s1/branches/b1/draft'))
    await userEvent.type(screen.getByLabelText('Libellé de la version'), 'v1')
    await userEvent.click(screen.getByRole('button', { name: 'Enregistrer une version' }))
    await waitFor(() => expect(calls).toContain('POST /api/spaces/s1/branches/b1/versions'))
    // Rien n'est enregistré sans geste de la personne.
    expect(calls.some((c) => c.startsWith('PUT'))).toBe(false)
  })

  it('plusieurs branches, espace courant : la branche montrée est celle que WorkspaceProvider retient (mémorisée)', async () => {
    await i18n.changeLanguage('fr')
    localStorage.setItem('ossie.space', 's1')
    localStorage.setItem('ossie.branch', 'b2')
    const calls = stub([MAIN, WORK], null)
    renderPage({ withWorkspace: true })
    await waitFor(async () => expect(await shownBranch()).toBe('b2'))
    await waitFor(() => expect(calls).toContain('GET /api/spaces/s1/branches/b2/versions'))
  })

  it('plusieurs branches, hors de l’espace de travail : la première branche', async () => {
    await i18n.changeLanguage('fr')
    const calls = stub([WORK, MAIN], null)
    renderPage()
    expect(await shownBranch()).toBe('b2')
    await waitFor(() => expect(calls).toContain('GET /api/spaces/s1/branches/b2/versions'))
  })

  it('branche regardée enregistrée puis supprimée : même repli que sans branche enregistrée', async () => {
    await i18n.changeLanguage('fr')
    const calls = stub([MAIN, WORK], 'disparue')
    renderPage()
    expect(await shownBranch()).toBe('b1')
    expect(await screen.findByRole('heading', { name: 'Versions' })).toBeInTheDocument()
    await waitFor(() => expect(calls).toContain('GET /api/spaces/s1/branches/b1/versions'))
    expect(calls.some((c) => c.includes('disparue'))).toBe(false)
  })

  it('choisir une autre branche l’enregistre', async () => {
    await i18n.changeLanguage('fr')
    const calls = stub([MAIN, WORK], null)
    renderPage()
    await userEvent.selectOptions(await screen.findByLabelText('Branche regardée'), 'b2')
    await waitFor(() => expect(calls).toContain('PUT /api/spaces/s1/branches/viewed'))
  })

  it('branche regardée enregistrée et valide : elle fait foi', async () => {
    await i18n.changeLanguage('fr')
    const calls = stub([MAIN, WORK], 'b2')
    renderPage()
    expect(await shownBranch()).toBe('b2')
    await waitFor(() => expect(calls).toContain('GET /api/spaces/s1/branches/b2/versions'))
  })
})
