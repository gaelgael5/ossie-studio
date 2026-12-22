import { fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { afterEach, describe, expect, it, vi } from 'vitest'
import '../i18n'
import type { AdminRemark } from '../apiClient'
import { SpaceRemarksSection } from './SpaceRemarksSection'

// « Remarques des espaces » dans « Réglages » (epic « Remarques », ticket 5).

const PATH = 'cartographie/objets/livre/liv-1.yaml'

function remark(patch: Partial<AdminRemark> = {}): AdminRemark {
  return {
    id: 'r1',
    space_id: 's1',
    path: PATH,
    property_path: null,
    visibility: 'private',
    author: { id: 'u-ana', label: 'Ana' },
    created_at: '2026-12-21T10:00:00+00:00',
    last_activity_at: '2026-12-21T10:00:00+00:00',
    resolved_at: null,
    resolved_by: null,
    orphaned_at: '2026-12-21T11:00:00+00:00',
    state: 'orphan',
    recipients: [{ id: 'u-cyd', label: 'Cyd', email: 'cyd@example.org' }],
    message_count: 1,
    text: 'Entre nous',
    ...patch,
  }
}

type Call = { url: string; method: string }

function stubApi() {
  const calls: Call[] = []
  let resolved = false
  const reply = (body: unknown, status = 200) =>
    Promise.resolve({ ok: status < 400, status, text: () => Promise.resolve(JSON.stringify(body)) })
  vi.stubGlobal(
    'fetch',
    vi.fn((input: string, init?: RequestInit) => {
      const url = String(input)
      const method = init?.method ?? 'GET'
      calls.push({ url, method })
      if (url === '/api/spaces')
        return reply({
          spaces: [
            { id: 's0', name: 'Lu seulement', my_rights: [] },
            { id: 's1', name: 'Librairie', my_rights: ['spaces:admin'] },
          ],
        })
      const current = resolved ? remark({ state: 'resolved', resolved_at: '2026-12-22T09:00:00+00:00' }) : remark()
      if (url.startsWith('/api/spaces/s1/remarks-admin?')) return reply({ remarks: [current], truncated: false })
      const message = { id: 'm1', author: { id: 'u-ana', label: 'Ana' }, by_agent: false, agent_label: null, kind: 'message', body: 'Entre nous', created_at: '2026-12-21T10:00:00+00:00' }
      if (url === '/api/spaces/s1/remarks-admin/r1') return reply({ ...current, messages: [message] })
      if (url === '/api/spaces/s1/remarks-admin/r1/resolve' && method === 'POST') {
        resolved = true
        return reply({ ...remark({ state: 'resolved' }), messages: [message] })
      }
      return reply({ error: 'not_found' }, 404)
    }),
  )
  return calls
}

afterEach(() => vi.unstubAllGlobals())

describe('Remarques des espaces', () => {
  it('ne propose que les espaces administrés, lit une remarque privée et la résout', async () => {
    const calls = stubApi()
    render(
      <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
        <SpaceRemarksSection />
      </QueryClientProvider>,
    )
    const select = await screen.findByRole('combobox', { name: 'Espace' })
    expect(within(select).getAllByRole('option').map((o) => o.textContent)).toEqual(['Librairie'])
    expect(await screen.findByText(PATH)).toBeInTheDocument()
    expect(screen.getByText('Orpheline')).toBeInTheDocument()
    expect(screen.getByText('Privée')).toBeInTheDocument()

    fireEvent.click(screen.getByRole('button', { name: 'Orphelines' }))
    await waitFor(() => expect(calls.some((c) => c.url.endsWith('remarks-admin?state=orphan'))).toBe(true))

    fireEvent.click(await screen.findByRole('button', { name: 'Lire' }))
    expect(await screen.findByText('Destinataires : Cyd')).toBeInTheDocument()

    fireEvent.click(screen.getByRole('button', { name: 'Résoudre' }))
    await waitFor(() => expect(calls.some((c) => c.method === 'POST' && c.url.endsWith('/r1/resolve'))).toBe(true))
    expect(await screen.findByText('Résolue')).toBeInTheDocument()
    expect(screen.queryByRole('button', { name: 'Résoudre' })).not.toBeInTheDocument()
  })
})
