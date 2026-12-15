import { act, renderHook, waitFor } from '@testing-library/react'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import type { ReactNode } from 'react'
import { MemoryRouter, useLocation } from 'react-router-dom'
import { afterEach, describe, expect, it, vi } from 'vitest'
import { findTerms } from './glossaryMatch'
import { useGlossaryHighlight } from './useGlossary'

// Ce que le composant de lecture reçoit pour repérer les termes (ticket 39a9960d) : le
// glossaire de la branche, seulement en lecture et avec le droit de lire les définitions.

vi.mock('../workspace', () => ({ useWorkspace: () => ({ spaceId: 's1', branchId: 'b1' }) }))

const LIST = '/api/spaces/s1/branches/b1/definitions'
const ACTIF = {
  key: 'client-actif',
  term: 'Client actif',
  synonyms: ['client en activité'],
  domain: 'ventes',
  domain_slug: 'ventes',
  domain_label: 'Ventes',
  owner: '',
  excerpt: 'Un client qui a commandé dans l’année.',
  path: 'definitions/client-actif.yaml',
  problems: [],
  state: null,
}

function setup(capabilities: string[], definitions: unknown[] = [ACTIF]) {
  const calls: string[] = []
  vi.stubGlobal(
    'fetch',
    vi.fn((path: string) => {
      calls.push(path)
      const body =
        path === '/api/session'
          ? { authenticated: true, capabilities }
          : path.startsWith(LIST)
            ? { definitions, problems: [], domains: [], total: definitions.length }
            : {}
      return Promise.resolve(new Response(JSON.stringify(body), { status: 200, headers: { 'Content-Type': 'application/json' } }))
    }),
  )
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  const location = { current: '' }
  function Where() {
    location.current = useLocation().pathname
    return null
  }
  const wrapper = ({ children }: { children: ReactNode }) => (
    <QueryClientProvider client={client}>
      <MemoryRouter initialEntries={['/contrats/c1']}>
        <Where />
        {children}
      </MemoryRouter>
    </QueryClientProvider>
  )
  return { calls, location, wrapper }
}

/** Laisse les lectures en cours aboutir (la session, puis le reste). */
const settle = () => act(() => new Promise((resolve) => setTimeout(resolve, 20)))

afterEach(() => {
  vi.unstubAllGlobals()
})

describe('Glossaire du composant de lecture (ticket 39a9960d)', () => {
  it('en lecture, avec le droit : le glossaire, l’infobulle, le nom accessible et la fiche', async () => {
    const { location, wrapper } = setup(['definitions:read'])
    const { result } = renderHook(() => useGlossaryHighlight(true), { wrapper })
    await waitFor(() => expect(result.current).not.toBeNull())
    const highlight = result.current!
    const [match] = findTerms('Un client en activité.', highlight.glossary)
    expect(match.entry.key).toBe('client-actif')
    expect(highlight.href('client-actif')).toBe('/definitions/client-actif')
    expect(highlight.tip(match.entry)).toBe('Client actif : Un client qui a commandé dans l’année.')
    expect(highlight.label('client en activité', match.entry)).toBe(
      'client en activité — définition : Client actif : Un client qui a commandé dans l’année.',
    )
    act(() => highlight.open('client-actif'))
    expect(location.current).toBe('/definitions/client-actif')
  })

  it('les pluriels calculés reçus avec la liste sont surlignés (ticket 071aa423)', async () => {
    const { wrapper } = setup(['definitions:read'], [{ ...ACTIF, plurals: ['Clients actifs', 'clients en activité'] }])
    const { result } = renderHook(() => useGlossaryHighlight(true), { wrapper })
    await waitFor(() => expect(result.current).not.toBeNull())
    const matches = findTerms('Nos clients actifs.', result.current!.glossary)
    expect(matches.map((m) => [m.from, m.to, m.entry.key])).toEqual([[4, 18, 'client-actif']])
  })

  it('sans le droit de lire les définitions : rien, et le glossaire n’est pas lu', async () => {
    const { calls, wrapper } = setup(['contracts:read'])
    const { result } = renderHook(() => useGlossaryHighlight(true), { wrapper })
    await waitFor(() => expect(calls).toContain('/api/session'))
    await settle()
    expect(result.current).toBeNull()
    expect(calls.some((path) => path.startsWith(LIST))).toBe(false)
  })

  it('en édition : rien, et le glossaire n’est pas lu ; glossaire vide : rien', async () => {
    const editing = setup(['definitions:read'])
    const { result } = renderHook(() => useGlossaryHighlight(false), { wrapper: editing.wrapper })
    await waitFor(() => expect(editing.calls).toContain('/api/session'))
    await settle()
    expect(result.current).toBeNull()
    expect(editing.calls.some((path) => path.startsWith(LIST))).toBe(false)

    const empty = setup(['definitions:read'], [])
    const reading = renderHook(() => useGlossaryHighlight(true), { wrapper: empty.wrapper })
    await waitFor(() => expect(empty.calls.some((path) => path.startsWith(LIST))).toBe(true))
    await settle()
    expect(reading.result.current).toBeNull()
  })
})
