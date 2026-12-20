import { cleanup, render, screen, waitFor } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { afterEach, describe, expect, it, vi } from 'vitest'
import '../i18n'
import { DiagramTagsSection } from './DiagramTagsSection'
import type { TaggedDiagram } from './DiagramTagsSection'

// Section « Tags » d'un modèle ArchiMate et d'une séquence (ticket ee5256c9), d'un processus et
// d'une décision (ticket 7658c23f) : le composant de
// la fiche d'un objet, sur la route du diagramme ; refus nommé montré ; lecture seule.

const BASE = '/api/spaces/s1/branches/b1/cartographie'

function setup(diagram: TaggedDiagram, url: string, readOnly = false, refuse = false) {
  const sent: string[][] = []
  let current = { tags: [] as { tag: string; known: boolean }[], vocabulary: ['catalogue', 'finance'] }
  vi.stubGlobal(
    'fetch',
    vi.fn((path: string, init?: RequestInit) => {
      expect(path).toBe(url)
      if (init?.method === 'PUT') {
        const body = JSON.parse(String(init.body)) as { tags: string[] }
        sent.push(body.tags)
        if (refuse) {
          const error = { error: 'carto_diagram_tag_unknown', error_args: { tag: 'finance' } }
          return Promise.resolve({ ok: false, status: 400, text: () => Promise.resolve(JSON.stringify(error)) })
        }
        current = { ...current, tags: body.tags.map((tag) => ({ tag, known: true })) }
      }
      return Promise.resolve({ ok: true, status: 200, text: () => Promise.resolve(JSON.stringify(current)) })
    }),
  )
  render(
    <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
      <DiagramTagsSection spaceId="s1" branchId="b1" diagram={diagram} readOnly={readOnly} />
    </QueryClientProvider>,
  )
  return sent
}

afterEach(() => {
  cleanup()
  vi.unstubAllGlobals()
})

describe('DiagramTagsSection', () => {
  it('pose un tag sur un modèle, tout de suite, par la route du modèle', async () => {
    const sent = setup({ kind: 'modeles', slug: 'vue-ensemble' }, `${BASE}/modeles/vue-ensemble/tags`)
    const user = userEvent.setup()
    await screen.findByText('Aucun tag posé sur ce diagramme.')
    expect(screen.getByText(/enregistrés tout de suite/)).toBeInTheDocument()
    await user.selectOptions(screen.getByLabelText('Tag à ajouter'), 'finance')
    await user.click(screen.getByRole('button', { name: 'Ajouter le tag' }))
    await screen.findByRole('button', { name: 'Retirer le tag finance' })
    expect(sent).toEqual([['finance']])
  })

  it('une séquence passe par sa route ; un refus nommé est montré', async () => {
    const sent = setup({ kind: 'sequences', key: 'SEQ-CAISSE' }, `${BASE}/sequences/SEQ-CAISSE/tags`, false, true)
    const user = userEvent.setup()
    await screen.findByText('Aucun tag posé sur ce diagramme.')
    await user.selectOptions(screen.getByLabelText('Tag à ajouter'), 'finance')
    await user.click(screen.getByRole('button', { name: 'Ajouter le tag' }))
    await screen.findByText(/Le tag « finance » n’est pas dans le vocabulaire de la Gouvernance/)
    await waitFor(() => expect(sent).toEqual([['finance']]))
  })

  it.each([
    ['processus', 'PRC-PANIER'],
    ['decisions', 'DMN-LIVRAISON'],
] as const)('un diagramme %s passe par sa route (ticket 7658c23f)', async (kind, key) => {
    const sent = setup({ kind, key }, `${BASE}/${kind}/${key}/tags`)
    const user = userEvent.setup()
    await screen.findByText('Aucun tag posé sur ce diagramme.')
    await user.selectOptions(screen.getByLabelText('Tag à ajouter'), 'catalogue')
    await user.click(screen.getByRole('button', { name: 'Ajouter le tag' }))
    await screen.findByRole('button', { name: 'Retirer le tag catalogue' })
    expect(sent).toEqual([['catalogue']])
  })

  it('lecture seule : ni ajout ni précision', async () => {
    setup({ kind: 'modeles', slug: 'vue-ensemble' }, `${BASE}/modeles/vue-ensemble/tags`, true)
    await screen.findByText('Aucun tag posé sur ce diagramme.')
    expect(screen.queryByLabelText('Tag à ajouter')).toBeNull()
    expect(screen.queryByText(/enregistrés tout de suite/)).toBeNull()
  })
})
