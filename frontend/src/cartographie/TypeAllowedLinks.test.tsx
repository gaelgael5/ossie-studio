import { render, screen, waitFor } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { afterEach, describe, expect, it, vi } from 'vitest'
import '../i18n'
import { NO_ALLOWED_LINKS, TypeAllowedLinks } from './TypeAllowedLinks'

// Liens vers les autres objets de l'application, cochés sur le type (ticket 0318d40d).

function setup(readOnly = false, saved = NO_ALLOWED_LINKS) {
  const puts: { url: string; body: unknown }[] = []
  vi.stubGlobal(
    'fetch',
    vi.fn((url: string, init?: RequestInit) => {
      if (init?.method === 'PUT') puts.push({ url, body: JSON.parse(String(init.body)) })
      const body = { liens_permis: puts.at(-1)?.body ?? {}, revision: 'draft:1' }
      return Promise.resolve({ ok: true, status: 200, text: () => Promise.resolve(JSON.stringify(body)) })
    }),
  )
  render(
    <QueryClientProvider client={new QueryClient()}>
      <TypeAllowedLinks spaceId="s1" branchId="b1" slug="flux" saved={saved} readOnly={readOnly} />
    </QueryClientProvider>,
  )
  return puts
}

afterEach(() => vi.unstubAllGlobals())

describe('Liens permis du type', () => {
  it('aucune case cochée par défaut ; chaque case s’enregistre aussitôt', async () => {
    const puts = setup()
    for (const name of ['Contrat', 'Dataset', 'Documentation']) {
      expect(screen.getByRole('checkbox', { name })).not.toBeChecked()
    }
    await userEvent.click(screen.getByRole('checkbox', { name: 'Contrat' }))
    await waitFor(() =>
      expect(puts).toEqual([
        {
          url: '/api/spaces/s1/branches/b1/cartographie/types/flux/liens-permis',
          body: { contrat: true, dataset: false, documentation: false },
        },
      ]),
    )
  })

  it('en lecture seule : l’état en texte, sans case', () => {
    setup(true, { contrat: true, dataset: false, documentation: false })
    expect(screen.queryByRole('checkbox')).toBeNull()
    expect(screen.getByText('Contrat : Oui')).toBeInTheDocument()
    expect(screen.getByText('Dataset : Non')).toBeInTheDocument()
  })
})
