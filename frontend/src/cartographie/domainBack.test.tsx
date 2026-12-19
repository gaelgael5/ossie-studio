import { renderHook, waitFor } from '@testing-library/react'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import type { ReactNode } from 'react'
import { afterEach, describe, expect, it, vi } from 'vitest'
import { useDomainBackPath } from './PlaceInDomain'

// Le retour d'une page vers son onglet mène au domaine où l'élément est rangé (Gael,
// 18/12/2026 : le retour d'un modèle, puis d'une séquence, menait à la racine). Une boutique.

function wrapper({ children }: { children: ReactNode }) {
  return <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>{children}</QueryClientProvider>
}

/** `body` : la liste de l'onglet ; `domains` : les domaines de l'espace. */
function stub(body: unknown, domains: unknown[] = [{ slug: 'ventes', label: 'Ventes' }]) {
  vi.stubGlobal(
    'fetch',
    vi.fn((url: string) => {
      const answer = url.endsWith('/cartographie/domaines') ? { domains, problems: [] } : body
      return Promise.resolve({ ok: true, status: 200, text: () => Promise.resolve(JSON.stringify(answer)) })
    }),
  )
}

afterEach(() => vi.unstubAllGlobals())

describe('retour vers le domaine', () => {
  it('une séquence rangée dans un domaine : le retour ouvre ce domaine', async () => {
    stub({ sequences: [{ key: 'SEQ-PAIEMENT', domain: 'ventes' }, { key: 'SEQ-RETOUR', domain: null }] })
    const ranged = renderHook(() => useDomainBackPath('s1', 'b1', { type: 'sequence', id: 'SEQ-PAIEMENT' }, '/cartographie/sequences'), { wrapper })
    await waitFor(() => expect(ranged.result.current).toBe('/cartographie/sequences?domaine=ventes'))
  })

  it('hors domaine : « Sans domaine », où l’élément se trouve (Gael, 19/12/2026)', async () => {
    stub({ sequences: [{ key: 'SEQ-RETOUR', domain: null }] })
    const loose = renderHook(() => useDomainBackPath('s1', 'b1', { type: 'sequence', id: 'SEQ-RETOUR' }, '/cartographie/sequences'), { wrapper })
    // Tant que rien n'est lu : la racine.
    expect(loose.result.current).toBe('/cartographie/sequences')
    await waitFor(() => expect(loose.result.current).toBe('/cartographie/sequences?domaine=-'))
  })

  it('un espace sans aucun domaine : la racine de l’onglet', async () => {
    stub({ models: [{ slug: 'vue-ventes', domain: null }] }, [])
    const root = renderHook(() => useDomainBackPath('s1', 'b1', { type: 'carto_modele', id: 'vue-ventes' }, '/cartographie/modeles'), { wrapper })
    expect(root.result.current).toBe('/cartographie/modeles')
    await waitFor(() => expect(vi.mocked(fetch)).toHaveBeenCalledTimes(2))
    expect(root.result.current).toBe('/cartographie/modeles')
  })
})
