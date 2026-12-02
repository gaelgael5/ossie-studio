import { render, screen, waitFor } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { afterEach, describe, expect, it, vi } from 'vitest'
import { OrphanAssetsNotice } from './OrphanAssetsNotice'

const BASE = '/api/spaces/s1/branches/b1/sources/orphan-assets'
const FILES = [
  'sources/snowflake-pickup/assets/carrier-dim-account.schema.yaml',
  'sources/snowflake-pickup/assets/carrier-dim-carrier.schema.yaml',
]

function setup(capabilities: string[], sources: unknown[] = [{ source: 'snowflake-pickup', files: FILES }]) {
  const calls: { method: string; path: string }[] = []
  let current = sources
  vi.stubGlobal(
    'fetch',
    vi.fn((path: string, init?: RequestInit) => {
      const method = init?.method ?? 'GET'
      calls.push({ method, path })
      let body: unknown = {}
      if (path === '/api/session') body = { authenticated: true, capabilities }
      else if (path === BASE) body = { sources: current }
      else if (method === 'DELETE') {
        current = []
        return Promise.resolve({ ok: true, status: 204, text: () => Promise.resolve('') })
      }
      return Promise.resolve({ ok: true, status: 200, text: () => Promise.resolve(JSON.stringify(body)) })
    }),
  )
  render(
    <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
      <OrphanAssetsNotice spaceId="s1" branchId="b1" />
    </QueryClientProvider>,
  )
  return calls
}

afterEach(() => vi.unstubAllGlobals())

describe('Assets orphelins d’une source supprimée (ticket 014d0d80)', () => {
  it('confirmation qui liste les fichiers, puis suppression dans le brouillon', async () => {
    const calls = setup(['sources:read', 'sources:declare'])
    expect(
      await screen.findByText('La source « snowflake-pickup » n’existe plus : 2 fichiers d’assets restent orphelins.'),
    ).toBeInTheDocument()
    const user = userEvent.setup()
    await user.click(await screen.findByRole('button', { name: 'Supprimer les assets orphelins' }))
    expect(screen.getByText(FILES[0])).toBeInTheDocument()
    await user.click(screen.getByRole('button', { name: 'Supprimer' }))
    await waitFor(() => expect(screen.queryByText(/n’existe plus/)).not.toBeInTheDocument())
    expect(calls).toContainEqual({ method: 'DELETE', path: `${BASE}/snowflake-pickup` })
  })

  it('annuler : rien n’est écrit', async () => {
    const calls = setup(['sources:read', 'sources:declare'])
    const user = userEvent.setup()
    await user.click(await screen.findByRole('button', { name: 'Supprimer les assets orphelins' }))
    await user.click(screen.getByRole('button', { name: 'Annuler' }))
    expect(screen.queryByText(FILES[0])).not.toBeInTheDocument()
    expect(calls.some((c) => c.method === 'DELETE')).toBe(false)
  })

  it('sans le droit de déclarer les sources : le bandeau sans bouton', async () => {
    setup(['sources:read'])
    expect(await screen.findByText(/n’existe plus/)).toBeInTheDocument()
    expect(screen.queryByRole('button', { name: 'Supprimer les assets orphelins' })).not.toBeInTheDocument()
  })

  it('aucun orphelin : rien ne s’affiche', async () => {
    const calls = setup(['sources:read'], [])
    await waitFor(() => expect(calls.some((c) => c.path === BASE)).toBe(true))
    expect(screen.queryByRole('status')).not.toBeInTheDocument()
  })
})
