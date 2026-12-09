import { act, render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { MemoryRouter } from 'react-router-dom'
import { describe, expect, it } from 'vitest'
import '../i18n'
import { DetailDocumentsSection } from './DetailDocumentsSection'
import type { DetailDocument, DetailKind } from './DetailDocumentsSection'

// Ticket 8e1892c7 : la liste des documents de détail était mise en cache sans l'espace ni
// la branche ; changer de branche sur la fiche (simple changement d'état, sans remontage)
// laissait « Rattacher un existant… » et les noms sur les documents de l'ancienne branche.

const doc = (key: string, name: string): DetailDocument => ({ key, name, detail_of: null })
const LISTS: Record<string, DetailDocument[]> = {
  's1/b1': [doc('SEQ-A', 'Ancienne branche'), doc('SEQ-X', 'X branche 1')],
  's1/b2': [doc('SEQ-B', 'Nouvelle branche'), doc('SEQ-X', 'X branche 2')],
  's2/b9': [doc('SEQ-Z', 'Autre espace')],
}

/** La sorte « séquence » telle que la construit la fiche, pour un espace et une branche. */
function kindFor(spaceId: string, branchId: string, reads: string[]): DetailKind {
  return {
    title: 'Détail séquence',
    none: 'Aucune séquence',
    queryKey: 'carto-sequences',
    scope: [spaceId, branchId],
    list: () => {
      reads.push(`${spaceId}/${branchId}`)
      return Promise.resolve(LISTS[`${spaceId}/${branchId}`] ?? [])
    },
    attach: () => Promise.resolve(),
    pathOf: (key) => `/cartographie/sequences/${key}`,
    invalidated: [],
    renderNew: () => null,
  }
}

function mount(client: QueryClient, kind: DetailKind) {
  return (
    <QueryClientProvider client={client}>
      <MemoryRouter>
        <DetailDocumentsSection kind={kind} objectRef="interaction/INT-A" attached={['SEQ-X']} readOnly={false} />
      </MemoryRouter>
    </QueryClientProvider>
  )
}

const options = () =>
  within(screen.getByRole('combobox', { name: 'Document à rattacher' }))
    .getAllByRole('option')
    .map((o) => (o as HTMLOptionElement).value)
    .filter(Boolean)

describe('section de détail de la fiche : la liste suit l’espace et la branche (ticket 8e1892c7)', () => {
  it('changer de branche : « Rattacher un existant… » et les noms relisent la nouvelle branche (critère 1)', async () => {
    const client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
    const reads: string[] = []
    const view = render(mount(client, kindFor('s1', 'b1', reads)))
    expect(await screen.findByRole('link', { name: 'X branche 1' })).toBeInTheDocument()
    await userEvent.setup().click(screen.getByRole('button', { name: 'Rattacher un existant…' }))
    expect(options()).toEqual(['SEQ-A'])
    view.rerender(mount(client, kindFor('s1', 'b2', reads)))
    await waitFor(() => expect(options()).toEqual(['SEQ-B']))
    expect(screen.getByRole('link', { name: 'X branche 2' })).toBeInTheDocument()
    expect(reads).toEqual(['s1/b1', 's1/b2'])
  })

  it('autre espace : rien de l’ancien espace n’est montré (critère 2)', async () => {
    const client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
    const reads: string[] = []
    const view = render(mount(client, kindFor('s1', 'b1', reads)))
    expect(await screen.findByRole('link', { name: 'X branche 1' })).toBeInTheDocument()
    view.rerender(mount(client, kindFor('s2', 'b9', reads)))
    expect(screen.queryByRole('link', { name: 'X branche 1' })).not.toBeInTheDocument()
    await waitFor(() => expect(reads).toEqual(['s1/b1', 's2/b9']))
  })

  it('une invalidation par préfixe (après un rattachement) atteint la liste de la section (critère 3)', async () => {
    const client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
    const reads: string[] = []
    render(mount(client, kindFor('s1', 'b1', reads)))
    expect(await screen.findByRole('link', { name: 'X branche 1' })).toBeInTheDocument()
    await act(async () => {
      await client.invalidateQueries({ queryKey: ['carto-sequences'] })
    })
    expect(reads).toEqual(['s1/b1', 's1/b1'])
  })
})
