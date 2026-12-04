import { render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { MemoryRouter } from 'react-router-dom'
import { afterEach, describe, expect, it, vi } from 'vitest'
import '../i18n'
import { CompanionsPage } from './CompanionsPage'

// Ticket b4ebfb45 : back-office des compagnons acceptés sur l'application.

type Companion = { id: string; accepted: boolean; client_id: string; secret_slug: string | null; missing: string[] }

function admin(patch: Partial<Companion> = {}) {
  return {
    companions: [
      {
        id: 'github-copilot',
        label: 'GitHub Copilot',
        app_requires: ['github_oauth_app'],
        accepted: false,
        client_id: '',
        secret_slug: null,
        missing: ['companion_client_id_required', 'companion_client_secret_required'],
        callback_url: 'https://ossie.example/api/companions/github-copilot/oauth/callback',
        ...patch,
      },
    ],
    secrets: [{ slug: 'gh-app', label: 'App GitHub' }],
    secret_category: 'github_oauth',
  }
}

function setup(initial = admin(), capabilities = ['companions:read', 'companions:write', 'secrets:write']) {
  let state = initial
  const calls: { path: string; method: string; body?: unknown }[] = []
  vi.stubGlobal(
    'fetch',
    vi.fn((path: string, init?: RequestInit) => {
      const method = init?.method ?? 'GET'
      const body = init?.body ? JSON.parse(String(init.body)) : undefined
      calls.push({ path, method, body })
      let out: unknown = {}
      if (path === '/api/session') out = { user: { email: 'a@b.c', capabilities }, capabilities }
      else if (path === '/api/admin/companions') out = state
      // Le catalogue des rôles d'agent, lu par la même page (ses tests : CompanionRoles.test.tsx).
      else if (path === '/api/admin/companion-roles') out = { roles: [], limits: { label: 80, description: 300, instructions: 20000 } }
      else if (path.endsWith('/settings')) {
        state = admin({ client_id: body.client_id, secret_slug: body.secret_slug, missing: [] })
        out = state
      } else if (path.endsWith('/acceptance')) {
        state = admin({ ...state.companions[0], accepted: body.accepted })
        out = state
      }
      return Promise.resolve({ ok: true, status: 200, text: () => Promise.resolve(JSON.stringify(out)) })
    }),
  )
  render(
    <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
      <MemoryRouter>
        <CompanionsPage />
      </MemoryRouter>
    </QueryClientProvider>,
  )
  return calls
}

afterEach(() => vi.unstubAllGlobals())

describe('Back-office des compagnons', () => {
  it('par défaut non accepté : l’URL de retour est affichée et les champs manquants nommés', async () => {
    setup()
    const panel = await screen.findByRole('region', { name: 'GitHub Copilot' })
    expect(within(panel).getByText('Non accepté')).toBeInTheDocument()
    expect(within(panel).getByText('https://ossie.example/api/companions/github-copilot/oauth/callback')).toBeInTheDocument()
    expect(within(panel).getByText(/L’identifiant client est obligatoire/)).toBeInTheDocument()
  })

  it('on règle l’application OAuth (secret choisi, jamais tapé), on enregistre puis on accepte', async () => {
    const calls = setup()
    const user = userEvent.setup()
    const clientId = await screen.findByLabelText('Identifiant client (Client ID)')
    // Champs actifs une fois la session (et ses capacités) chargée.
    await waitFor(() => expect(clientId).toBeEnabled())
    await user.type(clientId, 'Iv1.abc')
    await user.selectOptions(screen.getByLabelText('Secret client (Client secret)'), 'gh-app')
    expect(screen.getByRole('button', { name: 'Accepter' })).toBeDisabled()
    await user.click(screen.getByRole('button', { name: 'Enregistrer' }))
    expect(await screen.findByText('Réglage enregistré.')).toBeInTheDocument()
    expect(calls.find((c) => c.path.endsWith('/settings'))?.body).toEqual({ client_id: 'Iv1.abc', secret_slug: 'gh-app' })

    await user.click(screen.getByRole('button', { name: 'Accepter' }))
    expect(await screen.findByText('Accepté')).toBeInTheDocument()
    expect(calls.find((c) => c.path.endsWith('/acceptance'))?.body).toEqual({ accepted: true })
  })

  it('refuser demande une confirmation ; annuler ne change rien', async () => {
    const calls = setup(admin({ accepted: true, client_id: 'Iv1.abc', secret_slug: 'gh-app', missing: [] }))
    const user = userEvent.setup()
    await user.click(await screen.findByRole('button', { name: 'Refuser' }))
    const dialog = screen.getByRole('alertdialog')
    await user.click(within(dialog).getByRole('button', { name: 'Annuler' }))
    expect(screen.queryByRole('alertdialog')).not.toBeInTheDocument()
    expect(calls.some((c) => c.path.endsWith('/acceptance'))).toBe(false)

    await user.click(screen.getByRole('button', { name: 'Refuser' }))
    await user.click(within(screen.getByRole('alertdialog')).getByRole('button', { name: 'Refuser' }))
    expect(await screen.findByText('Non accepté')).toBeInTheDocument()
    expect(calls.find((c) => c.path.endsWith('/acceptance'))?.body).toEqual({ accepted: false })
  })

  it('en lecture seule : aucun bouton d’action, champs désactivés', async () => {
    setup(admin(), ['companions:read'])
    expect(await screen.findByLabelText('Identifiant client (Client ID)')).toBeDisabled()
    expect(screen.queryByRole('button', { name: 'Accepter' })).not.toBeInTheDocument()
    expect(screen.queryByRole('button', { name: 'Nouveau secret' })).not.toBeInTheDocument()
  })
})
