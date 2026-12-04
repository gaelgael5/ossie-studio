import { render, screen, waitFor } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { afterEach, describe, expect, it, vi } from 'vitest'
import { LeftoverRawNotice } from './LeftoverRawNotice'

const BASE = '/api/spaces/s1/branches/b1/draft/leftover-raw'
const LEFTOVER = {
  files: 3,
  sources: [
    { source: 'app', files: 2 },
    { source: 'old', files: 1 },
  ],
}

function setup(capabilities: string[], leftover: unknown = LEFTOVER) {
  const calls: { method: string; path: string }[] = []
  let current = leftover
  vi.stubGlobal(
    'fetch',
    vi.fn((path: string, init?: RequestInit) => {
      const method = init?.method ?? 'GET'
      calls.push({ method, path })
      let body: unknown = {}
      if (path === '/api/session') body = { authenticated: true, capabilities }
      else if (path === BASE && method === 'DELETE') {
        current = { files: 0, sources: [] }
        body = { removed: 3, revision: 'draft:4' }
      } else if (path === BASE) body = current
      return Promise.resolve({ ok: true, status: 200, text: () => Promise.resolve(JSON.stringify(body)) })
    }),
  )
  render(
    <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
      <LeftoverRawNotice spaceId="s1" branchId="b1" />
    </QueryClientProvider>,
  )
  return calls
}

afterEach(() => vi.unstubAllGlobals())

describe('Raw resté dans le dépôt (ticket 1e5b3664)', () => {
  it('confirmation par source, un seul retrait dans le brouillon, puis le résultat dit', async () => {
    const calls = setup(['sources:read', 'sources:declare'])
    expect(
      await screen.findByText(
        'Votre dépôt garde 3 fichiers sous sources/*/raw/ : raw vit désormais en base, plus rien ne les lit.',
      ),
    ).toBeInTheDocument()
    const user = userEvent.setup()
    await user.click(await screen.findByRole('button', { name: 'Retirer sources/*/raw/ du dépôt' }))
    expect(screen.getByText('sources/app/raw/ : 2 fichiers')).toBeInTheDocument()
    expect(screen.getByText('sources/old/raw/ : 1 fichier')).toBeInTheDocument()
    await user.click(screen.getByRole('button', { name: 'Retirer' }))
    expect(
      await screen.findByText(
        '3 fichiers sous sources/*/raw/ retirés de votre brouillon : ils disparaîtront du dépôt à la publication.',
      ),
    ).toBeInTheDocument()
    expect(screen.queryByText(/Votre dépôt garde/)).not.toBeInTheDocument()
    expect(calls.filter((c) => c.method === 'DELETE')).toEqual([{ method: 'DELETE', path: BASE }])
  })

  it('annuler : rien n’est écrit', async () => {
    const calls = setup(['sources:read', 'sources:declare'])
    const user = userEvent.setup()
    await user.click(await screen.findByRole('button', { name: 'Retirer sources/*/raw/ du dépôt' }))
    await user.click(screen.getByRole('button', { name: 'Annuler' }))
    expect(screen.queryByText('sources/app/raw/ : 2 fichiers')).not.toBeInTheDocument()
    expect(calls.some((c) => c.method === 'DELETE')).toBe(false)
  })

  it('sans le droit de déclarer les sources : l’avis sans bouton', async () => {
    setup(['sources:read'])
    expect(await screen.findByText(/Votre dépôt garde/)).toBeInTheDocument()
    expect(screen.queryByRole('button', { name: 'Retirer sources/*/raw/ du dépôt' })).not.toBeInTheDocument()
  })

  it('aucun fichier sous raw/ : rien ne s’affiche', async () => {
    const calls = setup(['sources:read', 'sources:declare'], { files: 0, sources: [] })
    await waitFor(() => expect(calls.some((c) => c.path === BASE)).toBe(true))
    expect(screen.queryByRole('status')).not.toBeInTheDocument()
  })
})
