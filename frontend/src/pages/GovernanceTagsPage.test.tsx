import { render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { MemoryRouter } from 'react-router-dom'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { setCurrentWorkspace } from '../apiClient'
import { GovernanceTagsPage } from './GovernanceTagsPage'

const BASE = '/api/spaces/s1/branches/b1/governance/tags'
const TAG = { id: 'gouvernance/pii', owner: '', description: 'Données personnelles.', links: {}, properties: {}, stored: true, rules: [], assets: 1 }

function setup() {
  const calls: { method: string; path: string; body?: string }[] = []
  vi.stubGlobal(
    'fetch',
    vi.fn((path: string, init?: RequestInit) => {
      const method = init?.method ?? 'GET'
      calls.push({ method, path, body: init?.body as string | undefined })
      let body: unknown = {}
      if (path === BASE && method === 'GET') body = { tags: [TAG], unmanaged: [{ id: 'finance', assets: 2 }] }
      else if (path === `${BASE}/usages`) {
        body = { usages: { 'gouvernance/pii': [{ source: 'app', path: 'order.schema.yaml', title: 'Order', tags: ['gouvernance/pii', 'finance'] }] } }
      } else if (path === BASE && method === 'POST') body = { ...TAG, id: 'finance', assets: 0 }
      else if (path === '/api/session')
        body = { authenticated: true, capabilities: SPACE.session, space_capabilities: SPACE.union }
      else if (path === '/api/spaces/s1/me' && SPACE.caps) body = { capabilities: SPACE.caps }
      return Promise.resolve({ ok: true, status: 200, text: () => Promise.resolve(JSON.stringify(body)) })
    }),
  )
  render(
    <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
      <MemoryRouter>
        <GovernanceTagsPage />
      </MemoryRouter>
    </QueryClientProvider>,
  )
  return calls
}

// Ticket 86c29891 : capacités globales de la session, union des espaces, et celles de
// l'espace regardé (`/api/spaces/s1/me`, réponse par défaut quand `caps` est null).
const SPACE = {
  session: ['governance:read', 'governance:write'],
  union: [] as string[],
  caps: null as string[] | null,
}
afterEach(() => {
  SPACE.session = ['governance:read', 'governance:write']
  SPACE.union = []
  SPACE.caps = null
})

beforeEach(() => setCurrentWorkspace('s1', 'b1'))
afterEach(() => vi.unstubAllGlobals())

describe('GovernanceTagsPage : usages sur les assets (ticket db130ab5)', () => {
  it('compte, usages du tag choisi, tags non gérés à adopter', async () => {
    // Ticket aa63e0f2 : l'écriture relit aussi le compteur du brouillon de l'en-tête.
    const invalidated = vi.spyOn(QueryClient.prototype, 'invalidateQueries')
    const calls = setup()
    const user = userEvent.setup()
    await user.click(await screen.findByRole('button', { name: /pii/ }))
    const usages = await screen.findByRole('region', { name: 'Usages' })
    expect(within(usages).getByRole('link', { name: 'Order' })).toHaveAttribute(
      'href',
      '/curation?source=app&path=order.schema.yaml',
    )
    expect(usages).toHaveTextContent('finance')
    const unmanaged = screen.getByRole('region', { name: 'Tags non gérés' })
    expect(unmanaged).toHaveTextContent('finance')
    await user.click(within(unmanaged).getByRole('button', { name: 'Créer le tag géré' }))
    await waitFor(() => expect(calls.some((c) => c.method === 'POST' && c.path === BASE)).toBe(true))
    expect(JSON.parse(calls.find((c) => c.method === 'POST')!.body!)).toMatchObject({ id: 'finance' })
    await waitFor(() => expect(invalidated).toHaveBeenCalledWith({ queryKey: ['draft'] }))
    expect(invalidated).toHaveBeenCalledWith({ queryKey: ['draftChanges'] })
    invalidated.mockRestore()
  })
})

// Ticket b094a85b : la zone « clé: valeur » devinait le type de chaque valeur à
// l'enregistrement, et coupait les liens au premier « : » de leur libellé.
describe('GovernanceTagsPage : modifier un tag garde ce qui n’a pas été touché (ticket b094a85b)', () => {
  const TYPED = {
    ...TAG,
    links: { 'RGPD: article 9': 'https://exemple.org/rgpd', Wiki: 'https://wiki/pii' },
    properties: { code: '0042', actif: 'true', version: '1.10', seuil: 3, ouvert: false },
  }

  function setupTyped() {
    const calls: { method: string; path: string; body?: string }[] = []
    vi.stubGlobal(
      'fetch',
      vi.fn((path: string, init?: RequestInit) => {
        const method = init?.method ?? 'GET'
        calls.push({ method, path, body: init?.body as string | undefined })
        let body: unknown = {}
        if (path === BASE && method === 'GET') body = { tags: [TYPED], unmanaged: [] }
        else if (path === `${BASE}/usages`) body = { usages: {} }
        else if (method === 'PUT') body = TYPED
        // Modifier un tag demande `governance:write` dans l'espace regardé (ticket 86c29891).
        else if (path === '/api/spaces/s1/me') body = { capabilities: ['governance:read', 'governance:write'] }
        return Promise.resolve({ ok: true, status: 200, text: () => Promise.resolve(JSON.stringify(body)) })
      }),
    )
    render(
      <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
        <MemoryRouter>
          <GovernanceTagsPage />
        </MemoryRouter>
      </QueryClientProvider>,
    )
    return calls
  }

  async function editAndSave(calls: { method: string; body?: string }[], change: (user: ReturnType<typeof userEvent.setup>) => Promise<void>) {
    const user = userEvent.setup()
    await user.click(await screen.findByRole('button', { name: /pii/ }))
    await user.click(screen.getByRole('button', { name: 'Modifier' }))
    await change(user)
    await user.click(screen.getByRole('button', { name: 'Enregistrer' }))
    await waitFor(() => expect(calls.some((c) => c.method === 'PUT')).toBe(true))
    return JSON.parse(calls.find((c) => c.method === 'PUT')!.body!)
  }

  it('description seule modifiée : propriétés de même type et liens intacts', async () => {
    const calls = setupTyped()
    const sent = await editAndSave(calls, async (user) => {
      const desc = screen.getByLabelText('Description')
      await user.clear(desc)
      await user.type(desc, 'Données personnelles sensibles.')
    })
    expect(sent.description).toBe('Données personnelles sensibles.')
    expect(sent.properties).toEqual({ code: '0042', actif: 'true', version: '1.10', seuil: 3, ouvert: false })
    expect(sent.links).toEqual({ 'RGPD: article 9': 'https://exemple.org/rgpd', Wiki: 'https://wiki/pii' })
  })

  it('saisie nouvelle : type deviné comme avant ; ligne retirée : supprimée', async () => {
    const calls = setupTyped()
    const sent = await editAndSave(calls, async (user) => {
      const props = screen.getByLabelText('Propriétés (une ligne « clé: valeur »)')
      await user.clear(props)
      await user.type(props, 'code: 0042{Enter}limite: 7{Enter}strict: true')
    })
    // `code` retapé à l'identique garde son texte ; les autres lignes ont disparu.
    expect(sent.properties).toEqual({ code: '0042', limite: 7, strict: true })
  })
})

describe('GovernanceTagsPage : droits de l’espace courant (ticket 86c29891)', () => {
  it('écrire la gouvernance ailleurs ne donne ni « Nouveau tag » ni « Importer » ici', async () => {
    SPACE.session = []
    SPACE.union = ['governance:read', 'governance:write']
    SPACE.caps = ['governance:read']
    setup()
    expect(await screen.findByRole('button', { name: /pii/ })).toBeInTheDocument()
    expect(screen.queryByRole('button', { name: '+ Nouveau tag' })).not.toBeInTheDocument()
    expect(screen.queryByRole('button', { name: 'Importer YAML' })).not.toBeInTheDocument()
    expect(screen.queryByRole('button', { name: 'Créer le tag géré' })).not.toBeInTheDocument()
  })

  it('écrire la gouvernance ici donne « Nouveau tag »', async () => {
    SPACE.session = []
    SPACE.union = ['governance:read', 'governance:write']
    SPACE.caps = ['governance:read', 'governance:write']
    setup()
    expect(await screen.findByRole('button', { name: '+ Nouveau tag' })).toBeInTheDocument()
  })
})
