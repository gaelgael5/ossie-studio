import { render, screen, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { MemoryRouter, Route, Routes } from 'react-router-dom'
import { afterEach, describe, expect, it, vi } from 'vitest'
import { ContratPage } from './ContratPage'

// Onglet « Swagger » d'une version de contrat : la vue Swagger UI standard, à côté de la
// lecture facile, pour les versions OpenAPI seulement. La bibliothèque est remplacée par un
// double : ce qui compte ici est quand l'onglet existe et ce qu'il reçoit (le texte déposé).
vi.mock('./SwaggerView', () => ({
  default: ({ spec }: { spec: string }) => <pre aria-label="Vue Swagger">{spec}</pre>,
}))
vi.mock('../workspace', () => ({ useWorkspace: () => ({ spaceId: 's1', branchId: 'b1' }) }))

const BASE = '/api/spaces/s1/branches/b1/contrats'
const TEXT = 'openapi: 3.0.3\ninfo:\n  title: API de test\n  version: "1"\npaths: {}\n'

function detail(format: string) {
  return {
    key: 'CTR-TEST', name: 'Contrat de test', format, path: 'contrats/tests.ctr-test.contrat.yaml',
    versions_deposited: 1, versions_raw: 0, versions_signaled: 0, documents: 0, problems: [],
    operations: [], flows: [], flow_count: 0, tags: [], tag_vocabulary: [],
    versions: [{ name: '1.0', origin: 'deposited', file: 'versions/1.0.yaml', source: '', path: '', available: true, problems: [] }],
    document_list: [], schemas: [], schema_formats: [],
  }
}

function setup(format: string, version: Record<string, unknown>) {
  vi.stubGlobal(
    'fetch',
    vi.fn((path: string) => {
      let body: unknown = detail(format)
      if (path === '/api/session') body = { authenticated: true, capabilities: ['contrats:read'] }
      else if (path === `${BASE}/CTR-TEST/versions/1.0`)
        body = { name: '1.0', format, file: 'versions/1.0.yaml', text: TEXT, readable: null, view: null, readable_error: null, ...version }
      return Promise.resolve({ ok: true, status: 200, text: () => Promise.resolve(JSON.stringify(body)) })
    }),
  )
  render(
    <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
      <MemoryRouter initialEntries={['/contrats/CTR-TEST']}>
        <Routes>
          <Route path="/contrats/:key" element={<ContratPage />} />
        </Routes>
      </MemoryRouter>
    </QueryClientProvider>,
  )
}

async function openVersion() {
  await userEvent.click(within(await screen.findByRole('region', { name: 'Versions' })).getByRole('button', { name: 'Afficher' }))
  await screen.findByRole('tab', { name: 'Texte brut' })
}

afterEach(() => vi.unstubAllGlobals())

describe('Onglet Swagger d’une version de contrat', () => {
  it('version OpenAPI illisible : l’onglet Swagger existe et reçoit le texte déposé', async () => {
    setup('openapi', { readable_error: 'paths manquant' })
    await openVersion()
    // La lecture facile garde sa place par défaut ; Swagger est un onglet de plus.
    expect(screen.getByRole('tab', { name: 'Lecture facile' })).toHaveAttribute('aria-selected', 'true')
    await userEvent.click(screen.getByRole('tab', { name: 'Swagger' }))
    expect(screen.getByRole('tab', { name: 'Swagger' })).toHaveAttribute('aria-selected', 'true')
    expect((await screen.findByLabelText('Vue Swagger')).textContent).toBe(TEXT)
    await userEvent.click(screen.getByRole('tab', { name: 'Texte brut' }))
    expect(screen.queryByLabelText('Vue Swagger')).toBeNull()
  })

  it('version OpenAPI sans lecture facile : Swagger et texte brut, texte brut ouvert', async () => {
    setup('openapi', {})
    await openVersion()
    expect(screen.queryByRole('tab', { name: 'Lecture facile' })).toBeNull()
    expect(screen.getByRole('tab', { name: 'Texte brut' })).toHaveAttribute('aria-selected', 'true')
    await userEvent.click(screen.getByRole('tab', { name: 'Swagger' }))
    expect(await screen.findByLabelText('Vue Swagger')).toBeInTheDocument()
  })

  it('version d’un autre format : pas d’onglet Swagger', async () => {
    setup('graphql', { readable_error: 'schéma vide' })
    await openVersion()
    expect(screen.queryByRole('tab', { name: 'Swagger' })).toBeNull()
  })
})
