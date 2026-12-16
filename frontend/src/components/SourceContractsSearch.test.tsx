import { render, screen } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { afterEach, describe, expect, it, vi } from 'vitest'
import type { SourceItem } from '../apiClient'
import { SourceContractsSearch, anyContractParserChosen, contractParserChosen } from './SourceContractsSearch'

function source(parsers?: string[]): SourceItem {
  return {
    slug: 'shop-backend',
    ok: true,
    label: 'shop backend',
    type: 'git',
    connection: { slug: 'forge', label: 'Forge' },
    parameters: { repository: 'o/shopbackend', branch: 'main', ...(parsers ? { parsers } : {}) },
  } as unknown as SourceItem
}

const FOUND = {
  contracts: [
    {
      path: 'old/swagger.yaml',
      status: 'unsupported',
      title: 'Vieille',
      version: '0.9',
      openapi: '2.0',
      error: '',
      format: 'openapi',
    },
    {
      path: 'services/commandes/openapi.yaml',
      status: 'supported',
      title: 'API Commandes',
      version: '1.2.0',
      openapi: '3.0.3',
      error: '',
      format: 'openapi',
    },
    {
      path: 'broken/openapi.yaml',
      status: 'invalid',
      title: '',
      version: '',
      openapi: '',
      error: 'ref_missing',
      format: 'openapi',
    },
    {
      path: 'api/schema.graphql',
      status: 'supported',
      title: '',
      version: '',
      openapi: '',
      error: '',
      format: 'graphql',
    },
    {
      // Un WSDL 2.0 se lit comme un WSDL 1.1 (ticket 9ea15661).
      path: 'soap/v2.wsdl',
      status: 'supported',
      title: 'ServiceElements',
      version: '',
      openapi: '',
      error: '',
      format: 'wsdl',
    },
  ],
}

// La recherche demande `sources:collect` dans l'espace regardé (ticket 86c29891) : la session
// et `/api/spaces/s1/me` répondent à part, hors des appels relevés.
function setup(src: SourceItem, payload: unknown = FOUND, spaceCaps: string[] = ['sources:collect']) {
  const calls: { method: string; url: string }[] = []
  const answer = (body: unknown) =>
    Promise.resolve({ ok: true, status: 200, text: () => Promise.resolve(JSON.stringify(body)) })
  vi.stubGlobal(
    'fetch',
    vi.fn((url: string, init?: RequestInit) => {
      if (url === '/api/session') return answer({ authenticated: true, capabilities: [], space_capabilities: ['sources:collect'] })
      if (url === '/api/spaces/s1/me') return answer({ capabilities: spaceCaps })
      calls.push({ method: init?.method ?? 'GET', url })
      return answer(payload)
    }),
  )
  render(
    <QueryClientProvider client={new QueryClient()}>
      <SourceContractsSearch spaceId="s1" branchId="b1" source={src} />
    </QueryClientProvider>,
  )
  return calls
}

afterEach(() => vi.unstubAllGlobals())

describe('SourceContractsSearch', () => {
  it('liste les contrats trouvés avec leur format et leur état, sans rien chercher avant le clic', async () => {
    const calls = setup(source(['csharp', 'openapi', 'graphql', 'wsdl']))
    expect(calls).toHaveLength(0)
    expect(screen.queryByText(/n’est choisi sur cette source/)).not.toBeInTheDocument()
    await userEvent.setup().click(await screen.findByRole('button', { name: 'Rechercher les contrats' }))
    expect(await screen.findByText('services/commandes/openapi.yaml')).toBeInTheDocument()
    expect(calls[0]).toEqual({ method: 'POST', url: '/api/spaces/s1/branches/b1/sources/shop-backend/openapi-search' })
    expect(screen.getByText('API Commandes')).toBeInTheDocument()
    expect(screen.getByText('OpenAPI 3.0.3')).toBeInTheDocument()
    expect(screen.getByText('GraphQL')).toBeInTheDocument()
    expect(screen.getByText('WSDL')).toBeInTheDocument()
    expect(screen.getAllByText('Pris en charge')).toHaveLength(3)
    expect(screen.getByText('Non pris en charge (Swagger 2.0)')).toBeInTheDocument()
    expect(screen.queryByText(/WSDL 2.0/)).not.toBeInTheDocument()
    expect(screen.getByText('ref_missing')).toBeInTheDocument()
    expect(screen.queryByText(/non collecté/)).not.toBeInTheDocument()
  })

  it('signale un contrat dont le parseur n’est pas choisi', async () => {
    setup(source(['openapi']))
    await userEvent.setup().click(await screen.findByRole('button', { name: 'Rechercher les contrats' }))
    const row = (await screen.findByText('api/schema.graphql')).closest('tr') as HTMLElement
    expect(row).toHaveTextContent('non collecté')
  })

  it('dit quand aucun contrat n’est trouvé', async () => {
    setup(source(), { contracts: [] })
    await userEvent.setup().click(await screen.findByRole('button', { name: 'Rechercher les contrats' }))
    expect(await screen.findByText('Aucun contrat trouvé dans le dépôt.')).toBeInTheDocument()
  })

  it('liste les contrats Avro trouvés (ticket a4aa2865)', async () => {
    const avro = (path: string, title: string) => ({
      path,
      status: 'supported',
      title,
      version: '',
      openapi: '',
      error: '',
      format: 'avro',
    })
    setup(source(['avro']), {
      contracts: [avro('protocole/commandes.avpr', 'Commandes'), avro('schemas/commande.avsc', 'com.acme.Commande')],
    })
    expect(screen.queryByText(/n’est choisi sur cette source/)).not.toBeInTheDocument()
    await userEvent.setup().click(await screen.findByRole('button', { name: 'Rechercher les contrats' }))
    const row = (await screen.findByText('protocole/commandes.avpr')).closest('tr') as HTMLElement
    expect(row).toHaveTextContent('Avro')
    expect(row).toHaveTextContent('Commandes')
    expect(screen.getAllByText('Avro')).toHaveLength(2)
    expect(screen.queryByText(/non collecté/)).not.toBeInTheDocument()
  })

  it('prévient quand aucun parseur de contrats n’est choisi sur la source', () => {
    setup(source(['csharp']))
    expect(screen.getByText(/n’est choisi sur cette source/)).toBeInTheDocument()
  })
})

describe('contractParserChosen', () => {
  it('vrai sans liste (tous les parseurs) ou si le parseur du format y figure', () => {
    expect(contractParserChosen(source(), 'graphql')).toBe(true)
    expect(contractParserChosen(source(['openapi']), 'openapi')).toBe(true)
    expect(contractParserChosen(source(['openapi']), 'wsdl')).toBe(false)
    expect(anyContractParserChosen(source(['wsdl']))).toBe(true)
    expect(anyContractParserChosen(source(['csharp']))).toBe(false)
    expect(contractParserChosen(source(['avro']), 'avro')).toBe(true)
    expect(anyContractParserChosen(source(['avro']))).toBe(true)
  })

  it('sans `sources:collect` dans cet espace, pas de bouton de recherche (ticket 86c29891)', async () => {
    // La session l'accorde sur un autre espace (union) : cela ne suffit pas ici.
    setup(source(['openapi']), FOUND, ['sources:read'])
    await new Promise((resolve) => setTimeout(resolve, 30))
    expect(screen.queryByRole('button', { name: 'Rechercher les contrats' })).not.toBeInTheDocument()
  })
})
