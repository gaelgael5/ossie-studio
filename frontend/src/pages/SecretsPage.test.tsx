import { render, screen, waitFor } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { MemoryRouter } from 'react-router-dom'
import { afterEach, describe, expect, it, vi } from 'vitest'
import { SecretsPage } from './SecretsPage'

const LIST = {
  secrets: [{ slug: 'gh-ci', label: 'Jeton CI', category: 'github', updated_at: '2026-01-01T00:00:00Z', used_by: 0 }],
  categories: { github: 'GitHub' },
  category_inputs: { github: 'masked' },
}

function mockApi() {
  const calls: string[] = []
  vi.stubGlobal(
    'fetch',
    vi.fn((path: string, init?: RequestInit) => {
      const method = init?.method ?? 'GET'
      calls.push(`${method} ${path}`)
      const body = method === 'GET' && path.startsWith('/api/secrets') ? LIST : {}
      return Promise.resolve({ ok: true, status: 200, text: () => Promise.resolve(JSON.stringify(body)) })
    }),
  )
  return calls
}

function renderPage() {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  return render(
    <QueryClientProvider client={client}>
      <MemoryRouter>
        <SecretsPage />
      </MemoryRouter>
    </QueryClientProvider>,
  )
}

afterEach(() => vi.unstubAllGlobals())

describe('SecretsPage — suppression', () => {
  it('demande confirmation ; Annuler ne supprime rien', async () => {
    const calls = mockApi()
    const user = userEvent.setup()
    renderPage()
    await user.click(await screen.findByRole('button', { name: 'Supprimer' }))
    expect(calls.some((c) => c.startsWith('DELETE'))).toBe(false)
    expect(screen.getByRole('alert')).toHaveTextContent('Jeton CI')
    await user.click(screen.getByRole('button', { name: 'Annuler' }))
    expect(screen.queryByRole('alert')).not.toBeInTheDocument()
    expect(calls.some((c) => c.startsWith('DELETE'))).toBe(false)
  })

  it('supprime après confirmation', async () => {
    const calls = mockApi()
    const user = userEvent.setup()
    renderPage()
    await user.click(await screen.findByRole('button', { name: 'Supprimer' }))
    await user.click(screen.getByRole('button', { name: 'Confirmer la suppression' }))
    await waitFor(() => expect(calls).toContain('DELETE /api/secrets/gh-ci'))
  })
})

describe('SecretsPage — secret Listmonk (ticket 5d38be0c)', () => {
  it('la catégorie Listmonk demande un utilisateur d’API et un jeton, envoyés à part', async () => {
    const bodies: unknown[] = []
    vi.stubGlobal(
      'fetch',
      vi.fn((_path: string, init?: RequestInit) => {
        if (init?.method === 'POST') bodies.push(JSON.parse(String(init.body)))
        const body =
          (init?.method ?? 'GET') === 'GET'
            ? { secrets: [], categories: { github: 'GitHub', listmonk: 'Listmonk' }, category_inputs: { github: 'masked', listmonk: 'user_token' } }
            : {}
        return Promise.resolve({ ok: true, status: 200, text: () => Promise.resolve(JSON.stringify(body)) })
      }),
    )
    const user = userEvent.setup()
    renderPage()
    await user.click(await screen.findByRole('button', { name: /Nouveau secret/ }))
    expect(screen.queryByLabelText('Utilisateur d’API')).not.toBeInTheDocument()
    await user.selectOptions(screen.getByLabelText('Catégorie'), 'listmonk')
    await user.type(screen.getByLabelText('Libellé'), 'Listmonk prod')
    await user.type(screen.getByLabelText('Utilisateur d’API'), 'ossie-api')
    await user.type(screen.getByLabelText('Jeton'), 'le-jeton')
    await user.click(screen.getByRole('button', { name: 'Enregistrer' }))
    await waitFor(() => expect(bodies).toHaveLength(1))
    expect(bodies[0]).toMatchObject({ category: 'listmonk', username: 'ossie-api', value: 'le-jeton' })
  })
})

describe('SecretsPage — client OAuth2 (ticket 9f2bbf44)', () => {
  it('identifiant et secret du client, envoyés à part ; la ligne existante a les mêmes libellés', async () => {
    const bodies: unknown[] = []
    vi.stubGlobal(
      'fetch',
      vi.fn((_path: string, init?: RequestInit) => {
        if (init?.method === 'POST') bodies.push(JSON.parse(String(init.body)))
        const body =
          (init?.method ?? 'GET') === 'GET'
            ? {
                secrets: [{ slug: 'client-pays', label: 'Client pays', category: 'api_oauth2_client', updated_at: '', used_by: 0 }],
                categories: { github: 'GitHub', api_oauth2_client: 'Client OAuth2 (client credentials)' },
                category_inputs: { github: 'masked', api_oauth2_client: 'user_token' },
              }
            : {}
        return Promise.resolve({ ok: true, status: 200, text: () => Promise.resolve(JSON.stringify(body)) })
      }),
    )
    const user = userEvent.setup()
    renderPage()
    // La ligne du secret existant : remplacer sa valeur demande les deux mêmes champs.
    expect(await screen.findByRole('textbox', { name: 'Identifiant du client' })).toBeInTheDocument()
    expect(screen.getByLabelText('Secret du client')).toBeInTheDocument()
    await user.click(screen.getByRole('button', { name: /Nouveau secret/ }))
    await user.selectOptions(screen.getByLabelText('Catégorie'), 'api_oauth2_client')
    await user.type(screen.getByLabelText('Libellé', { selector: '#secret-label' }), 'Client régions')
    expect(screen.getByText('Le client_id donné par le fournisseur de l’API ; sans « : ».')).toBeInTheDocument()
    await user.type(screen.getByLabelText('Identifiant du client', { selector: '#api-user' }), 'client-id')
    await user.type(screen.getByLabelText('Secret du client', { selector: '#value' }), 'secret-du-client')
    await user.click(screen.getByRole('button', { name: 'Enregistrer' }))
    await waitFor(() => expect(bodies).toHaveLength(1))
    expect(bodies[0]).toMatchObject({ category: 'api_oauth2_client', username: 'client-id', value: 'secret-du-client' })
  })
})
