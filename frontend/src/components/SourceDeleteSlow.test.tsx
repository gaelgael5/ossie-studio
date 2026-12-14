import { render, screen, waitFor } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { MemoryRouter } from 'react-router-dom'
import { afterEach, describe, expect, it, vi } from 'vitest'
import { SourceDeleteDialog } from './SourceDeleteDialog'

// Ticket 00e3c301 : la suppression d'une grosse source dépassait le délai du proxy ;
// l'écran affichait « Une erreur est survenue (unknown) » alors qu'elle aboutissait.

const BASE = '/api/spaces/s1/branches/b1/sources/shopbackend'
const IMPACTS = { assets: [], contracts: [], datasets: [] }

type Answer = 'html504' | 'network' | 'notFound'

function setup(answer: Answer) {
  vi.stubGlobal(
    'fetch',
    vi.fn((path: string, init?: RequestInit) => {
      if (init?.method === 'DELETE') {
        if (answer === 'network') return Promise.reject(new TypeError('Failed to fetch'))
        if (answer === 'html504') {
          return Promise.resolve({
            ok: false,
            status: 504,
            text: () => Promise.resolve('<html><head><title>504 Gateway Time-out</title></head></html>'),
          })
        }
        return Promise.resolve({
          ok: false,
          status: 404,
          text: () => Promise.resolve(JSON.stringify({ error: 'source_not_found', error_args: { slug: 'shopbackend' } })),
        })
      }
      const body = path === `${BASE}/impacts` ? IMPACTS : {}
      return Promise.resolve({ ok: true, status: 200, text: () => Promise.resolve(JSON.stringify(body)) })
    }),
  )
  const onRefresh = vi.fn()
  const onDeleted = vi.fn()
  render(
    <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
      <MemoryRouter>
        <SourceDeleteDialog
          spaceId="s1"
          branchId="b1"
          slug="shopbackend"
          label="ShopBackend"
          onClose={vi.fn()}
          onDeleted={onDeleted}
          onRefresh={onRefresh}
        />
      </MemoryRouter>
    </QueryClientProvider>,
  )
  return { onRefresh, onDeleted }
}

afterEach(() => vi.unstubAllGlobals())

async function remove() {
  await userEvent.setup().click(await screen.findByRole('button', { name: 'Supprimer la source' }))
}

describe('Supprimer une source : réponse illisible ou absente (ticket 00e3c301)', () => {
  it('page HTML 504 du proxy : l’opération a pu aboutir, la liste est relue', async () => {
    const { onRefresh, onDeleted } = setup('html504')
    await remove()
    expect(await screen.findByText(/statut 504.*L’opération a pu aboutir/)).toBeInTheDocument()
    expect(screen.queryByText(/unknown/)).not.toBeInTheDocument()
    await waitFor(() => expect(onRefresh).toHaveBeenCalled())
    expect(onDeleted).not.toHaveBeenCalled()
  })

  it('coupure réseau : même message, liste relue', async () => {
    const { onRefresh } = setup('network')
    await remove()
    expect(await screen.findByText(/n’a pas pu être joint.*L’opération a pu aboutir/)).toBeInTheDocument()
    await waitFor(() => expect(onRefresh).toHaveBeenCalled())
  })

  it('source déjà supprimée (second essai) : « introuvable », liste relue', async () => {
    const { onRefresh } = setup('notFound')
    await remove()
    await waitFor(() => expect(onRefresh).toHaveBeenCalled())
    expect(screen.queryByText(/unknown/)).not.toBeInTheDocument()
  })
})
