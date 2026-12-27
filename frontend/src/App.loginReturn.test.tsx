import { render, screen, waitFor } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { MemoryRouter, useLocation } from 'react-router'
import { afterEach, beforeEach, expect, test, vi } from 'vitest'
import i18n from './i18n'
import { App } from './App'

// Ticket G3 (epic 0dcc66bc) : une page protégée ouverte sans session ramène, après la
// connexion, à l'adresse demandée (chemin et paramètres), par le paramètre `next` de la
// page de connexion.

const USER = { id: 'u1', email: 'ada@example.org', display_name: 'Ada' }

function Where() {
  const location = useLocation()
  return <output data-testid="where">{location.pathname + location.search}</output>
}

/** Une session qui s'ouvre au `POST /api/login` ; `capabilities` : les droits obtenus. */
function mockServer(capabilities: string[], state = { authenticated: false }) {
  vi.stubGlobal(
    'fetch',
    vi.fn((input: string, init?: RequestInit) => {
      const url = String(input)
      const method = init?.method ?? 'GET'
      let status = 404
      let body: unknown = { error: 'not_found' }
      if (url === '/api/session') {
        status = 200
        body = state.authenticated
          ? { bootstrap_required: false, authenticated: true, user: USER, capabilities, welcome_seen: true }
          : { bootstrap_required: false, authenticated: false, user: null }
      } else if (method === 'POST' && url === '/api/auth/login/analyze') {
        status = 200
        body = { next: 'password', connectors: [] }
      } else if (method === 'POST' && url === '/api/login') {
        state.authenticated = true
        status = 200
        body = { ok: true }
      }
      return Promise.resolve({ ok: status < 400, status, text: () => Promise.resolve(JSON.stringify(body)) })
    }),
  )
  return state
}

function renderAt(path: string) {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  render(
    <QueryClientProvider client={client}>
      <MemoryRouter initialEntries={[path]}>
        <App />
        <Where />
      </MemoryRouter>
    </QueryClientProvider>,
  )
  return client
}

const where = () => screen.getByTestId('where').textContent

async function logIn() {
  await userEvent.type(await screen.findByLabelText('Adresse email'), 'ada@example.org')
  await userEvent.click(screen.getByRole('button', { name: 'Continuer' }))
  await userEvent.type(await screen.findByLabelText('Mot de passe'), 'secret')
  await userEvent.click(screen.getByRole('button', { name: 'Se connecter' }))
}

beforeEach(() => i18n.changeLanguage('fr'))
afterEach(() => vi.unstubAllGlobals())

test('un lien ouvert sans session mène à la connexion, qui y ramène ensuite', async () => {
  mockServer(['contrats:read'])
  renderAt('/contrats/commandes?document=guide-integration')
  await waitFor(() => expect(where()).toBe('/login?next=%2Fcontrats%2Fcommandes%3Fdocument%3Dguide-integration'))
  await logIn()
  await waitFor(() => expect(where()).toBe('/contrats/commandes?document=guide-integration'))
})

test.each([
  ['une page de gouvernance', '/governance/tags?q=prix', ['governance:read']],
  ['les réglages', '/reglages?section=parametres', []],
])('%s : même retour après la connexion', async (_label, path, capabilities) => {
  mockServer(capabilities)
  renderAt(path)
  await waitFor(() => expect(where()).toBe(`/login?next=${encodeURIComponent(path)}`))
  await logIn()
  await waitFor(() => expect(where()).toBe(path))
})

test('l’accueil mène à la connexion sans `next`', async () => {
  mockServer([])
  renderAt('/')
  await waitFor(() => expect(where()).toBe('/login'))
})

test('connectée mais sans le droit de la page demandée : l’accueil', async () => {
  mockServer([])
  renderAt('/historique?type=publication')
  await waitFor(() => expect(where()).toBe('/login?next=%2Fhistorique%3Ftype%3Dpublication'))
  await logIn()
  await waitFor(() => expect(where()).toBe('/'))
})

test.each(['//example.com', '/\\example.com'])('destination refusée par safeNext (%s) : l’accueil', async (next) => {
  mockServer([])
  renderAt(`/login?next=${encodeURIComponent(next)}`)
  await logIn()
  await waitFor(() => expect(where()).toBe('/'))
})

test('session expirée pendant l’usage : la page en cours est rouverte après la reconnexion', async () => {
  const state = mockServer(['audit:read'], { authenticated: true })
  const client = renderAt('/historique?type=publication')
  await waitFor(() => expect(where()).toBe('/historique?type=publication'))
  state.authenticated = false
  await client.invalidateQueries({ queryKey: ['session'] })
  await waitFor(() => expect(where()).toBe('/login?next=%2Fhistorique%3Ftype%3Dpublication'))
  await logIn()
  await waitFor(() => expect(where()).toBe('/historique?type=publication'))
})
