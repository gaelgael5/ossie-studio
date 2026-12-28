import { render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { afterEach, describe, expect, it, vi } from 'vitest'
import type { Connection, ForgeSpec } from '../apiClient'
import { ForgePopup } from './ForgePopup'

// Propriétaire et partage des secrets (ticket 8b109524) : la popup ne propose que les
// secrets que la personne peut choisir pour un objet de l'application ; en modification,
// le secret en place reste montré et gardé, même s'il n'est pas (ou plus) au choix.

const GITLAB = { forge: 'gitlab', default_url: 'https://gitlab.com', url_required: false, secret_category: 'gitlab' } as ForgeSpec
const EXISTING: Connection = {
  id: 'c1', label: 'GitLab interne', slug: 'gitlab-interne', forge: 'gitlab', url: 'https://gitlab.example',
  identity: 'gael', last_status: 'ok', last_error_code: null, last_checked_at: null, secret_slug: 'gl-reserve',
  secret_label: 'Jeton GitLab', secret_used_by_others: 0,
}

function setup(editing?: Connection) {
  const calls: { method: string; path: string; body?: unknown }[] = []
  vi.stubGlobal(
    'fetch',
    vi.fn((path: string, init?: RequestInit) => {
      const method = init?.method ?? 'GET'
      calls.push({ method, path, body: init?.body ? JSON.parse(String(init.body)) : undefined })
      const body = path.startsWith('/api/me/secrets/choices')
        ? { secrets: [{ slug: 'gl-appli', label: 'Jeton de l’application', category: 'gitlab', updated_at: '', mine: false }] }
        : path === '/api/connections/spaces'
          ? { spaces: [{ id: 's1', name: 'Librairie' }] }
          : EXISTING
      return Promise.resolve({ ok: true, status: 200, text: () => Promise.resolve(JSON.stringify(body)) })
    }),
  )
  render(
    <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
      <ForgePopup spec={GITLAB} editing={editing} onClose={() => {}} invalidate={() => Promise.resolve()} />
    </QueryClientProvider>,
  )
  return calls
}

afterEach(() => vi.unstubAllGlobals())

describe('ForgePopup — les secrets au choix (ticket 8b109524)', () => {
  it('propose les secrets que la personne peut choisir, les siens compris (connexions par personne, 08/12/2026)', async () => {
    const calls = setup()
    expect(await screen.findByRole('option', { name: 'Jeton de l’application (gl-appli)' })).toBeInTheDocument()
    expect(within(screen.getByLabelText("Jeton d'accès personnel")).getAllByRole('option')).toHaveLength(2)
    expect(calls.map((c) => c.path).sort()).toEqual([
      '/api/connections/spaces',
      '/api/me/secrets/choices?usage=person&category=gitlab',
    ])
  })

  it('en modification, le secret en place qui n’est pas au choix reste montré et gardé', async () => {
    const calls = setup(EXISTING)
    const user = userEvent.setup()
    await screen.findByRole('option', { name: 'Jeton de l’application (gl-appli)' })
    expect(screen.getByLabelText("Jeton d'accès personnel")).toHaveValue('gl-reserve')
    expect(screen.getByRole('option', { name: 'gl-reserve' })).toBeInTheDocument()
    await user.click(screen.getByRole('button', { name: 'Vérifier et enregistrer' }))
    await waitFor(() => expect(calls.some((c) => c.method === 'PUT')).toBe(true))
    expect(calls.find((c) => c.method === 'PUT')).toMatchObject({
      path: '/api/connections/c1',
      body: { secret_slug: 'gl-reserve' },
    })
  })

  it('une nouvelle connexion est déclarée dans l’espace choisi (ticket 88bc0595)', async () => {
    const calls = setup()
    const user = userEvent.setup()
    await screen.findByRole('option', { name: 'Librairie' })
    await user.type(screen.getByLabelText('Libellé'), 'GitLab')
    await user.selectOptions(screen.getByLabelText('Espace'), 's1')
    await user.selectOptions(screen.getByLabelText("Jeton d'accès personnel"), 'gl-appli')
    await user.click(screen.getByRole('button', { name: 'Vérifier et enregistrer' }))
    await waitFor(() => expect(calls.some((c) => c.method === 'POST')).toBe(true))
    expect(calls.find((c) => c.method === 'POST')).toMatchObject({
      path: '/api/connections',
      body: { space_id: 's1', secret_slug: 'gl-appli' },
    })
  })

  it('en modification, l’espace ne se choisit pas', async () => {
    setup(EXISTING)
    await screen.findByRole('option', { name: 'Jeton de l’application (gl-appli)' })
    expect(screen.queryByLabelText('Espace')).not.toBeInTheDocument()
  })
})
