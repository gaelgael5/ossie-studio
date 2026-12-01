import { render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { MemoryRouter } from 'react-router-dom'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { setCurrentWorkspace } from '../apiClient'
import { GovernanceTagsPage } from './GovernanceTagsPage'

const BASE = '/api/spaces/s1/branches/b1/governance/tags'
const TAG = { id: 'gouvernance/pii', owner: '', description: 'Données personnelles.', links: {}, properties: {}, stored: true, rules: [], assets: 1 }

function setup() {
  const calls: { method: string; path: string; body?: string }[] = []
  vi.stubGlobal(
    'fetch',
    vi.fn((path: string, init?: RequestInit) => {
      const method = init?.method ?? 'GET'
      calls.push({ method, path, body: init?.body as string | undefined })
      let body: unknown = {}
      if (path === BASE && method === 'GET') body = { tags: [TAG], unmanaged: [{ id: 'finance', assets: 2 }] }
      else if (path === `${BASE}/usages`) {
        body = { usages: { 'gouvernance/pii': [{ source: 'app', path: 'order.schema.yaml', title: 'Order', tags: ['gouvernance/pii', 'finance'] }] } }
      } else if (path === BASE && method === 'POST') body = { ...TAG, id: 'finance', assets: 0 }
      else if (path === '/api/session') body = { authenticated: true, capabilities: ['governance:read', 'governance:write'] }
      return Promise.resolve({ ok: true, status: 200, text: () => Promise.resolve(JSON.stringify(body)) })
    }),
  )
  render(
    <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
      <MemoryRouter>
        <GovernanceTagsPage />
      </MemoryRouter>
    </QueryClientProvider>,
  )
  return calls
}

beforeEach(() => setCurrentWorkspace('s1', 'b1'))
afterEach(() => vi.unstubAllGlobals())

describe('GovernanceTagsPage : usages sur les assets (ticket db130ab5)', () => {
  it('compte, usages du tag choisi, tags non gérés à adopter', async () => {
    const calls = setup()
    const user = userEvent.setup()
    await user.click(await screen.findByRole('button', { name: /pii/ }))
    const usages = await screen.findByRole('region', { name: 'Usages' })
    expect(within(usages).getByRole('link', { name: 'Order' })).toHaveAttribute(
      'href',
      '/curation?source=app&path=order.schema.yaml',
    )
    expect(usages).toHaveTextContent('finance')
    const unmanaged = screen.getByRole('region', { name: 'Tags non gérés' })
    expect(unmanaged).toHaveTextContent('finance')
    await user.click(within(unmanaged).getByRole('button', { name: 'Créer le tag géré' }))
    await waitFor(() => expect(calls.some((c) => c.method === 'POST' && c.path === BASE)).toBe(true))
    expect(JSON.parse(calls.find((c) => c.method === 'POST')!.body!)).toMatchObject({ id: 'finance' })
  })
})
