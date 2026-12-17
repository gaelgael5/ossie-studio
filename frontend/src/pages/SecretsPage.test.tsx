import { render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { MemoryRouter } from 'react-router-dom'
import { afterEach, describe, expect, it, vi } from 'vitest'
import { MySecretsPage, SecretsPage } from './SecretsPage'
import { stubSessionFetch } from '../sessionStub'

const LIST = {
  secrets: [
    { slug: 'gh-ci', label: 'Jeton CI', category: 'github', updated_at: '2026-01-01T00:00:00Z', used_by: 0, shared: false },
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

// Propriétaire et partage des secrets (ticket 8b109524).
describe('SecretsPage — partage par l’administrateur (ticket 8b109524)', () => {
  it('la case « Partagé avec tous » partage le secret, puis retire le partage', async () => {
    let shared = false
    const sent: { path: string; body: unknown }[] = []
    stubSessionFetch(
      'fetch',
      vi.fn((path: string, init?: RequestInit) => {
        if (init?.method === 'PUT') {
          const body = JSON.parse(String(init.body))
          sent.push({ path, body })
          shared = body.shared
        }
        const list = { ...LIST, secrets: [{ ...LIST.secrets[0], shared }] }
        return Promise.resolve({ ok: true, status: 200, text: () => Promise.resolve(JSON.stringify(list)) })
      }),
    )
    const user = userEvent.setup()
    renderPage()
    expect(await screen.findByRole('columnheader', { name: 'Partage' })).toBeInTheDocument()
    const box = screen.getByRole('checkbox', { name: 'Partagé avec tous' })
    expect(box).not.toBeChecked()
    await user.click(box)
    await waitFor(() => expect(screen.getByRole('checkbox', { name: 'Partagé avec tous' })).toBeChecked())
    await user.click(screen.getByRole('checkbox', { name: 'Partagé avec tous' }))
    await waitFor(() => expect(screen.getByRole('checkbox', { name: 'Partagé avec tous' })).not.toBeChecked())
    expect(sent).toEqual([
      { path: '/api/secrets/gh-ci/shared', body: { shared: true } },
      { path: '/api/secrets/gh-ci/shared', body: { shared: false } },
    ])
  })
})

describe('SecretsPage — cibles autorisées d’un secret partagé (faille H4)', () => {
  it('signale le secret partagé sans cible, puis l’administrateur pose ses cibles, une par ligne', async () => {
    let targets: string[] = []
    const sent: { path: string; body: unknown }[] = []
    stubSessionFetch(
      'fetch',
      vi.fn((path: string, init?: RequestInit) => {
        if (init?.method === 'PUT') {
          const body = JSON.parse(String(init.body))
          sent.push({ path, body })
          targets = body.targets
        }
        const list = { ...LIST, secrets: [{ ...LIST.secrets[0], shared: true, allowed_targets: targets }] }
        return Promise.resolve({ ok: true, status: 200, text: () => Promise.resolve(JSON.stringify(list)) })
      }),
      undefined,
      true,
    )
    const user = userEvent.setup()
    renderPage()
    // Partagé sans cible : personne ne peut l'envoyer, la ligne le dit.
    expect(await screen.findByText('Sans cible')).toHaveAttribute('title', expect.stringContaining('aucune cible'))
    const field = screen.getByRole('textbox', { name: /Cibles autorisées/ })
    await user.type(field, 'https://forge.example.com{enter} {enter}db.example.com:5432')
    await user.click(screen.getByRole('button', { name: 'Enregistrer les cibles' }))
    await waitFor(() => expect(screen.queryByText('Sans cible')).not.toBeInTheDocument())
    expect(sent).toEqual([
      { path: '/api/secrets/gh-ci/targets', body: { targets: ['https://forge.example.com', 'db.example.com:5432'] } },
    ])
    expect(screen.getByRole('textbox', { name: /Cibles autorisées/ })).toHaveValue(
      'https://forge.example.com\ndb.example.com:5432',
    )
  })

  it('un délégué des secrets, sans être administrateur, voit les cibles sans les changer (faille H11)', async () => {
    stubSessionFetch('fetch', () => {
      const list = {
        ...LIST,
        secrets: [{ ...LIST.secrets[0], shared: true, allowed_targets: ['https://forge.example.com'] }],
      }
      return Promise.resolve({ ok: true, status: 200, text: () => Promise.resolve(JSON.stringify(list)) })
    })
    renderPage()
    expect(await screen.findByText('https://forge.example.com')).toBeInTheDocument()
    expect(screen.getByText('Seul un administrateur pose les cibles.')).toBeInTheDocument()
    expect(screen.queryByRole('textbox', { name: /Cibles autorisées/ })).not.toBeInTheDocument()
    expect(screen.queryByRole('button', { name: 'Enregistrer les cibles' })).not.toBeInTheDocument()
  })
})

describe('SecretsPage — partage jamais réglé (décision de Gael, ticket 1491e6ba)', () => {
  it('marque le secret d’import dont le partage n’a jamais été réglé, pas les autres', async () => {
    stubSessionFetch(
      'fetch',
      vi.fn(() => {
        const list = {
          ...LIST,
          secrets: [
            { ...LIST.secrets[0], slug: 'ancien', label: 'Ancien jeton', category: 'api_token', sharing_unsettled: true },
            { ...LIST.secrets[0], sharing_unsettled: false },
          ],
        }
        return Promise.resolve({ ok: true, status: 200, text: () => Promise.resolve(JSON.stringify(list)) })
      }),
    )
    renderPage()
    const marks = await screen.findAllByText('Partage à régler')
    expect(marks).toHaveLength(1)
    const row = marks[0]!.closest('tr')!
    expect(within(row).getByText('ancien')).toBeInTheDocument()
    expect(marks[0]).toHaveAttribute('title', expect.stringContaining('imports par API'))
  })
})

describe('SecretsPage — imports qui citent un secret au partage jamais réglé (ticket 666d7d9a)', () => {
  it('nomme les imports publiés des espaces visibles et compte les autres', async () => {
    stubSessionFetch(
      'fetch',
      vi.fn(() => {
        const list = {
          ...LIST,
          secrets: [
            {
              ...LIST.secrets[0],
              slug: 'ancien',
              category: 'api_token',
              sharing_unsettled: true,
              cited_by: [
                { space: 'Données', branch: 'work/principale', target: 'referentiel', owner: 'pays', import: 'api', label: 'Depuis l’API' },
                { space: 'Données', branch: 'work/principale', target: 'cartographie', owner: 'application', import: 'apps', label: 'Applications' },
              ],
              cited_elsewhere: 2,
            },
            { ...LIST.secrets[0], sharing_unsettled: false },
          ],
        }
        return Promise.resolve({ ok: true, status: 200, text: () => Promise.resolve(JSON.stringify(list)) })
      }),
    )
    renderPage()
    const row = (await screen.findByText('Partage à régler')).closest('tr')!
    expect(within(row).getByText('Imports publiés qui le citent :')).toBeInTheDocument()
    expect(within(row).getByText('Données / work/principale — référentiel « pays », import « Depuis l’API »')).toBeInTheDocument()
    expect(
      within(row).getByText('Données / work/principale — type « application » de la cartographie, import « Applications »'),
    ).toBeInTheDocument()
    expect(within(row).getByText('2 imports dans des espaces que vous ne voyez pas')).toBeInTheDocument()
    expect(screen.getAllByText('Imports publiés qui le citent :')).toHaveLength(1)
  })
})

describe('MySecretsPage — « Mes secrets » (ticket 8b109524)', () => {
  const MINE = {
    secrets: [{ slug: 'jeton-ana', label: 'Mon jeton', category: 'api_token', updated_at: '', shared: false }],
    categories: { api_token: 'Jeton d’API (Bearer)', api_key: 'Clé d’API (en-tête ou paramètre)' },
    category_inputs: { api_token: 'masked', api_key: 'masked' },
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

  it('la personne voit ses secrets, sans « Utilisé par » ni partage, par sa propre API', async () => {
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
    // Seules les catégories qu'une personne peut posséder sont proposées (celles de l'API).
    expect(within(screen.getByLabelText('Catégorie')).getAllByRole('option').map((o) => o.textContent)).toEqual([
      'Jeton d’API (Bearer)',
      'Clé d’API (en-tête ou paramètre)',
    ])
    await user.type(screen.getByLabelText('Libellé', { selector: '#secret-label' }), 'Jeton régions')
    await user.type(screen.getByLabelText('Valeur'), 'tres-secret-123')
    await user.click(screen.getByRole('button', { name: 'Enregistrer' }))
    await waitFor(() => expect(calls.some((c) => c.method === 'POST')).toBe(true))
    expect(calls.find((c) => c.method === 'POST')).toMatchObject({
      path: '/api/me/secrets',
      body: { slug: 'jeton-regions', label: 'Jeton régions', category: 'api_token', value: 'tres-secret-123' },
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
