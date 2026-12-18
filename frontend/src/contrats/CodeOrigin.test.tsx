import { render, screen, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { MemoryRouter, Route, Routes } from 'react-router-dom'
import { afterEach, describe, expect, it, vi } from 'vitest'
import { ContratPage } from './ContratPage'

// Contrat reconstruit depuis le code (ticket 9ec29768) : en tête de la version, la source, la
// classe et le module ; sur chaque opération, la méthode, son fichier à la ligne dans la forge et
// la classe dans l'explorateur raw. Exemples inventés : une librairie en ligne.
vi.mock('./SwaggerView', () => ({ default: () => null }))
vi.mock('../workspace', () => ({ useWorkspace: () => ({ spaceId: 's1', branchId: 'b1' }) }))

const BASE = '/api/spaces/s1/branches/b1/contrats'
const FILE = 'src/Library/BooksController.cs'
const FORGE = 'https://forge.example.org/acme/librairie/blob/main/src/Library/BooksController.cs'

const detail = {
  key: 'CTR-LIVRES', name: 'Livres', format: 'openapi', path: 'contrats/ventes.ctr-livres.contrat.yaml',
  versions_deposited: 0, versions_raw: 1, versions_signaled: 0, documents: 0, problems: [],
  operations: [], flows: [], flow_count: 0, tags: [], tag_vocabulary: [],
  versions: [{ name: 'v1', origin: 'raw', file: '', source: 'librairie', path: 'books-controller.code.openapi.yaml', available: true, problems: [] }],
  document_list: [], schemas: [], schema_formats: [],
}

const readable = {
  openapi: '3.1.0', title: 'BooksController', version: '0.0.0', description: '', servers: [],
  operations: [
    {
      method: 'GET', path: '/books/{id}', summary: 'Lire un livre', description: '', operation_id: 'getBook',
      tags: [], deprecated: false, parameters: [], body: null, responses: [],
    },
  ],
  objects: [], schemas: {},
}

const code = {
  source: 'librairie',
  class_file: 'books-controller.schema.yaml',
  file: '',
  module_file: 'library-api.schema.yaml',
  main_file: FILE,
  main_forge_url: FORGE,
  operations: {
    'GET /books/{id}': {
      function: 'GetBook', file: FILE, line: 12, forge_url: `${FORGE}#L12`,
      roles: ['Librarian', 'Admin'], policies: ['CanRead'], route_attribute: '',
    },
  },
  unplaced: [{ function: 'Hidden', file: FILE, line: 58, forge_url: null, verb: 'GET', reason: 'route-unknown' }],
  collisions: [],
}

function setup(version: Record<string, unknown>, capabilities = ['contrats:read', 'sources:read']) {
  vi.stubGlobal(
    'fetch',
    vi.fn((path: string) => {
      let body: unknown = detail
      if (path === '/api/session') body = { authenticated: true, capabilities }
      else if (path === `${BASE}/CTR-LIVRES/versions/v1`)
        body = { name: 'v1', format: 'openapi', file: 'x', text: 'openapi: 3.1.0\n', readable, view: null, readable_error: null, ...version }
      return Promise.resolve({ ok: true, status: 200, text: () => Promise.resolve(JSON.stringify(body)) })
    }),
  )
  render(
    <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
      <MemoryRouter initialEntries={['/contrats/CTR-LIVRES']}>
        <Routes>
          <Route path="/contrats/:key" element={<ContratPage />} />
        </Routes>
      </MemoryRouter>
    </QueryClientProvider>,
  )
}

async function openVersion() {
  await userEvent.click(within(await screen.findByRole('region', { name: 'Versions' })).getAllByRole('row')[1])
  await screen.findByRole('tab', { name: 'Texte brut' })
}

afterEach(() => vi.unstubAllGlobals())

describe('Contrat reconstruit depuis le code', () => {
  it('en tête : source, classe et module vers l’explorateur raw, fichier vers la forge', async () => {
    setup({ code })
    await openVersion()
    const head = screen.getByRole('group', { name: 'Reconstruit depuis le code' })
    expect(within(head).getByText('librairie')).toBeInTheDocument()
    expect(within(head).getByRole('link', { name: 'books-controller.schema.yaml' })).toHaveAttribute(
      'href',
      '/sources?tab=raw&source=librairie&sel=books-controller.schema.yaml',
    )
    expect(within(head).getByRole('link', { name: 'library-api.schema.yaml' })).toBeInTheDocument()
    expect(within(head).getByRole('link', { name: 'Ouvrir dans la forge' })).toHaveAttribute('href', FORGE)
    // Point d'entrée non placé, sans forge : fichier et ligne en texte.
    expect(within(head).getByText('1 point d’entrée non placé')).toBeInTheDocument()
    expect(within(head).getByText(`${FILE}:58`).tagName).toBe('SPAN')
  })

  it('sur l’opération : méthode, fichier à la ligne, classe, rôles et politiques', async () => {
    setup({ code })
    await openVersion()
    const op = await screen.findByRole('group', { name: 'Dans le code' })
    expect(within(op).getByText('GetBook')).toBeInTheDocument()
    expect(within(op).getByRole('link', { name: `${FILE}:12` })).toHaveAttribute('href', `${FORGE}#L12`)
    expect(within(op).getByRole('link', { name: 'Ouvrir la classe dans l’explorateur raw' })).toHaveAttribute(
      'href',
      '/sources?tab=raw&source=librairie&sel=books-controller.schema.yaml',
    )
    expect(within(op).getByText('Librarian, Admin')).toBeInTheDocument()
    expect(within(op).getByText('CanRead')).toBeInTheDocument()
  })

  it('sans sources:read : pas de lien vers l’explorateur raw, le lien forge reste', async () => {
    setup({ code }, ['contrats:read'])
    await openVersion()
    const op = await screen.findByRole('group', { name: 'Dans le code' })
    expect(within(op).queryByRole('link', { name: 'Ouvrir la classe dans l’explorateur raw' })).toBeNull()
    expect(within(op).getByRole('link', { name: `${FILE}:12` })).toBeInTheDocument()
    const head = screen.getByRole('group', { name: 'Reconstruit depuis le code' })
    expect(within(head).queryByRole('link', { name: 'books-controller.schema.yaml' })).toBeNull()
  })

  it('contrat qui n’est pas reconstruit : rien de nouveau', async () => {
    setup({ code: null })
    await openVersion()
    expect(screen.queryByRole('group', { name: 'Reconstruit depuis le code' })).toBeNull()
    expect(screen.queryByRole('group', { name: 'Dans le code' })).toBeNull()
  })
})
