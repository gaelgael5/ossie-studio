import { act, render, screen, waitFor } from '@testing-library/react'
import { useEffect } from 'react'
import userEvent from '@testing-library/user-event'
import { QueryClient, QueryClientProvider, useQuery } from '@tanstack/react-query'
import { MemoryRouter, useLocation } from 'react-router'
import { afterEach, describe, expect, it, vi } from 'vitest'
import i18n from './i18n'
import { App } from './App'
import { IdentityBoundary } from './identityBoundary'

// Ticket a351fa03 : un onglet ne garde rien d'une personne quand une autre s'y connecte.

afterEach(() => {
  vi.unstubAllGlobals()
  localStorage.clear()
})

type Who = 'alice' | 'bob' | null

/** Le chemin affiché, relevé dans un effet. Monté après `<App />`, son effet passe après
 * ceux de l'application : quand il change, le menu de la personne s'est déjà refermé
 * pour ce changement de chemin (`Layout`, fermeture au changement de route). */
const shownPath = { current: '' }
function ShownPath() {
  const { pathname } = useLocation()
  useEffect(() => {
    shownPath.current = pathname
  }, [pathname])
  return null
}

function sessionOf(who: Who) {
  return who
    ? { bootstrap_required: false, authenticated: true, user: { email: `${who}@example.org`, role: 'user' }, capabilities: [] }
    : { bootstrap_required: false, authenticated: false, user: null }
}

const ALICE_SECRETS = {
  secrets: [{ slug: 'jeton-alice', label: 'Jeton GitHub d’Alice', category: 'github', updated_at: '2026-12-01T00:00:00Z' }],
  categories: { github: 'GitHub' },
  category_inputs: {},
}

const ALICE_SPACE = {
  id: 'sp-alice', name: 'Espace d’Alice', slug: 'espace-alice', connection_id: 'c1',
  repo_url: 'https://example.org/a.git', last_probe_status: null, last_probe_at: null,
}

