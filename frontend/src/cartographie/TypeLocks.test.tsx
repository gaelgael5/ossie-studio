import { render, screen, waitFor } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { afterEach, describe, expect, it, vi } from 'vitest'
import '../i18n'
import { TypeLocks } from './TypeLocks'

// Verrous du type (ticket 77515264).

function setup(readOnly = false) {
  const puts: unknown[] = []
  vi.stubGlobal(
    'fetch',
    vi.fn((_path: string, init?: RequestInit) => {
      if (init?.method === 'PUT') puts.push(JSON.parse(String(init.body)))
      const body = { verrous: puts.at(-1) ?? {}, revision: 'draft:1' }
      return Promise.resolve({ ok: true, status: 200, text: () => Promise.resolve(JSON.stringify(body)) })
    }),
  )
  render(
    <QueryClientProvider client={new QueryClient()}>
      <TypeLocks spaceId="s1" branchId="b1" slug="application" saved={{ objets_importes: false, creation_bloquee: true }} readOnly={readOnly} />
    </QueryClientProvider>,
  )
  return puts
}

afterEach(() => vi.unstubAllGlobals())

describe('Verrous du type', () => {
  it('chaque case s’enregistre aussitôt, avec l’autre réglage gardé', async () => {
    const puts = setup()
    expect(screen.getByRole('checkbox', { name: 'Bloquer la création d’objets' })).toBeChecked()
    await userEvent.click(screen.getByRole('checkbox', { name: 'Verrouiller les objets importés' }))
    await waitFor(() => expect(puts).toEqual([{ objets_importes: true, creation_bloquee: true }]))
  })

  it('en lecture seule : l’état en texte, sans case', () => {
    setup(true)
    expect(screen.queryByRole('checkbox')).toBeNull()
    expect(screen.getByText('Bloquer la création d’objets : Oui')).toBeInTheDocument()
    expect(screen.getByText('Verrouiller les objets importés : Non')).toBeInTheDocument()
  })
})
