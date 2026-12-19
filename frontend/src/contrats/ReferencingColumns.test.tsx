import type { ReactNode } from 'react'
import { render, screen, within } from '@testing-library/react'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { MemoryRouter } from 'react-router-dom'
import { afterEach, describe, expect, it, vi } from 'vitest'
import type { ContratReferencingColumn } from '../apiClient'
import { DefinitionUsagesSection } from '../definitions/DefinitionUsages'
import { ReferencingColumnsInline, ReferencingColumnsSection } from './ReferencingColumns'

// « Colonnes de contrats » sur la page d'une cible (ticket 682eb892). L'exemple est inventé :
// deux contrats d'une librairie dont une colonne vise le même auteur de la cartographie.

vi.mock('../workspace', () => ({ useWorkspace: () => ({ spaceId: 's1', branchId: 'b1' }) }))

const COLUMNS: ContratReferencingColumn[] = [
  {
    contract: 'CTR-COMMANDES',
    contract_name: 'Commandes clients',
    version: 'v1',
    file: 'lignes',
    column: 'Auteur demandé',
    target: 'auteur/AUT-01',
  },
  { contract: 'CTR-LIVRES', contract_name: 'Échanges livres', version: 'v2', file: 'livres', column: 'Auteur', target: 'auteur/AUT-01' },
]

function stub(capabilities: string[], columns: ContratReferencingColumn[] = COLUMNS) {
  const calls: string[] = []
  vi.stubGlobal(
    'fetch',
    vi.fn((path: string) => {
      calls.push(path)
      const body =
        path === '/api/session'
          ? { authenticated: true, capabilities: [], space_capabilities: capabilities }
          : path === '/api/spaces/s1/me'
            ? { capabilities }
            : path.includes('/colonnes-referencantes')
              ? { columns }
              : path.endsWith('/emplois')
                ? { documents: null, objects: null }
                : {}
      return Promise.resolve({ ok: true, status: 200, text: () => Promise.resolve(JSON.stringify(body)) })
    }),
  )
  return calls
}

function wrapper({ children }: { children: ReactNode }) {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  return (
    <QueryClientProvider client={client}>
      <MemoryRouter>{children}</MemoryRouter>
    </QueryClientProvider>
  )
}

const settle = () => new Promise((resolve) => setTimeout(resolve, 60))

afterEach(() => vi.unstubAllGlobals())

describe('Colonnes de contrats qui référencent une cible (ticket 682eb892)', () => {
  it('deux colonnes de deux contrats : deux lignes, chacune ouvre son contrat sur sa version', async () => {
    const calls = stub(['contrats:read', 'cartographie:read'])
    render(<ReferencingColumnsSection spaceId="s1" branchId="b1" kind="objet" targetRef="auteur/AUT-01" />, { wrapper })
    const section = await screen.findByRole('region', { name: 'Colonnes de contrats' })
    const rows = within(section).getAllByRole('listitem')
    expect(rows).toHaveLength(2)
    expect(within(rows[0]).getByRole('link', { name: 'Commandes clients' })).toHaveAttribute('href', '/contrats/CTR-COMMANDES?version=v1')
    expect(rows[0]).toHaveTextContent('version v1 · fichier lignes · colonne Auteur demandé')
    expect(within(rows[1]).getByRole('link', { name: 'Échanges livres' })).toHaveAttribute('href', '/contrats/CTR-LIVRES?version=v2')
    expect(calls).toContain('/api/spaces/s1/branches/b1/contrats/-/colonnes-referencantes?cible=objet&ref=auteur%2FAUT-01')
  })

  it('sans colonne, la section n’est pas montrée', async () => {
    stub(['contrats:read'], [])
    const { container } = render(<ReferencingColumnsSection spaceId="s1" branchId="b1" kind="referentiel" targetRef="pays" />, { wrapper })
    await settle()
    expect(container).toBeEmptyDOMElement()
  })

  it('sans contrats:read, rien n’est demandé ni montré', async () => {
    const calls = stub(['cartographie:read'])
    const { container } = render(<ReferencingColumnsSection spaceId="s1" branchId="b1" kind="modele" targetRef="vue-generale" />, {
      wrapper,
    })
    await settle()
    expect(calls.some((c) => c.includes('/colonnes-referencantes'))).toBe(false)
    expect(container).toBeEmptyDOMElement()
  })

  it('une définition : les colonnes complètent « Employé dans », même sans repérage dans les textes', async () => {
    stub(['contrats:read', 'definitions:read'], [{ ...COLUMNS[1], column: 'Isbn', target: 'isbn' }])
    render(<DefinitionUsagesSection spaceId="s1" branchId="b1" definitionKey="isbn" />, { wrapper })
    const section = await screen.findByRole('region', { name: 'Employé dans' })
    expect(await within(section).findByRole('link', { name: 'Échanges livres' })).toHaveAttribute('href', '/contrats/CTR-LIVRES?version=v2')
    expect(within(section).getByRole('heading', { name: 'Colonnes de contrats' })).toBeInTheDocument()
  })

  it('sous un dataset : la liste en petit, absente sans colonne', () => {
    const { rerender, container } = render(<ReferencingColumnsInline columns={[COLUMNS[0]]} />, { wrapper })
    expect(screen.getByText('Colonne de contrat :')).toBeInTheDocument()
    expect(screen.getByRole('link', { name: 'Commandes clients' })).toBeInTheDocument()
    rerender(<ReferencingColumnsInline columns={[]} />)
    expect(container).toBeEmptyDOMElement()
  })
})
