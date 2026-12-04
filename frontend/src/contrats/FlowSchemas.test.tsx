import { render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { MemoryRouter } from 'react-router-dom'
import { afterEach, describe, expect, it, vi } from 'vitest'
import { FlowContractsEditor } from './FlowContractsControl'

// Relation Flux → schéma complémentaire (ticket 3d6e0c06) : après l'opération, un schéma
// facultatif parmi ceux de cette opération, puis une version facultative.

vi.mock('../workspace', () => ({ useWorkspace: () => ({ spaceId: 's1', branchId: 'b1' }) }))

const schema = (key: string, operation: string, versions: string[]) => ({
  key, name: key.toUpperCase(), operation, format: 'json-schema', recognition: '', next_version: 'v1', problems: [], flows: [],
  versions: versions.map((name) => ({ name, file: 'f', url: '', fetched_at: '', available: true })),
})
const DETAIL = {
  key: 'CTR-A', name: 'A', format: 'openapi', path: 'p', versions_deposited: 1, versions_raw: 0, versions_signaled: 0,
  documents: 0, problems: [], versions: [], document_list: [], flows: [], operations: ['GET /etat', 'POST /messages'],
  schemas: [schema('commande-creee', 'POST /messages', ['1.0', '1.1']), schema('etat', 'GET /etat', ['1.0'])],
}

function setup(value: unknown, editable = true) {
  const onChange = vi.fn()
  vi.stubGlobal(
    'fetch',
    vi.fn((url: string) => {
      let body: unknown = DETAIL
      if (url === '/api/session') body = { authenticated: true, capabilities: ['contrats:read', 'cartographie:write'] }
      return Promise.resolve({ ok: true, status: 200, text: () => Promise.resolve(JSON.stringify(body)) })
    }),
  )
  render(
    <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
      <MemoryRouter>
        <FlowContractsEditor value={value} editable={editable} onChange={onChange} />
      </MemoryRouter>
    </QueryClientProvider>,
  )
  return onChange
}

afterEach(() => vi.unstubAllGlobals())

describe('Relation Flux → schéma complémentaire (ticket 3d6e0c06)', () => {
  it('seuls les schémas de l’opération choisie sont proposés ; choisir l’ajoute sans version', async () => {
    const onChange = setup([{ contrat: 'CTR-A', operation: 'POST /messages' }])
    const choice = await screen.findByLabelText('Schéma complémentaire de POST /messages')
    await waitFor(() => expect(within(choice).getAllByRole('option')).toHaveLength(2))
    expect(within(choice).getAllByRole('option').map((o) => o.textContent)).toEqual(['Aucun schéma (opération entière)', 'COMMANDE-CREEE'])
    await userEvent.selectOptions(choice, 'commande-creee')
    expect(onChange).toHaveBeenCalledWith([{ contrat: 'CTR-A', operation: 'POST /messages', schema: 'commande-creee' }])
  })

  it('la version se choisit ensuite ; vide = la dernière', async () => {
    const onChange = setup([{ contrat: 'CTR-A', operation: 'POST /messages', schema: 'commande-creee' }])
    const version = await screen.findByLabelText('Version du schéma commande-creee')
    await waitFor(() => expect(within(version).getAllByRole('option')).toHaveLength(3))
    expect(version).toHaveValue('')
    await userEvent.selectOptions(version, '1.1')
    expect(onChange).toHaveBeenCalledWith([{ contrat: 'CTR-A', operation: 'POST /messages', schema: 'commande-creee', version: '1.1' }])
  })

  it('changer d’opération retire le schéma et sa version', async () => {
    const onChange = setup([{ contrat: 'CTR-A', operation: 'POST /messages', schema: 'commande-creee', version: '1.0' }])
    const operation = await screen.findByLabelText('Opération du contrat CTR-A')
    await waitFor(() => expect(within(operation).getAllByRole('option')).toHaveLength(3))
    await userEvent.selectOptions(operation, 'GET /etat')
    expect(onChange).toHaveBeenCalledWith([{ contrat: 'CTR-A', operation: 'GET /etat' }])
  })

  it('en lecture : la fiche montre le schéma (lien) et sa version', async () => {
    setup([{ contrat: 'CTR-A', operation: 'POST /messages', schema: 'commande-creee', version: '1.1' }], false)
    const link = await screen.findByRole('link', { name: 'schéma commande-creee' })
    expect(link).toHaveAttribute('href', '/contrats/CTR-A')
    expect(screen.getByText(/\(1\.1\)/)).toBeInTheDocument()
  })
})
