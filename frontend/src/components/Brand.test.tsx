import { cleanup, render, screen, waitFor } from '@testing-library/react'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { afterEach, describe, expect, it, vi } from 'vitest'
import '../i18n'
import { Brand } from './Brand'

// Nom de l'application réglable (Gael, 10/12/2026) : la marque et l'onglet du navigateur.

function setup(title: string) {
  vi.stubGlobal(
    'fetch',
    vi.fn((path: string) => {
      const body = path === '/api/app-title' ? { title } : {}
      return Promise.resolve({ ok: true, status: 200, text: () => Promise.resolve(JSON.stringify(body)) })
    }),
  )
  render(
    <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
      <Brand />
    </QueryClientProvider>,
  )
}

afterEach(() => {
  cleanup()
  vi.unstubAllGlobals()
  document.title = ''
})

describe('Marque de l’application', () => {
  it('nom réglé : il remplace « Ossie Studio » dans la marque et l’onglet', async () => {
    setup('Carto Acme')
    expect(await screen.findByText('Carto Acme')).toBeInTheDocument()
    expect(screen.queryByText('Ossie Studio')).toBeNull()
    await waitFor(() => expect(document.title).toBe('Carto Acme'))
  })

  it('aucun nom réglé : le nom par défaut', async () => {
    setup('')
    expect(await screen.findByText('Ossie Studio')).toBeInTheDocument()
    await waitFor(() => expect(document.title).toBe('Ossie Studio'))
  })
})
