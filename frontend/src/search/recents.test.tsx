import { act, render, waitFor } from '@testing-library/react'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { MemoryRouter } from 'react-router'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { readRecents, rememberOpened, rememberRecent, type RecentItem } from './globalSearch'
import { useOpenedDocument, type OpenedDocument } from './recents'

const LEA = 'lea@example.org'
const doc = (documentType: string, name: string, url: string): RecentItem => ({ kind: 'document', documentType, name, url })
const names = (space = 's1') => readRecents(LEA, space).map((r) => `${r.documentType}:${r.name}`)

beforeEach(() => window.localStorage.clear())
afterEach(() => vi.unstubAllGlobals())

describe('ouvrir une fiche la met en tête', () => {
  const VENTES = doc('domaine', 'Ventes', '/domaines/ventes')
  const CONTRAT = doc('contrat', 'Commandes', '/contrats/COMMANDES')
  const GUIDE = doc('contrat_document', 'Guide', '/contrats/COMMANDES?document=guide')

  it('une seule fois par adresse, sous son nom à jour', () => {
    rememberOpened(LEA, 's1', VENTES, '/domaines/ventes')
    rememberOpened(LEA, 's1', CONTRAT, '/contrats/COMMANDES')
    rememberOpened(LEA, 's1', { ...VENTES, name: 'Ventes en ligne' }, '/domaines/ventes')
    expect(names()).toEqual(['domaine:Ventes en ligne', 'contrat:Commandes'])
  })

  it('un élément plus précis choisi dans la recherche reste en tête de sa fiche', () => {
    rememberRecent(LEA, 's1', doc('dataset', 'Paniers', '/domaines/ventes'))
    rememberOpened(LEA, 's1', VENTES, '/domaines/ventes')
    expect(names()).toEqual(['dataset:Paniers'])
    rememberRecent(LEA, 's1', GUIDE)
    rememberOpened(LEA, 's1', CONTRAT, '/contrats/COMMANDES?document=guide')
    expect(names()).toEqual(['contrat_document:Guide', 'dataset:Paniers'])
  })

  it('le contrat ouvert ensuite pour lui-même passe devant son document', () => {
    rememberRecent(LEA, 's1', GUIDE)
    rememberOpened(LEA, 's1', CONTRAT, '/contrats/COMMANDES')
    expect(names()).toEqual(['contrat:Commandes', 'contrat_document:Guide'])
  })
})

describe('useOpenedDocument', () => {
  function Page({ space, opened }: { space: string; opened: OpenedDocument | null }) {
    useOpenedDocument(space, opened)
    return null
  }
  function tree(address: string, space: string, opened: OpenedDocument | null, client: QueryClient) {
    return (
      <QueryClientProvider client={client}>
        <MemoryRouter initialEntries={[address]} key={address}>
          <Page space={space} opened={opened} />
        </MemoryRouter>
      </QueryClientProvider>
    )
  }
  const session = (authenticated = true) => {
    const client = new QueryClient({ defaultOptions: { queries: { retry: false, staleTime: Infinity } } })
    client.setQueryData(['session'], { bootstrap_required: false, authenticated, user: authenticated ? { email: LEA, role: 'user' } : null })
    return client
  }
  const PANIER = { documentType: 'definition', name: 'Panier', url: '/definitions/panier' }

  it('rien tant que la fiche n’est pas lue, puis l’élément, dans son espace', async () => {
    const client = session()
    const view = render(tree('/definitions/panier', 's1', null, client))
    expect(names()).toEqual([])
    view.rerender(tree('/definitions/panier', 's1', PANIER, client))
    await waitFor(() => expect(names()).toEqual(['definition:Panier']))
    expect(names('s2')).toEqual([])
  })

  it('un lien qui porte son espace n’écrit rien dans l’espace quitté', () => {
    render(tree('/definitions/panier?espace=boutique', 's1', PANIER, session()))
    expect(names()).toEqual([])
  })

  it('un objet identique redessiné n’écrit pas de nouveau', () => {
    const client = session()
    const view = render(tree('/definitions/panier', 's1', PANIER, client))
    act(() => rememberRecent(LEA, 's1', doc('theme', 'Stock', '/themes/stock')))
    view.rerender(tree('/definitions/panier', 's1', { ...PANIER }, client))
    expect(names()).toEqual(['theme:Stock', 'definition:Panier'])
  })
})
