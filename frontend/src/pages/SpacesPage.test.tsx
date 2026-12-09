import { render, screen, waitFor } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { MemoryRouter } from 'react-router-dom'
import { afterEach, describe, expect, it, vi } from 'vitest'
import i18n from '../i18n'
import { SpacesPage } from './SpacesPage'

// Ticket 153d3873 : « Éprouver » ne finit jamais en silence, et une épreuve en échec dit
// quel droit manque, avec les phrases de la création d'un espace.

const SPACE = {
  id: 's1', name: 'Ossie', slug: 'ossie', connection_id: 'c1', repo_url: 'https://forge.example/ossie.git',
  last_probe_status: 'valid', last_probe_at: null,
}

type Reply = { status: number; body: string }

/** `probes` : les réponses successives de `POST /api/spaces/s1/probe`. */
function setup(probes: Reply[]): string[] {
  const calls: string[] = []
  vi.stubGlobal('fetch', vi.fn((path: string, init?: RequestInit) => {
    const method = init?.method ?? 'GET'
    calls.push(`${method} ${path}`)
    let reply: Reply = { status: 200, body: '{}' }
    if (path === '/api/spaces/s1/probe') reply = probes.shift() ?? reply
    else if (path === '/api/spaces') reply = { status: 200, body: JSON.stringify({ spaces: [SPACE] }) }
    else if (path === '/api/connections') reply = { status: 200, body: JSON.stringify({ connections: [] }) }
    return Promise.resolve({ ok: reply.status < 400, status: reply.status, text: () => Promise.resolve(reply.body) })
  }))
  render(
    <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
      <MemoryRouter>
        <SpacesPage />
      </MemoryRouter>
    </QueryClientProvider>,
  )
  return calls
}

const json = (body: unknown, status = 200): Reply => ({ status, body: JSON.stringify(body) })
const FAILED = json({ ok: false, failed_right: 'push_commit', cause: 'auth_failed', residuals: ['ossie-probe-1'] })

afterEach(() => vi.unstubAllGlobals())

describe('SpacesPage : « Éprouver »', () => {
  it('requête en échec (504 du relais, page HTML) : le message traduit s’affiche et la liste est relue', async () => {
    await i18n.changeLanguage('fr')
    const calls = setup([{ status: 504, body: '<html>Gateway Timeout</html>' }])
    await userEvent.click(await screen.findByRole('button', { name: 'Éprouver' }))
    expect(await screen.findByRole('alert')).toBeInTheDocument()
    // L'épreuve a pu aboutir côté serveur : le statut réel est relu.
    await waitFor(() => expect(calls.filter((c) => c === 'GET /api/spaces')).toHaveLength(2))
    expect(screen.getByRole('button', { name: 'Éprouver' })).toBeEnabled()
  })

  it('connexion de l’espace disparue (400 invalid_request) : le message traduit s’affiche', async () => {
    await i18n.changeLanguage('fr')
    setup([json({ error: 'invalid_request', error_args: { field: 'connection_required' } }, 400)])
    await userEvent.click(await screen.findByRole('button', { name: 'Éprouver' }))
    expect(await screen.findByRole('alert')).toBeInTheDocument()
  })

  it('épreuve qui répond ok: false : le droit en échec, sa cause et les restes à supprimer sont dits', async () => {
    await i18n.changeLanguage('fr')
    setup([FAILED])
    await userEvent.click(await screen.findByRole('button', { name: 'Éprouver' }))
    expect(await screen.findByText('Épreuve échouée — droit « pousser un commit » : identifiants refusés.')).toBeInTheDocument()
    expect(screen.getByText('À supprimer à la main sur la forge : ossie-probe-1.')).toBeInTheDocument()
  })

  it('épreuve réussie après un échec : le message d’échec disparaît', async () => {
    await i18n.changeLanguage('fr')
    setup([FAILED, json({ ok: true })])
    await userEvent.click(await screen.findByRole('button', { name: 'Éprouver' }))
    await screen.findByText(/Épreuve échouée/)
    await userEvent.click(screen.getByRole('button', { name: 'Éprouver' }))
    await waitFor(() => expect(screen.queryByRole('alert')).toBeNull())
  })
})
