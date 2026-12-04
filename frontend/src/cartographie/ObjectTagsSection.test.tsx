import { cleanup, render, screen, waitFor } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { afterEach, describe, expect, it, vi } from 'vitest'
import '../i18n'
import { ObjectTagsSection } from './ObjectTagsSection'

// Section « Tags » de la fiche d'un objet (ticket 77a27410) : poser depuis le vocabulaire,
// retirer, signaler un tag sorti du vocabulaire, lecture seule sans boutons.

const URL = '/api/spaces/s1/branches/b1/cartographie/objets/application/APP-CRM/tags'

function setup(tags: { tag: string; known: boolean }[], readOnly = false) {
  const sent: string[][] = []
  let current = { tags, vocabulary: ['donnees/personnelles', 'technique/api'] }
  vi.stubGlobal(
    'fetch',
    vi.fn((path: string, init?: RequestInit) => {
      expect(path).toBe(URL)
      if (init?.method === 'PUT') {
        const body = JSON.parse(String(init.body)) as { tags: string[] }
        sent.push(body.tags)
        current = { ...current, tags: body.tags.map((tag) => ({ tag, known: true })) }
      }
      return Promise.resolve({ ok: true, status: 200, text: () => Promise.resolve(JSON.stringify(current)) })
    }),
  )
  render(
    <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
      <ObjectTagsSection spaceId="s1" branchId="b1" objectRef="application/APP-CRM" readOnly={readOnly} />
    </QueryClientProvider>,
  )
  return sent
}

afterEach(() => {
  cleanup()
  vi.unstubAllGlobals()
})

describe('ObjectTagsSection', () => {
  it('pose un tag du vocabulaire puis le retire', async () => {
    const sent = setup([])
    const user = userEvent.setup()
    await screen.findByText('Aucun tag posé sur cet objet.')
    await user.selectOptions(screen.getByLabelText('Tag à ajouter'), 'donnees/personnelles')
    await user.click(screen.getByRole('button', { name: 'Ajouter le tag' }))
    await screen.findByRole('button', { name: 'Retirer le tag donnees/personnelles' })
    expect(sent).toEqual([['donnees/personnelles']])
    // Le tag posé n'est plus proposé.
    expect(screen.queryByRole('option', { name: 'donnees/personnelles' })).toBeNull()
    await user.click(screen.getByRole('button', { name: 'Retirer le tag donnees/personnelles' }))
    await waitFor(() => expect(sent).toEqual([['donnees/personnelles'], []]))
  })

  it('signale un tag sorti du vocabulaire sans le retirer', async () => {
    setup([{ tag: 'ancien/tag', known: false }])
    const tag = await screen.findByText(/ancien\/tag/)
    expect(tag).toHaveClass('raw-tag-unknown')
    expect(tag).toHaveAttribute('title', 'Ce tag n’est plus dans le vocabulaire de la Gouvernance : retirez-le ou recréez-le.')
  })

  it('lecture seule : ni ajout ni retrait', async () => {
    setup([{ tag: 'technique/api', known: true }], true)
    await screen.findByText('technique/api')
    expect(screen.queryByRole('button', { name: /Retirer le tag/ })).toBeNull()
    expect(screen.queryByLabelText('Tag à ajouter')).toBeNull()
  })
})
