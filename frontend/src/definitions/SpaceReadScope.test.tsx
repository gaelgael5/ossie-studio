import { render, renderHook, screen, waitFor } from '@testing-library/react'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import type { ReactNode } from 'react'
import { MemoryRouter } from 'react-router-dom'
import { afterEach, describe, expect, it, vi } from 'vitest'
import { useOwnedContracts } from '../cartographie/ObjectContracts'
import { ObjectDefinitionsSection } from './DefinitionObjects'
import { useGlossaryHighlight } from './useGlossary'

// Les sections de lecture suivent les droits de l'ESPACE de la page, pas l'union de tous
// les espaces (feature 75fbbd0d). Une personne qui lit les contrats et les définitions sur
// l'espace « a » seulement ne doit, dans « b », ni voir la section ni la demander (403).

vi.mock('../workspace', () => ({ useWorkspace: () => ({ spaceId: 'b', branchId: 'b1' }) }))

const SESSION = { authenticated: true, capabilities: [], space_capabilities: ['contrats:read', 'definitions:read'] }
const ME: Record<string, string[]> = {
  a: ['contrats:read', 'definitions:read'],
  b: ['referentiels:read'],
}

function stub() {
  const calls: string[] = []
  vi.stubGlobal(
    'fetch',
    vi.fn((path: string) => {
      calls.push(path)
      const me = /^\/api\/spaces\/([^/]+)\/me$/.exec(path)
      const body =
        path === '/api/session'
          ? SESSION
          : me
            ? { capabilities: ME[me[1]] ?? [] }
            : path.includes('/contrats/proprietaire')
              ? { contracts: [{ key: 'c1', name: 'Commandes', format: 'openapi', domain_label: 'Ventes' }] }
              : {
                  definitions: [{ key: 'lecteur', term: 'Lecteur', synonyms: [], plurals: [], culture_names: [], excerpt: 'Qui emprunte.' }],
                  problems: [],
                  domains: [],
                  total: 1,
                }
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

const dataCalls = (calls: string[]) => calls.filter((c) => c.includes('/definitions') || c.includes('/contrats'))
const settle = () => new Promise((resolve) => setTimeout(resolve, 60))

afterEach(() => vi.unstubAllGlobals())

describe('Sections de lecture : droits de l’espace courant', () => {
  it('définitions d’un objet : absentes dans b, sans appel ; présentes dans a', async () => {
    const calls = stub()
    const inB = render(<ObjectDefinitionsSection spaceId="b" branchId="b1" objectRef="livre/L1" />, { wrapper })
    await waitFor(() => expect(calls).toContain('/api/spaces/b/me'))
    await settle()
    expect(screen.queryByRole('region', { name: 'Définitions' })).not.toBeInTheDocument()
    expect(dataCalls(calls)).toEqual([])
    inB.unmount()

    render(<ObjectDefinitionsSection spaceId="a" branchId="b1" objectRef="livre/L1" />, { wrapper })
    expect(await screen.findByRole('region', { name: 'Définitions' })).toBeInTheDocument()
  })

  it('contrats d’un objet : aucun appel dans b, la liste dans a', async () => {
    const calls = stub()
    const inB = renderHook(() => useOwnedContracts('b', 'b1', 'livre/L1'), { wrapper })
    await waitFor(() => expect(calls).toContain('/api/spaces/b/me'))
    await settle()
    expect(inB.result.current).toEqual([])
    expect(dataCalls(calls)).toEqual([])
    inB.unmount()

    const inA = renderHook(() => useOwnedContracts('a', 'b1', 'livre/L1'), { wrapper })
    await waitFor(() => expect(inA.result.current).toHaveLength(1))
  })

  it('glossaire : rien dans b (espace du contexte), sans appel aux définitions', async () => {
    const calls = stub()
    const { result } = renderHook(() => useGlossaryHighlight(true), { wrapper })
    await waitFor(() => expect(calls).toContain('/api/spaces/b/me'))
    await settle()
    expect(result.current).toBeNull()
    expect(dataCalls(calls)).toEqual([])
  })
})
