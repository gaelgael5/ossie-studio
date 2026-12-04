import { fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { MemoryRouter, Route, Routes } from 'react-router-dom'
import { afterEach, describe, expect, it, vi } from 'vitest'
import { ContratPage } from './ContratPage'
import { ContractDropZone, refusal } from './ContractDropZone'

// Ticket ac698745 : déposer une version par glisser-déposer, version préremplie.

const BASE = '/api/spaces/s1/branches/b1/contrats'
vi.mock('../workspace', () => ({ useWorkspace: () => ({ spaceId: 's1', branchId: 'b1' }) }))

const DETAIL = {
  key: 'CTR-A', name: 'API A', format: 'openapi', path: 'contrats/ctr-a/contrat.yaml',
  versions_deposited: 1, versions_raw: 0, versions_signaled: 0, documents: 0, problems: [],
  operations: [], flows: [], flow_count: 0, tags: [], tag_vocabulary: [],
  versions: [{ name: 'v2', origin: 'deposited', file: 'versions/v2.yaml', source: '', path: '', available: true, problems: [] }],
  document_list: [],
}

function setup(analysis: Record<string, unknown>, capabilities = ['contrats:read', 'contrats:write']) {
  vi.stubGlobal(
    'fetch',
    vi.fn((path: string) => {
      let body: unknown = DETAIL
      if (path === '/api/session') body = { authenticated: true, capabilities }
      else if (path === `${BASE}/CTR-A/versions/analyser`) body = analysis
      return Promise.resolve({ ok: true, status: 200, text: () => Promise.resolve(JSON.stringify(body)) })
    }),
  )
  render(
    <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
      <MemoryRouter initialEntries={['/contrats/CTR-A']}>
        <Routes>
          <Route path="/contrats/:key" element={<ContratPage />} />
        </Routes>
      </MemoryRouter>
    </QueryClientProvider>,
  )
}

afterEach(() => vi.unstubAllGlobals())

const OK = { valid: true, error: null, format: 'openapi', detected_format: 'openapi', replaces: false, taken_by_raw: false }

function drop(zone: HTMLElement, files: File[]) {
  fireEvent.drop(zone, { dataTransfer: { files, items: [] } })
}

describe('Déposer une version par glisser-déposer (ticket ac698745)', () => {
  it('glisser un OpenAPI 2.3.0 sur la fiche : fenêtre ouverte, version lue dans le fichier', async () => {
    setup({ ...OK, suggested_name: '2.3.0', suggested_from: 'file', declared_version: '2.3.0' })
    const zone = await screen.findByRole('button', { name: /Déposez le fichier du contrat ici/ })
    fireEvent.dragOver(zone)
    expect(zone).toHaveClass('contract-drop-over')
    drop(zone, [new File(['openapi: 3.0.0\n'], 'openapi.yaml')])
    const dialog = await screen.findByRole('dialog', { name: 'Déposer une version' })
    await waitFor(() => expect(within(dialog).getByLabelText('Nom de la version')).toHaveValue('2.3.0'))
    expect(within(dialog).getByText(/lue dans le fichier \(info\.version\)/)).toBeInTheDocument()
  })

  it('sans version dans le fichier : indication « version suivante »', async () => {
    setup({ ...OK, suggested_name: 'v3', suggested_from: 'next' })
    drop(await screen.findByRole('button', { name: /Déposez le fichier/ }), [new File(['type Query { a: Int }'], 's.graphql')])
    const dialog = await screen.findByRole('dialog', { name: 'Déposer une version' })
    await waitFor(() => expect(within(dialog).getByLabelText('Nom de la version')).toHaveValue('v3'))
    expect(within(dialog).getByText(/proposée : version suivante/)).toBeInTheDocument()
    // Champ modifiable : l'indication part quand le nom change.
    await userEvent.type(within(dialog).getByLabelText('Nom de la version'), '-b')
    expect(within(dialog).queryByText(/version suivante/)).not.toBeInTheDocument()
  })

  it('plusieurs fichiers ou un fichier vide : message, rien n’est analysé', async () => {
    setup({ ...OK, suggested_name: 'v3', suggested_from: 'next' })
    const zone = await screen.findByRole('button', { name: /Déposez le fichier/ })
    drop(zone, [new File(['a'], 'a.yaml'), new File(['b'], 'b.yaml')])
    expect(await screen.findByRole('alert')).toHaveTextContent('Un seul fichier à la fois.')
    drop(zone, [new File([], 'vide.yaml')])
    expect(await screen.findByText('Ce fichier est vide.')).toBeInTheDocument()
    expect(screen.queryByRole('dialog')).not.toBeInTheDocument()
    const calls = (fetch as unknown as { mock: { calls: [string][] } }).mock.calls
    expect(calls.some(([p]) => p.endsWith('/analyser'))).toBe(false)
  })

  it('sans « Contrats : modifier » : pas de zone de dépôt', async () => {
    setup({ ...OK, suggested_name: 'v3' }, ['contrats:read'])
    await screen.findByRole('heading', { level: 1, name: 'API A' })
    expect(screen.queryByRole('button', { name: /Déposez le fichier/ })).not.toBeInTheDocument()
  })
})

describe('refusal', () => {
  it('dossier : refusé', () => {
    const items = [{ webkitGetAsEntry: () => ({ isDirectory: true }) }] as unknown as DataTransferItemList
    expect(refusal([new File(['x'], 'dossier')], items)).toBe('contratDropFolder')
    expect(refusal([new File(['x'], 'a.yaml')])).toBeNull()
  })

  it('le clic choisit un fichier comme le dépôt', async () => {
    const onFile = vi.fn()
    render(<ContractDropZone onFile={onFile} />)
    await userEvent.upload(screen.getByLabelText('Fichier'), new File(['x: 1'], 'c.yaml'))
    await waitFor(() => expect(onFile).toHaveBeenCalledWith({ name: 'c.yaml', content: 'x: 1' }))
  })
})