describe('changement de personne dans un onglet (App)', () => {
  it('Alice se déconnecte par le menu, Bob se connecte : « Mes secrets » ne montre jamais le secret d’Alice', async () => {
    await i18n.changeLanguage('fr')
    let who: Who = 'alice'
    const calls: string[] = []
    vi.stubGlobal('fetch', vi.fn((input: string, init?: RequestInit) => {
      const method = init?.method ?? 'GET'
      calls.push(`${who ?? '-'}: ${method} ${input}`)
      const reply = (body: unknown, status = 200) =>
        Promise.resolve({ ok: status < 400, status, text: () => Promise.resolve(JSON.stringify(body)) })
      if (input === '/api/session') return reply(sessionOf(who))
      if (input === '/api/logout') { who = null; return reply({ ok: true }) }
      if (input === '/api/auth/login/analyze') return reply({ next: 'password', connectors: [] })
      if (input === '/api/login') { who = 'bob'; return reply({ user: { email: 'bob@example.org', role: 'user' } }) }
      if (input === '/api/me/secrets') {
        if (who === 'alice') return reply(ALICE_SECRETS)
        // La lecture de Bob échoue : rien ne vient remplacer ce qui serait resté en cache.
        return reply({ error: 'internal' }, 500)
      }
      if (input === '/api/me/bienvenue') return reply({ show: false, domain: null, spaces: [] })
      // Alice a un espace ; Bob n'en a aucun et ne doit jamais interroger celui d'Alice (critère 3).
      if (input === '/api/spaces') return reply({ spaces: who === 'alice' ? [ALICE_SPACE] : [] })
      if (input === '/api/spaces/sp-alice/branches')
        return reply({ branches: [{ id: 'br-alice', label: 'Travail', slug: 'travail', kind: 'work', git_ref: 'travail' }], viewed_branch_id: 'br-alice' })
      if (input === '/api/companions') return reply([])
      if (input === '/api/watches/outdated') return reply({ count: 0, watches: [] })
      if (input === '/api/auth/signup-options') return reply({ inscription: false, mot_de_passe_oublie: false })
      return reply({})
    }))
    const client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
    render(
      <QueryClientProvider client={client}>
        <MemoryRouter initialEntries={['/mes-secrets']}>
          <App />
          <ShownPath />
        </MemoryRouter>
      </QueryClientProvider>,
    )
    await screen.findByText('jeton-alice')
    await userEvent.click(screen.getByRole('button', { name: /alice@example\.org/ }))
    await userEvent.click(screen.getByRole('button', { name: 'Se déconnecter' }))
    await userEvent.type(await screen.findByLabelText('Adresse email'), 'bob@example.org')
    await userEvent.click(screen.getByRole('button', { name: 'Continuer' }))
    await userEvent.type(await screen.findByLabelText('Mot de passe'), 'motdepasse-de-bob')
    await userEvent.click(screen.getByRole('button', { name: 'Se connecter' }))
    // La navigation après la connexion est une transition : le champ « Mot de passe »
    // disparaît (la session est relue) avant que le chemin quitte `/login`, et le menu
    // ouvert entre les deux serait refermé par le changement de chemin. Le menu s'ouvre
    // donc une fois le chemin arrivé (ticket G12).
    await waitFor(() => expect(screen.queryByLabelText('Mot de passe')).toBeNull())
    await waitFor(() => expect(shownPath.current).not.toBe('/login'))
    await userEvent.click(await screen.findByRole('button', { name: /bob@example\.org/ }))
    await userEvent.click(screen.getByRole('menuitem', { name: 'Mes secrets' }))
    await waitFor(() => expect(calls).toContain('bob: GET /api/me/secrets'))
    await new Promise((r) => setTimeout(r, 300))
    expect(screen.queryByText('jeton-alice')).toBeNull()
    expect(client.getQueryData(['secrets', 'mine'])).toBeUndefined()
    expect(calls).toContain('alice: GET /api/spaces/sp-alice/branches')
    expect(calls.filter((c) => c.startsWith('bob:') && c.includes('sp-alice'))).toEqual([])
    expect(client.getQueryData(['spaces'])).toEqual({ spaces: [] })
  }, 20000)

  it('confirmation d’inscription alors qu’Alice est connectée : un seul envoi, et l’accueil de la nouvelle personne sans rien d’Alice', async () => {
    await i18n.changeLanguage('fr')
    let who: 'alice' | 'carole' = 'alice'
    const calls: string[] = []
    vi.stubGlobal('fetch', vi.fn((input: string, init?: RequestInit) => {
      const method = init?.method ?? 'GET'
      calls.push(`${who}: ${method} ${input}`)
      const reply = (body: unknown, status = 200) =>
        Promise.resolve({ ok: status < 400, status, text: () => Promise.resolve(JSON.stringify(body)) })
      if (input === '/api/session')
        return reply({ bootstrap_required: false, authenticated: true, user: { email: `${who}@example.org`, role: 'user' }, capabilities: [] })
      if (input === '/api/auth/signup/confirm') { who = 'carole'; return reply({ ok: true, email: 'carole@example.org' }) }
      if (input === '/api/me/bienvenue') return reply({ show: false, domain: null, spaces: [] })
      if (input === '/api/spaces') return reply({ spaces: who === 'alice' ? [ALICE_SPACE] : [] })
      if (input === '/api/spaces/sp-alice/branches') return reply({ branches: [], viewed_branch_id: null })
      if (input === '/api/companions') return reply([])
      if (input === '/api/watches/outdated') return reply({ count: 0, watches: [] })
      return reply({})
    }))
    const client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
    render(
      <QueryClientProvider client={client}>
        <MemoryRouter initialEntries={['/inscription/confirmer?jeton=abc']}>
          <App />
        </MemoryRouter>
      </QueryClientProvider>,
    )
    await screen.findByRole('button', { name: /alice@example\.org/ })
    await waitFor(() => expect(client.getQueryData(['spaces'])).toEqual({ spaces: [ALICE_SPACE] }))
    await userEvent.click(screen.getByRole('button', { name: 'Confirmer mon adresse' }))
    await screen.findByRole('button', { name: /carole@example\.org/ })
    await new Promise((r) => setTimeout(r, 200))
    expect(calls.filter((c) => c.endsWith('POST /api/auth/signup/confirm'))).toHaveLength(1)
    expect(screen.queryByRole('button', { name: /alice@example\.org/ })).toBeNull()
    expect(client.getQueryData(['spaces'])).toEqual({ spaces: [] })
    expect(calls.filter((c) => c.startsWith('carole:') && c.includes('sp-alice'))).toEqual([])
  }, 20000)
})

