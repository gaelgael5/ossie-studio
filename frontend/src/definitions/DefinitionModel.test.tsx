import { render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { MemoryRouter, Route, Routes } from 'react-router-dom'
import { afterEach, describe, expect, it, vi } from 'vitest'
import { DefinitionModelSection } from './DefinitionModelSection'
import { DefinitionPage } from './DefinitionPage'

// Le modèle des définitions (ticket 9e8b6b9c) : la section des Réglages et le bloc
// « Propriétés » de la fiche. Exemples inventés : le glossaire d'une librairie.

vi.mock('../workspace', () => ({ useWorkspace: () => ({ spaceId: 's1', branchId: 'b1' }) }))
// L'éditeur des descriptions (BlockNote) ne tourne pas dans jsdom : un champ simple.
vi.mock('../components/MarkdownEditor', () => ({
  default: function FakeEditor({ initial, label }: { initial: string; label: string }) {
    return <textarea aria-label={`éditeur ${label}`} defaultValue={initial} />
  },
}))

const BASE = '/api/spaces/s1/branches/b1/definitions'
const FIXED = ['cle', 'terme', 'definition', 'synonymes', 'proprietes']
const STATUT = { type: 'string', title: 'Statut éditorial', enum: ['brouillon', 'valide'] }

function model(properties: Record<string, unknown>) {
  const document = { type: 'object', properties }
  const names = Object.keys(properties)
  return {
    path: 'definitions/_modele/definition.schema.yaml',
    extend_path: 'definitions/_modele/definition.extend.yaml',
    document,
    yaml: names.length
      ? `type: object\nproperties:\n${names.map((n) => `  ${n}:\n    type: string\n`).join('')}`
      : 'type: object\nproperties: {}\n',
    proprietes: {},
    usage: Object.fromEntries(names.map((n) => [n, 0])),
    fixed: FIXED,
    state: null,
  }
}

const EBOOK = {
  key: 'livre-numerique',
  term: 'Livre numérique',
  synonyms: [],
  domain: '',
  domain_slug: null,
  domain_label: '',
  owner: '',
  excerpt: '',
  path: 'definitions/livre-numerique.yaml',
  problems: [],
  state: null,
  culture: 'fr',
  culture_detected: 'fr',
  culture_chosen: null,
  synonym_cultures: {},
  plurals_enabled: true,
  plurals: [],
  culture_names: [],
  text: 'Ouvrage diffusé en fichier.',
  objects: [],
  datasets: [],
  fields: [],
  properties: [],
}

function stub(capabilities: string[], served: unknown, detail: unknown = EBOOK) {
  const calls: { method: string; path: string; body?: string }[] = []
  vi.stubGlobal(
    'fetch',
    vi.fn((path: string, init?: RequestInit) => {
      const method = init?.method ?? 'GET'
      calls.push({ method, path, body: init?.body as string | undefined })
      let body: unknown = {}
      if (path === '/api/session') body = { authenticated: true, capabilities }
      else if (path === `${BASE}/-/modele`) body = served
      else if (path === `${BASE}/livre-numerique/emplois`) body = { objects: null, documents: null }
      else if (path === `${BASE}/livre-numerique`) body = method === 'PUT' ? { ...(detail as object), ...JSON.parse(String(init?.body)) } : detail
      else if (path === `${BASE}/apercu`) body = { culture: 'fr', culture_detected: 'fr', plurals: [] }
      else if (path.startsWith(BASE)) body = { definitions: [], problems: [], domains: [], total: 0 }
      return Promise.resolve({ ok: true, status: 200, text: () => Promise.resolve(JSON.stringify(body)) })
    }),
  )
  return calls
}

function client() {
  return new QueryClient({ defaultOptions: { queries: { retry: false } } })
}

afterEach(() => {
  vi.unstubAllGlobals()
})

describe('Réglages › Définitions : le modèle (ticket 9e8b6b9c)', () => {
  it('sans cartographie:write, tout est en lecture seule ; les champs fixes au-dessus', async () => {
    stub(['definitions:read'], model({ statut: STATUT }))
    render(
      <QueryClientProvider client={client()}>
        <DefinitionModelSection />
      </QueryClientProvider>,
    )
    expect(await screen.findByText(/Lecture seule : modifier le modèle/)).toBeInTheDocument()
    const fixed = screen.getByRole('group', { name: 'Champs fixes d’une définition' })
    expect(within(fixed).getByText('terme')).toBeInTheDocument()
    expect(screen.queryByRole('button', { name: 'Enregistrer' })).not.toBeInTheDocument()
  })

  it('avec cartographie:write, on enregistre ; un nom égal à un champ fixe est signalé', async () => {
    stub(['definitions:read', 'cartographie:write'], model({ terme: { type: 'string' } }))
    render(
      <QueryClientProvider client={client()}>
        <DefinitionModelSection />
      </QueryClientProvider>,
    )
    expect(await screen.findByRole('alert')).toHaveTextContent('« terme » est un champ fixe des définitions')
    expect(screen.getByRole('button', { name: 'Enregistrer' })).toBeDisabled()
    expect(screen.queryByText(/Lecture seule/)).not.toBeInTheDocument()
  })
})

describe('Fiche d’une définition : le bloc « Propriétés » (ticket 9e8b6b9c)', () => {
  function renderPage() {
    render(
      <QueryClientProvider client={client()}>
        <MemoryRouter initialEntries={['/definitions/livre-numerique']}>
          <Routes>
            <Route path="/definitions/:key" element={<DefinitionPage />} />
          </Routes>
        </MemoryRouter>
      </QueryClientProvider>,
    )
  }

  it('sans propriété au modèle, la fiche n’a pas de bloc « Propriétés »', async () => {
    stub(['definitions:read'], model({}))
    renderPage()
    expect(await screen.findByRole('heading', { name: 'Livre numérique' })).toBeInTheDocument()
    await waitFor(() => expect(screen.getByRole('region', { name: 'Définition' })).toBeInTheDocument())
    expect(screen.queryByRole('region', { name: 'Propriétés' })).not.toBeInTheDocument()
  })

  it('les valeurs se lisent, et partent avec la définition enregistrée', async () => {
    const calls = stub(['definitions:read', 'definitions:write'], model({ statut: STATUT }), {
      ...EBOOK,
      added_properties: { statut: 'valide' },
    })
    renderPage()
    const block = await screen.findByRole('region', { name: 'Propriétés' })
    expect(await within(block).findByText('valide')).toBeInTheDocument()
    await userEvent.click(screen.getByRole('button', { name: 'Modifier' }))
    await userEvent.clear(screen.getByLabelText('Exemple'))
    await userEvent.type(screen.getByLabelText('Exemple'), 'Un roman lu sur liseuse.')
    await userEvent.click(screen.getByRole('button', { name: 'Enregistrer' }))
    await waitFor(() => expect(calls.some((c) => c.method === 'PUT')).toBe(true))
    const put = calls.find((c) => c.method === 'PUT')!
    expect(JSON.parse(String(put.body)).added_properties).toEqual({ statut: 'valide' })
  })
})
