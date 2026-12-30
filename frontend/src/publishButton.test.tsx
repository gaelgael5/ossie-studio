import { render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { MemoryRouter } from 'react-router'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import i18n from './i18n'
import { App } from './App'
import { refreshAfterDraftWrite } from './draftRefresh'

// « Publier (N) » dans la barre du haut (epic « Démarrer et publier sans aide », ticket 3) :
// un bouton visible sur toutes les pages, et plus une ligne du menu de l'utilisateur.
// L'application entière est montée : il dépend de l'espace choisi et du brouillon.

const CAPS = ['spaces:read', 'definitions:read', 'referentiels:read', 'remarks:use']
const PUBLISH = '/spaces/s1/branches/b1/publish'

/** `count` : le nombre de modifications, relu à chaque lecture du brouillon. */
function open(path: string, count: () => number) {
  const routes: Partial<Record<string, () => unknown>> = {
    '/api/session': () => ({
      bootstrap_required: false, authenticated: true, user: { email: 'lea@example.org', role: 'user' },
      capabilities: CAPS, space_capabilities: [], is_admin: false,
    }),
    '/api/spaces': () => ({
      spaces: [
        {
          id: 's1', name: 'Boutique', slug: 'boutique', connection_id: 'c1',
          repo_url: 'https://git.example.com/acme/boutique.git', last_probe_status: 'valid',
          last_probe_at: null, created_at: '2026-01-01T00:00:00Z', my_rights: [],
        },
      ],
    }),
    '/api/spaces/s1/branches': () => ({
      branches: [{ id: 'b1', label: 'Principale', slug: 'principale', kind: 'base', git_ref: 'work/principale' }],
      viewed_branch_id: 'b1',
    }),
    '/api/spaces/s1/branches/b1/draft': () => ({ count: count(), revision: 1, changed_upstream_count: 0, objects: [] }),
    '/api/spaces/s1/me': () => ({ capabilities: CAPS }),
    '/api/me/secrets': () => ({ secrets: [] }),
    '/api/me/bienvenue': () => ({ show: false, domain: null, spaces: [] }),
  }
  vi.stubGlobal('fetch', vi.fn(async (input: string) => {
    const route = routes[String(input)]
    const body = route ? route() : { error: 'not_found' }
    return { ok: !!route, status: route ? 200 : 404, text: () => Promise.resolve(JSON.stringify(body)) }
  }))
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  render(
    <QueryClientProvider client={client}>
      <MemoryRouter initialEntries={[path]}>
        <App />
      </MemoryRouter>
    </QueryClientProvider>,
  )
  return client
}

const bar = () => screen.findByRole('navigation', { name: 'Ossie Studio' })

beforeEach(async () => {
  localStorage.clear()
  await i18n.changeLanguage('fr')
})
afterEach(() => vi.unstubAllGlobals())

describe('« Publier (N) » dans la barre du haut', () => {
  it.each(['/', '/definitions', '/mes-secrets', '/agent-connections'])('%s : visible, vers la page de la branche', async (path) => {
    open(path, () => 12)
    expect(await within(await bar()).findByRole('link', { name: 'Publier (12)' })).toHaveAttribute('href', PUBLISH)
  })

  it('un clic ouvre la page Publier', async () => {
    open('/mes-secrets', () => 12)
    await userEvent.click(await screen.findByRole('link', { name: 'Publier (12)' }))
    expect(await screen.findByRole('heading', { level: 1, name: 'Publier mes modifications' })).toBeInTheDocument()
  })

  it('aucune modification : pas de bouton', async () => {
    open('/mes-secrets', () => 0)
    await within(await bar()).findByRole('combobox', { name: 'Espace' })
    await waitFor(() =>
      expect(vi.mocked(fetch).mock.calls.some(([url]) => url === '/api/spaces/s1/branches/b1/draft')).toBe(true),
    )
    expect(screen.queryByRole('link', { name: /^Publier/ })).not.toBeInTheDocument()
  })

  it('le menu de l’utilisateur ne propose plus « Publier », et garde les remarques', async () => {
    open('/mes-secrets', () => 12)
    await screen.findByRole('link', { name: 'Publier (12)' })
    // Le nom du bouton est l'adresse seule : la pastille du nombre n'y est plus.
    const user = screen.getByRole('button', { name: /lea@example\.org/ })
    expect(user).not.toHaveTextContent('12')
    await userEvent.click(user)
    const menu = screen.getByRole('menu')
    expect(within(menu).queryByRole('menuitem', { name: /Publier/ })).not.toBeInTheDocument()
    expect(within(menu).getByRole('menuitem', { name: 'Mes remarques' })).toBeInTheDocument()
  })

  it('une modification enregistrée : le nombre change sans recharger ; la dernière annulée, le bouton part', async () => {
    let count = 1
    const client = open('/mes-secrets', () => count)
    await screen.findByRole('link', { name: 'Publier (1)' })
    count = 2
    await refreshAfterDraftWrite(client)
    expect(await screen.findByRole('link', { name: 'Publier (2)' })).toBeInTheDocument()
    count = 0
    await refreshAfterDraftWrite(client)
    await waitFor(() => expect(screen.queryByRole('link', { name: /^Publier/ })).not.toBeInTheDocument())
  })

  it('en anglais', async () => {
    await i18n.changeLanguage('en')
    open('/mes-secrets', () => 12)
    expect(await screen.findByRole('link', { name: 'Publish (12)' })).toBeInTheDocument()
  })
})