/** Montre la donnée en cache de `['secrets', 'mine']` sans jamais la relire. */
function CachedSecret() {
  const query = useQuery<string>({ queryKey: ['secrets', 'mine'], queryFn: () => new Promise(() => {}), staleTime: Infinity })
  return <p>secret : {query.data ?? 'aucun'}</p>
}

function renderBoundary(who: Who) {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  // La session est posée directement : `useSession` ne la relit pas tant qu'elle est fraîche.
  client.setQueryDefaults(['session'], { staleTime: Infinity })
  client.setQueryData(['session'], sessionOf(who))
  client.setQueryData(['secrets', 'mine'], `secret-de-${who}`)
  render(
    <QueryClientProvider client={client}>
      <IdentityBoundary>
        <CachedSecret />
      </IdentityBoundary>
    </QueryClientProvider>,
  )
  return client
}

describe('IdentityBoundary', () => {
  it('session expirée côté serveur (passage à « non connecté » sans clic) : le cache et l’espace mémorisé sont oubliés', async () => {
    localStorage.setItem('ossie.space', 'espace-alice')
    localStorage.setItem('ossie.branch', 'branche-alice')
    localStorage.setItem('ossie.companion.alice@example.org', '{"open":true}')
    const client = renderBoundary('alice')
    expect(screen.getByText('secret : secret-de-alice')).toBeInTheDocument()
    act(() => {
      client.setQueryData(['session'], sessionOf(null))
    })
    expect(await screen.findByText('secret : aucun')).toBeInTheDocument()
    expect(client.getQueryData(['secrets', 'mine'])).toBeUndefined()
    expect(localStorage.getItem('ossie.space')).toBeNull()
    expect(localStorage.getItem('ossie.branch')).toBeNull()
    // Les préférences rangées par adresse restent (critère 5).
    expect(localStorage.getItem('ossie.companion.alice@example.org')).toBe('{"open":true}')
    // La session elle-même reste lisible : l'écran de connexion en dépend.
    expect(client.getQueryData(['session'])).toEqual(sessionOf(null))
  })

  it('un autre compte connecté par-dessus (confirmation d’inscription) : rien de la personne précédente ne reste', async () => {
    localStorage.setItem('ossie.space', 'espace-alice')
    const client = renderBoundary('alice')
    act(() => {
      client.setQueryData(['session'], sessionOf('bob'))
    })
    expect(await screen.findByText('secret : aucun')).toBeInTheDocument()
    expect(screen.queryByText(/secret-de-alice/)).toBeNull()
    expect(localStorage.getItem('ossie.space')).toBeNull()
  })

  it('même personne relue (relecture de la session) : le cache et l’espace mémorisé sont gardés', async () => {
    localStorage.setItem('ossie.space', 'espace-alice')
    const client = renderBoundary('alice')
    act(() => {
      client.setQueryData(['session'], { ...sessionOf('alice'), capabilities: ['sources:read'] })
    })
    await new Promise((r) => setTimeout(r, 50))
    expect(screen.getByText('secret : secret-de-alice')).toBeInTheDocument()
    expect(localStorage.getItem('ossie.space')).toBe('espace-alice')
  })
})
