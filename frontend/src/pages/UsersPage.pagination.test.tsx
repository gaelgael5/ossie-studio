import { render, screen, waitFor } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { MemoryRouter } from 'react-router'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import i18n from '../i18n'
import { UsersPage } from './UsersPage'
import { stubSessionFetch } from '../sessionStub'

// Ticket G4 (epic 0dcc66bc) : quand la dernière ligne d'une page disparaît, la liste revient
// à la dernière page qui a des lignes au lieu d'afficher « Aucun utilisateur. » sans moyen
// d'en sortir.

const account = (n: number) => ({
  id: `u${n}`, email: `compte${n}@example.org`, display_name: '', is_oidc: false, last_login_at: null,
  profile_id: null, profile_pinned: false, teams: [], space_rights: [],
})

/** Un annuaire de `count` comptes ; `state.fail` fait échouer la recherche. */
function setup(state: { count: number; fail?: boolean }) {
  const offsets: number[] = []
  stubSessionFetch('fetch', vi.fn((path: string) => {
    let status = 200
    let body: unknown = {}
    if (path.startsWith('/api/users')) {
      const params = new URLSearchParams(path.split('?')[1] ?? '')
      const offset = Number(params.get('offset') ?? 0)
      const limit = Number(params.get('limit') ?? 50)
      offsets.push(offset)
      if (state.fail) {
        status = 500
        body = { error: 'internal_error' }
      } else {
        const users = Array.from({ length: Math.max(0, Math.min(limit, state.count - offset)) }, (_, i) => account(offset + i + 1))
        body = { users, total: state.count }
      }
    } else if (path === '/api/teams') body = { teams: [] }
    else if (path === '/api/profiles') body = { profiles: [] }
    return Promise.resolve({ ok: status < 400, status, text: () => Promise.resolve(JSON.stringify(body)) })
  }))
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  render(
    <QueryClientProvider client={client}>
      <MemoryRouter>
        <UsersPage />
      </MemoryRouter>
    </QueryClientProvider>,
  )
  return { client, offsets }
}

const next = () => userEvent.click(screen.getByRole('button', { name: 'Suivant' }))
const reread = (client: QueryClient) => client.invalidateQueries({ queryKey: ['users'] })

beforeEach(() => i18n.changeLanguage('fr'))
afterEach(() => vi.unstubAllGlobals())

describe('UsersPage : une page vidée par une modification', () => {
  it('la seule ligne de la page 2 disparaît : la page 1 s’affiche', async () => {
    const state = { count: 51 }
    const { client } = setup(state)
    await screen.findByText('compte1@example.org')
    await next()
    await screen.findByText('compte51@example.org')
    state.count = 50
    await reread(client)
    expect(await screen.findByText('compte1@example.org')).toBeInTheDocument()
    expect(screen.getByText('compte50@example.org')).toBeInTheDocument()
    expect(screen.queryByText('Aucun utilisateur.')).toBeNull()
    expect(screen.getByRole('button', { name: 'Précédent' })).toBeDisabled()
  })

  it('trois pages, la ligne unique de la page 3 disparaît : la page 2, pas la page 1', async () => {
    const state = { count: 101 }
    const { client } = setup(state)
    await screen.findByText('compte1@example.org')
    await next()
    await screen.findByText('compte51@example.org')
    await next()
    await screen.findByText('compte101@example.org')
    state.count = 100
    await reread(client)
    expect(await screen.findByText('compte51@example.org')).toBeInTheDocument()
    expect(screen.queryByText('compte1@example.org')).toBeNull()
  })

  it('une ligne disparaît d’une page qui en garde d’autres : la même page', async () => {
    const state = { count: 53 }
    const { client, offsets } = setup(state)
    await screen.findByText('compte1@example.org')
    await next()
    await screen.findByText('compte53@example.org')
    state.count = 52
    await reread(client)
    await waitFor(() => expect(screen.queryByText('compte53@example.org')).toBeNull())
    expect(screen.getByText('compte51@example.org')).toBeInTheDocument()
    expect(offsets.at(-1)).toBe(50)
  })

  it('aucun compte : « Aucun utilisateur. »', async () => {
    setup({ count: 0 })
    expect(await screen.findByText('Aucun utilisateur.')).toBeInTheDocument()
  })

  it('la relecture échoue : l’erreur paraît, la page reste', async () => {
    const state = { count: 51, fail: false }
    const { client, offsets } = setup(state)
    await screen.findByText('compte1@example.org')
    await next()
    await screen.findByText('compte51@example.org')
    state.fail = true
    await reread(client)
    expect(await screen.findByRole('alert')).toBeInTheDocument()
    expect(screen.getByText('compte51@example.org')).toBeInTheDocument()
    expect(offsets.at(-1)).toBe(50)
  })
})
