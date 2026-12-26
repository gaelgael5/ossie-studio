import { render, screen, waitFor } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { MemoryRouter, Route, Routes } from 'react-router'
import { afterEach, describe, expect, it, vi } from 'vitest'
import { DefinitionPage } from './DefinitionPage'

// Bug C7 (cause commune n° 4, ticket 83b95514) : « Modifier » et « Ajouter une culture »
// repartent de la dernière lecture de la fiche, pas des valeurs lues à son ouverture ;
// « Enregistrer » n'écrase plus ce qui a été écrit ailleurs entre-temps.

vi.mock('../workspace', () => ({ useWorkspace: () => ({ spaceId: 's1', branchId: 'b1' }) }))
vi.mock('../components/MarkdownEditor', () => ({
  default: function FakeEditor({ initial, onChange, label }: { initial: string; onChange?: (m: string) => void; label: string }) {
    return <textarea aria-label={`éditeur ${label}`} defaultValue={initial} onChange={(e) => onChange?.(e.target.value)} />
  },
}))

const BASE = '/api/spaces/s1/branches/b1/definitions'

function detailOf(text: string, synonyms: string[], extra: Record<string, unknown> = {}) {
  return {
    key: 'client-actif',
    term: 'Client actif',
    text,
    synonyms,
    domain: '',
    domain_slug: null,
    domain_label: '',
    owner: 'Direction commerciale',
    excerpt: '',
    path: 'definitions/client-actif.yaml',
    problems: [],
    state: null,
    culture: 'fr',
    culture_detected: 'fr',
    culture_chosen: null,
    synonym_cultures: {},
    plurals_enabled: true,
    plurals: [],
    culture_names: [],
    objects: [],
    datasets: [],
    fields: [],
    properties: [],
    ...extra,
  }
}

const OPENED = detailOf('Un client qui a commandé dans les douze derniers mois.', ['client en activité'])
const ELSEWHERE = detailOf('Un client qui a commandé dans les vingt-quatre derniers mois.', [
  'client en activité',
  'acheteur récent',
])

function setup(first: Record<string, unknown> = OPENED) {
  const server = { current: first, puts: [] as Record<string, unknown>[] }
  vi.stubGlobal(
    'fetch',
    vi.fn((path: string, init?: RequestInit) => {
      const method = init?.method ?? 'GET'
      let body: unknown = {}
      if (path === '/api/session') body = { authenticated: true, capabilities: ['definitions:read', 'definitions:write'] }
      else if (path === `${BASE}/client-actif` && method === 'PUT') {
        const sent = JSON.parse(String(init?.body)) as Record<string, unknown>
        server.puts.push(sent)
        server.current = { ...server.current, ...sent }
        body = server.current
      } else if (path === `${BASE}/client-actif/emplois`) body = { objects: null, documents: null }
      else if (path === `${BASE}/client-actif`) body = server.current
      else if (path.startsWith(BASE) && !path.startsWith(`${BASE}/`)) body = { definitions: [], problems: [], domains: [], unknown_domains: [], total: 0 }
      return Promise.resolve({ ok: true, status: 200, text: () => Promise.resolve(JSON.stringify(body)) })
    }),
  )
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  render(
    <QueryClientProvider client={client}>
      <MemoryRouter initialEntries={['/definitions/client-actif']}>
        <Routes>
          <Route path="/definitions/:key" element={<DefinitionPage />} />
        </Routes>
      </MemoryRouter>
    </QueryClientProvider>,
  )
  return { server, client }
}

afterEach(() => {
  vi.unstubAllGlobals()
})

describe('Définitions — « Modifier » repart de la dernière lecture (bug C7)', () => {
  it('une écriture faite ailleurs pendant la lecture est gardée par « Enregistrer »', async () => {
    const { server, client } = setup()
    await screen.findByText(/douze derniers mois/)
    server.current = ELSEWHERE
    await client.invalidateQueries()
    await screen.findByText(/vingt-quatre derniers mois/)

    await userEvent.click(screen.getByRole('button', { name: 'Modifier' }))
    expect(screen.getByLabelText('éditeur Définition')).toHaveValue('Un client qui a commandé dans les vingt-quatre derniers mois.')
    const owner = document.getElementById('definition-owner') as HTMLInputElement
    expect(owner).toHaveValue('Direction commerciale')
    await userEvent.clear(owner)
    await userEvent.type(owner, 'Direction des ventes')
    await userEvent.click(screen.getByRole('button', { name: 'Enregistrer' }))
    await waitFor(() => expect(server.puts).toHaveLength(1))
    expect(server.puts[0].text).toContain('vingt-quatre')
    expect(server.puts[0].synonyms).toEqual(['client en activité', 'acheteur récent'])
    expect(server.puts[0].owner).toBe('Direction des ventes')
  })

  it('juste après « Modifier », sans frappe, rien n’est à enregistrer', async () => {
    const { server, client } = setup()
    await screen.findByText(/douze derniers mois/)
    server.current = ELSEWHERE
    await client.invalidateQueries()
    await screen.findByText(/vingt-quatre derniers mois/)
    await userEvent.click(screen.getByRole('button', { name: 'Modifier' }))
    expect(screen.getByRole('button', { name: 'Enregistrer' })).toBeDisabled()
  })

  it('« Ajouter une culture » part aussi de la dernière lecture, puis ajoute son panneau', async () => {
    const { server, client } = setup()
    await screen.findByText(/douze derniers mois/)
    server.current = ELSEWHERE
    await client.invalidateQueries()
    await screen.findByText(/vingt-quatre derniers mois/)
    await userEvent.click(screen.getByRole('button', { name: 'Ajouter une culture' }))
    expect(screen.getByLabelText('éditeur Définition')).toHaveValue('Un client qui a commandé dans les vingt-quatre derniers mois.')
    expect(document.getElementById('definition-owner')).toHaveValue('Direction commerciale')
  })

  it('« Annuler » puis « Modifier » : les valeurs de la fiche en lecture ; champs absents : vides, sans exception', async () => {
    const sparse = detailOf('Texte.', [])
    const { server, client } = setup(sparse)
    await screen.findByText('Texte.')
    await userEvent.click(screen.getByRole('button', { name: 'Modifier' }))
    await userEvent.click(screen.getByRole('button', { name: 'Annuler' }))
    server.current = detailOf('Texte relu.', ['relu'])
    await client.invalidateQueries()
    await screen.findByText('Texte relu.')
    await userEvent.click(screen.getByRole('button', { name: 'Modifier' }))
    expect(screen.getByLabelText('éditeur Définition')).toHaveValue('Texte relu.')
    expect(screen.getByRole('button', { name: 'Enregistrer' })).toBeDisabled()
  })
})
