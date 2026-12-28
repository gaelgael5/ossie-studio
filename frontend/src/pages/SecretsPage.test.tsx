import { render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { MemoryRouter } from 'react-router'
import { afterEach, describe, expect, it, vi } from 'vitest'
import { MySecretsPage, SecretsPage } from './SecretsPage'
import { stubSessionFetch } from '../sessionStub'
import { ELSEWHERE, renderUnderDataRouter } from './leaveGuardTesting'

const LIST = {
  secrets: [
    { slug: 'gh-ci', label: 'Jeton CI', category: 'github', updated_at: '2026-01-01T00:00:00Z', used_by: 0 },
  ],
  categories: { github: 'GitHub' },
  category_inputs: { github: 'masked' },
}

function mockApi() {
  const calls: string[] = []
  stubSessionFetch(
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

function renderPage(page = <SecretsPage />) {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  return render(
    <QueryClientProvider client={client}>
      <MemoryRouter>{page}</MemoryRouter>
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
    stubSessionFetch(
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
    stubSessionFetch(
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

// Aucun secret ne se partage (ticket b8e6820c) : la page de l'administrateur n'a plus ni
// case de partage, ni cibles, ni liste des imports qui citent un secret.
describe('SecretsPage — secrets de l’application, sans partage (ticket b8e6820c)', () => {
  it('l’administrateur voit « Utilisé par », sans case de partage ni cibles', async () => {
    stubSessionFetch(
      'fetch',
      vi.fn(() => {
        const list = { ...LIST, secrets: [{ ...LIST.secrets[0], used_by: 2 }] }
        return Promise.resolve({ ok: true, status: 200, text: () => Promise.resolve(JSON.stringify(list)) })
      }),
      undefined,
      true,
    )
    renderPage()
    const row = (await screen.findByText('gh-ci')).closest('tr')!
    expect(screen.getByRole('columnheader', { name: 'Utilisé par' })).toBeInTheDocument()
    expect(within(row).getByText('2 objet(s)')).toBeInTheDocument()
    expect(screen.queryByRole('columnheader', { name: 'Partage' })).not.toBeInTheDocument()
    expect(screen.queryByRole('checkbox')).not.toBeInTheDocument()
    expect(screen.queryByRole('textbox', { name: /Cibles/ })).not.toBeInTheDocument()
  })
})

describe('MySecretsPage — « Mes secrets » (ticket 8b109524)', () => {
  const MINE = {
    secrets: [{ slug: 'jeton-ana', label: 'Mon jeton', category: 'mcp_token', updated_at: '' }],
    categories: { mcp_token: 'Jeton d’un serveur MCP (Bearer)', github: 'GitHub' },
    category_inputs: { mcp_token: 'masked', github: 'masked' },
  }

  function mockMine(secrets = MINE.secrets) {
    const calls: { method: string; path: string; body?: unknown }[] = []
    stubSessionFetch(
      'fetch',
      vi.fn((path: string, init?: RequestInit) => {
        const method = init?.method ?? 'GET'
        calls.push({ method, path, body: init?.body ? JSON.parse(String(init.body)) : undefined })
        const body = method === 'GET' ? { ...MINE, secrets } : {}
        return Promise.resolve({ ok: true, status: 200, text: () => Promise.resolve(JSON.stringify(body)) })
      }),
    )
    return calls
  }

  it('la personne voit ses secrets, sans « Utilisé par », par sa propre API', async () => {
    const calls = mockMine()
    renderPage(<MySecretsPage />)
    expect(await screen.findByRole('heading', { name: 'Mes secrets' })).toBeInTheDocument()
    expect(await screen.findByText('jeton-ana')).toBeInTheDocument()
    expect(screen.queryByRole('columnheader', { name: 'Utilisé par' })).not.toBeInTheDocument()
    expect(screen.queryByRole('columnheader', { name: 'Partage' })).not.toBeInTheDocument()
    expect(screen.queryByRole('checkbox')).not.toBeInTheDocument()
    // Une page personnelle : pas de fil d'Ariane des réglages.
    expect(screen.queryByRole('link', { name: 'Réglages' })).not.toBeInTheDocument()
    expect(calls.map((c) => c.path)).toEqual(['/api/me/secrets'])
  })

  it('créer, renommer, remplacer la valeur et supprimer passent par « Mes secrets »', async () => {
    const calls = mockMine()
    const user = userEvent.setup()
    renderPage(<MySecretsPage />)
    await user.click(await screen.findByRole('button', { name: /Nouveau secret/ }))
    // Seules les catégories qu'une personne peut posséder sont proposées : celles que le
    // serveur donne (ici un jeton de MCP et un jeton de forge ; plus aucune catégorie d'API).
    expect(within(screen.getByLabelText('Catégorie')).getAllByRole('option').map((o) => o.textContent)).toEqual([
      'Jeton d’un serveur MCP (Bearer)',
      'GitHub',
    ])
    await user.type(screen.getByLabelText('Libellé', { selector: '#secret-label' }), 'Jeton régions')
    await user.type(screen.getByLabelText('Valeur'), 'tres-secret-123')
    await user.click(screen.getByRole('button', { name: 'Enregistrer' }))
    await waitFor(() => expect(calls.some((c) => c.method === 'POST')).toBe(true))
    expect(calls.find((c) => c.method === 'POST')).toMatchObject({
      path: '/api/me/secrets',
      body: { slug: 'jeton-regions', label: 'Jeton régions', category: 'mcp_token', value: 'tres-secret-123' },
    })

    await user.type(screen.getByLabelText('Nouvelle valeur'), 'autre-valeur')
    await user.click(screen.getByRole('button', { name: 'Remplacer' }))
    await user.click(screen.getByRole('button', { name: 'Renommer' }))
    await user.click(screen.getByRole('button', { name: 'Supprimer' }))
    await user.click(screen.getByRole('button', { name: 'Confirmer la suppression' }))
    await waitFor(() => expect(calls.some((c) => c.method === 'DELETE')).toBe(true))
    const written = calls.filter((c) => c.method !== 'GET' && c.method !== 'POST').map((c) => `${c.method} ${c.path}`)
    expect(written).toEqual([
      'PUT /api/me/secrets/jeton-ana/value',
      'PUT /api/me/secrets/jeton-ana/label',
      'DELETE /api/me/secrets/jeton-ana',
    ])
    expect(calls.every((c) => c.path.startsWith('/api/me/secrets'))).toBe(true)
    expect(document.body.textContent).not.toContain('tres-secret-123')
  })

  it('sans secret : le mot qui le dit', async () => {
    mockMine([])
    renderPage(<MySecretsPage />)
    expect(await screen.findByText('Vous n’avez encore aucun secret.')).toBeInTheDocument()
  })
})

describe('SecretsPage — garde de sortie (ticket 2, « Ne jamais perdre une saisie »)', () => {
  function stub(refuse: boolean) {
    const calls: string[] = []
    stubSessionFetch(
      'fetch',
      vi.fn((path: string, init?: RequestInit) => {
        const method = init?.method ?? 'GET'
        calls.push(`${method} ${path} ${init?.body ?? ''}`)
        if (method === 'PUT' && refuse) {
          const body = { error: 'forbidden' }
          return Promise.resolve({ ok: false, status: 403, text: () => Promise.resolve(JSON.stringify(body)) })
        }
        const body = method === 'GET' && path.startsWith('/api/secrets') ? LIST : {}
        return Promise.resolve({ ok: true, status: 200, text: () => Promise.resolve(JSON.stringify(body)) })
      }),
    )
    return calls
  }

  it('un libellé modifié retient le changement de page ; « Enregistrer et quitter » l’enregistre puis part', async () => {
    const calls = stub(false)
    const user = userEvent.setup()
    const { leave } = renderUnderDataRouter(<SecretsPage />)
    const field = await screen.findByRole('textbox', { name: 'Libellé' })
    await user.clear(field)
    await user.type(field, 'Jeton du robot')
    await leave()
    const dialog = await screen.findByRole('dialog', { name: 'Modifications non enregistrées' })
    expect(dialog).toHaveTextContent('Jeton CI')
    await user.click(within(dialog).getByRole('button', { name: 'Enregistrer et quitter' }))
    expect(await screen.findByText(ELSEWHERE)).toBeInTheDocument()
    expect(calls).toContain('PUT /api/secrets/gh-ci/label {"label":"Jeton du robot"}')
  })

  it('modification annulée à la main : aucune question', async () => {
    stub(true)
    const user = userEvent.setup()
    const { leave } = renderUnderDataRouter(<SecretsPage />)
    const field = await screen.findByRole('textbox', { name: 'Libellé' })
    await user.type(field, ' 2')
    await user.clear(field)
    await user.type(field, 'Jeton CI')
    // Revenu à la valeur lue : aucune question.
    await leave()
    expect(await screen.findByText(ELSEWHERE)).toBeInTheDocument()
  })

  it('enregistrement refusé : on reste, la saisie est intacte, l’erreur se voit', async () => {
    stub(true)
    const user = userEvent.setup()
    const { leave } = renderUnderDataRouter(<SecretsPage />)
    const field = await screen.findByRole('textbox', { name: 'Libellé' })
    await user.type(field, ' 2')
    await leave()
    const dialog = await screen.findByRole('dialog', { name: 'Modifications non enregistrées' })
    await user.click(within(dialog).getByRole('button', { name: 'Enregistrer et quitter' }))
    await waitFor(() => expect(screen.queryByRole('dialog')).not.toBeInTheDocument())
    expect(screen.queryByText(ELSEWHERE)).not.toBeInTheDocument()
    expect(screen.getByRole('textbox', { name: 'Libellé' })).toHaveValue('Jeton CI 2')
    expect(screen.getByRole('alert')).toBeInTheDocument()
  })
})
