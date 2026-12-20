import { render, screen, waitFor } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { MemoryRouter } from 'react-router-dom'
import { afterEach, describe, expect, it, vi } from 'vitest'
import i18n from '../i18n'
import { UsersPage } from './UsersPage'
import { ALL_WRITE, stubSessionFetch } from '../sessionStub'

// Désactiver / réactiver un compte (ticket M2, décision de Gael du 20/12/2026) : dans la
// liste des utilisateurs, réservé à l'administrateur de l'instance, jamais son propre compte.

const person = (id: string, email: string, display_name: string, disabled_at: string | null = null) => ({
  id, email, display_name, is_oidc: false, last_login_at: null,
  profile_id: null, profile_pinned: false, teams: [], space_rights: [], disabled_at,
})
const ANA = person('u-ana', 'ana@example.org', 'Ana')
const BEA = person('u-bea', 'bea@example.org', 'Bea', '2026-12-18T10:00:00+00:00')
// Le compte de la session (`sessionStub`) : aucune action sur sa propre ligne.
const LEA = person('u-lea', 'lea@example.org', 'Léa')

function setup({ isAdmin = true } = {}) {
  const calls: { method: string; path: string; body?: unknown }[] = []
  stubSessionFetch(
    'fetch',
    vi.fn((path: string, init?: RequestInit) => {
      const method = init?.method ?? 'GET'
      calls.push({ method, path, body: init?.body ? JSON.parse(String(init.body)) : undefined })
      let body: unknown = {}
      if (method === 'PUT' && path.endsWith('/disabled')) body = { disabled: JSON.parse(String(init?.body)).disabled }
      else if (path.startsWith('/api/users')) body = { users: [ANA, BEA, LEA], total: 3 }
      else if (path === '/api/teams') body = { teams: [] }
      else if (path === '/api/profiles') body = { profiles: [] }
      return Promise.resolve({ ok: true, status: 200, text: () => Promise.resolve(JSON.stringify(body)) })
    }),
    ALL_WRITE,
    isAdmin,
  )
  render(
    <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
      <MemoryRouter>
        <UsersPage />
      </MemoryRouter>
    </QueryClientProvider>,
  )
  return calls
}

afterEach(() => {
  vi.unstubAllGlobals()
  vi.restoreAllMocks()
})

describe('UsersPage : désactiver / réactiver un compte (ticket M2)', () => {
  it('« Désactiver » sur un compte actif, « Réactiver » et la marque sur un compte désactivé, rien sur le sien', async () => {
    await i18n.changeLanguage('fr')
    setup()
    expect(await screen.findByRole('button', { name: 'Désactiver le compte de Ana' })).toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Réactiver le compte de Bea' })).toBeInTheDocument()
    expect(screen.queryByRole('button', { name: 'Désactiver le compte de Bea' })).toBeNull()
    expect(screen.getByText('Désactivé')).toBeInTheDocument()
    expect(screen.queryByRole('button', { name: /compte de Léa/ })).toBeNull()
  })

  it('désactive après confirmation, et ne fait rien si on annule', async () => {
    await i18n.changeLanguage('fr')
    const confirm = vi.spyOn(window, 'confirm').mockReturnValueOnce(false).mockReturnValueOnce(true)
    const calls = setup()
    const button = await screen.findByRole('button', { name: 'Désactiver le compte de Ana' })

    await userEvent.click(button)
    expect(calls.some((c) => c.method === 'PUT')).toBe(false)

    await userEvent.click(button)
    await waitFor(() =>
      expect(calls).toContainEqual({ method: 'PUT', path: '/api/users/u-ana/disabled', body: { disabled: true } }),
    )
    expect(confirm).toHaveBeenCalledWith(expect.stringContaining('Désactiver le compte de Ana ?'))
  })

  it('réactive sans confirmation', async () => {
    await i18n.changeLanguage('fr')
    const calls = setup()
    await userEvent.click(await screen.findByRole('button', { name: 'Réactiver le compte de Bea' }))
    await waitFor(() =>
      expect(calls).toContainEqual({ method: 'PUT', path: '/api/users/u-bea/disabled', body: { disabled: false } }),
    )
  })

  it('en anglais', async () => {
    await i18n.changeLanguage('en')
    setup()
    expect(await screen.findByRole('button', { name: 'Disable the account of Ana' })).toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Enable the account of Bea' })).toBeInTheDocument()
    expect(screen.getByText('Disabled')).toBeInTheDocument()
  })

  it('sans être administrateur : aucune action', async () => {
    await i18n.changeLanguage('fr')
    setup({ isAdmin: false })
    expect(await screen.findByText(/ana@example\.org/)).toBeInTheDocument()
    expect(screen.queryByRole('button', { name: /Désactiver|Réactiver/ })).toBeNull()
  })
})
