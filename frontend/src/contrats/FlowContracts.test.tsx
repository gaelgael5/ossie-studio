import { render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { MemoryRouter } from 'react-router-dom'
import { afterEach, describe, expect, it, vi } from 'vitest'
import { FlowContractsEditor } from './FlowContractsControl'

// Relation Flux → contrats (ticket 38b57b11) : la liste des contrats d'un flux, et
// l'ajout d'un contrat puis d'une opération parmi les siennes seulement.

vi.mock('../workspace', () => ({ useWorkspace: () => ({ spaceId: 's1', branchId: 'b1' }) }))

const BASE = '/api/spaces/s1/branches/b1/contrats'

function summary(key: string, name: string) {
  return { key, name, format: 'openapi', path: 'p', versions_deposited: 1, versions_raw: 0, versions_signaled: 0, documents: 0, problems: [], state: null }
}

function setup(value: unknown, capabilities = ['contrats:read', 'cartographie:write'], editable = true) {
  const onChange = vi.fn()
  vi.stubGlobal(
    'fetch',
    vi.fn((url: string) => {
      let body: unknown = {}
      if (url === '/api/session') body = { authenticated: true, capabilities }
      else if (url === BASE) body = { contracts: [summary('CTR-COMMANDES', 'API Commandes'), summary('CTR-CLIENTS', 'API Clients')], problems: [], formats: [] }
      else if (url === `${BASE}/CTR-COMMANDES`) {
        body = { ...summary('CTR-COMMANDES', 'API Commandes'), versions: [], document_list: [], flows: [], operations: ['GET /commandes', 'POST /commandes'] }
      } else if (url === `${BASE}/CTR-TEST`) {
        // Un contrat de fichiers (ticket 9d0054a7) : des fichiers, pas d'opération.
        body = {
          ...summary('CTR-TEST', 'Contrat de test'),
          format: 'fichiers',
          versions: [],
          document_list: [],
          flows: [],
          operations: [],
          files: [
            { key: 'fichier-a', name: 'FICHIER_A' },
            { key: 'fichier-b', name: 'FICHIER_B' },
          ],
        }
      } else if (url === `${BASE}/CTR-CLIENTS`) {
        body = { ...summary('CTR-CLIENTS', 'API Clients'), versions: [], document_list: [], flows: [], operations: ['GET /clients'] }
      }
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

describe('Relation Flux → contrats (ticket 38b57b11)', () => {
  it('liste les contrats du flux, avec lien et opération', async () => {
    setup([{ contrat: 'CTR-COMMANDES', operation: 'POST /commandes' }, { contrat: 'CTR-CLIENTS' }])
    expect(await screen.findByRole('link', { name: 'CTR-COMMANDES' })).toHaveAttribute('href', '/contrats/CTR-COMMANDES')
    expect(await screen.findByLabelText('Opération du contrat CTR-COMMANDES')).toHaveValue('POST /commandes')
    expect(screen.getByLabelText('Opération du contrat CTR-CLIENTS')).toHaveValue('')
  })

  it('choisir un contrat l’ajoute aussitôt, sans autre bouton (Gael, 02/12 : « l’enregistrement ne s’active pas »)', async () => {
    const onChange = setup([{ contrat: 'CTR-CLIENTS' }])
    await userEvent.click(await screen.findByRole('button', { name: '+ Ajouter un contrat' }))
    const contract = screen.getByLabelText('Contrat')
    await waitFor(() => expect(within(contract).getAllByRole('option')).toHaveLength(3))
    await userEvent.selectOptions(contract, 'CTR-COMMANDES')
    expect(onChange).toHaveBeenCalledWith([{ contrat: 'CTR-CLIENTS' }, { contrat: 'CTR-COMMANDES' }])
    expect(screen.queryByRole('button', { name: 'Ajouter' })).not.toBeInTheDocument()
  })

  it('l’opération se choisit sur la ligne : seules celles du contrat sont proposées', async () => {
    const onChange = setup([{ contrat: 'CTR-CLIENTS' }, { contrat: 'CTR-COMMANDES' }])
    const operation = await screen.findByLabelText('Opération du contrat CTR-COMMANDES')
    await waitFor(() => expect(within(operation).getAllByRole('option')).toHaveLength(3))
    expect(within(operation).getAllByRole('option').map((o) => o.textContent)).toEqual([
      'Toutes les opérations (contrat entier)',
      'GET /commandes',
      'POST /commandes',
    ])
    await userEvent.selectOptions(operation, 'POST /commandes')
    expect(onChange).toHaveBeenCalledWith([{ contrat: 'CTR-CLIENTS' }, { contrat: 'CTR-COMMANDES', operation: 'POST /commandes' }])
  })

  it('retirer un contrat ; la liste vide efface la propriété', async () => {
    const onChange = setup([{ contrat: 'CTR-CLIENTS' }])
    await userEvent.click(await screen.findByRole('button', { name: 'Retirer le contrat CTR-CLIENTS' }))
    expect(onChange).toHaveBeenCalledWith(undefined)
  })
})

describe('Relation Flux → contrat de fichiers et fichier (ticket 9d0054a7)', () => {
  it('un contrat de fichiers propose ses fichiers par leur nom, pas d’opération', async () => {
    const onChange = setup([{ contrat: 'CTR-TEST' }])
    const file = await screen.findByLabelText('Fichier du contrat CTR-TEST')
    expect(within(file).getAllByRole('option').map((o) => o.textContent)).toEqual(['Tous les fichiers (contrat entier)', 'FICHIER_A', 'FICHIER_B'])
    expect(screen.queryByLabelText('Opération du contrat CTR-TEST')).not.toBeInTheDocument()
    await userEvent.selectOptions(file, 'FICHIER_B')
    expect(onChange).toHaveBeenCalledWith([{ contrat: 'CTR-TEST', fichier: 'fichier-b' }])
  })

  it('un fichier disparu du contrat reste proposé par sa clé ; revenir au contrat entier retire le fichier', async () => {
    const onChange = setup([{ contrat: 'CTR-TEST', fichier: 'fichier-z' }])
    const file = await screen.findByLabelText('Fichier du contrat CTR-TEST')
    expect(file).toHaveValue('fichier-z')
    await userEvent.selectOptions(file, '')
    expect(onChange).toHaveBeenCalledWith([{ contrat: 'CTR-TEST' }])
  })

  it('en lecture, le flux affiche le nom du fichier cité', async () => {
    setup([{ contrat: 'CTR-TEST', fichier: 'fichier-b' }], ['contrats:read'], false)
    expect(await screen.findByText('· FICHIER_B')).toBeInTheDocument()
    expect(screen.queryByLabelText('Fichier du contrat CTR-TEST')).not.toBeInTheDocument()
  })
})
