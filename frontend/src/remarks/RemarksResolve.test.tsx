import { fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { afterEach, describe, expect, it, vi } from 'vitest'
import '../i18n'
import type { RemarkDetail, RemarkMessage } from '../apiClient'
import { RemarksPanel } from './RemarksPanel'
import { type RemarkTarget, RemarksProvider, useRemarkTarget } from './RemarksProvider'

// Onglet « Remarques » (epic « Remarques », ticket 3) : Résoudre et Rouvrir, remarques
// résolues repliées sous les ouvertes, résolution et réouverture inscrites dans la
// conversation.

vi.mock('../workspace', () => ({ useOptionalWorkspace: () => ({ spaceId: 's1' }) }))

const PATH = 'cartographie/objets/livre/liv-1.yaml'
const TARGET: RemarkTarget = { spaceId: 's1', branchId: 'b1', path: PATH, title: 'Un livre', properties: [] }
const ANA = { id: 'u-ana', label: 'Ana' }

function message(patch: Partial<RemarkMessage>): RemarkMessage {
  return { id: 'm1', author: ANA, by_agent: false, agent_label: null, kind: 'message', body: 'Texte', created_at: '2026-12-21T10:00:00+00:00', ...patch }
}

function remark(patch: Partial<RemarkDetail> = {}): RemarkDetail {
  return {
    id: 'r1',
    space_id: 's1',
    path: PATH,
    property_path: null,
    visibility: 'public',
    author: ANA,
    created_at: '2026-12-21T10:00:00+00:00',
    last_activity_at: '2026-12-21T10:00:00+00:00',
    resolved_at: null,
    orphaned_at: null,
    resolved_by: null,
    can_resolve: true,
    recipients: [],
    message_count: 1,
    text: 'Ouverte',
    messages: [message({ body: 'Ouverte' })],
    ...patch,
  }
}

const DONE = remark({
  id: 'r2',
  text: 'Déjà close',
  resolved_at: '2026-12-21T11:00:00+00:00',
  resolved_by: ANA,
  messages: [message({ body: 'Déjà close' }), message({ id: 'm2', kind: 'resolved', body: '', created_at: '2026-12-21T11:00:00+00:00' })],
})

type Call = { url: string; method: string }

function setup({ canResolve = true }: { canResolve?: boolean } = {}) {
  const calls: Call[] = []
  let open: RemarkDetail = remark({ can_resolve: canResolve })
  const reply = (body: unknown, status = 200) =>
    Promise.resolve({ ok: status < 400, status, text: () => Promise.resolve(JSON.stringify(body)) })
  vi.stubGlobal(
    'fetch',
    vi.fn((input: string, init?: RequestInit) => {
      const url = String(input)
      const method = init?.method ?? 'GET'
      calls.push({ url, method })
      if (url === '/api/session') return reply({ authenticated: true, bootstrap_required: false, user: null, capabilities: [] })
      if (url === '/api/spaces/s1/me') return reply({ capabilities: ['remarks:use'] })
      if (url.startsWith('/api/spaces/s1/remarks/target')) return reply({ published: true, recipients: [] })
      if (url.startsWith('/api/spaces/s1/remarks?')) return reply({ remarks: [open, DONE] })
      if (url === '/api/spaces/s1/remarks/r1/resolve') {
        open = remark({
          resolved_at: '2026-12-21T12:00:00+00:00',
          resolved_by: ANA,
          messages: [...open.messages, message({ id: 'm3', kind: 'resolved', body: '', created_at: '2026-12-21T12:00:00+00:00' })],
        })
        return reply(open)
      }
      if (url === '/api/spaces/s1/remarks/r1') return reply(open)
      if (url === '/api/spaces/s1/remarks/r2') return reply(DONE)
      return reply({ error: 'not_found' }, 404)
    }),
  )
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  function Target() {
    useRemarkTarget(TARGET)
    return null
  }
  render(
    <QueryClientProvider client={client}>
      <RemarksProvider>
        <Target />
        <RemarksPanel />
      </RemarksProvider>
    </QueryClientProvider>,
  )
  return calls
}

afterEach(() => vi.unstubAllGlobals())

describe('Remarques : résoudre, rouvrir', () => {
  it('replie les remarques résolues sous les ouvertes, dépliables et lisibles', async () => {
    setup()
    await screen.findByRole('button', { name: /Ouverte/ })
    const folded = screen.getByText('1 remarque résolue').closest('details')
    expect(folded).not.toBeNull()
    expect(folded).not.toHaveAttribute('open')
    const card = within(folded as HTMLElement).getByRole('button', { name: /Déjà close/ })
    expect(card).toHaveTextContent('Résolue')
    fireEvent.click(screen.getByText('1 remarque résolue'))
    fireEvent.click(card)
    const thread = await screen.findByRole('list', { name: 'Conversation' })
    expect(within(thread).getByText(/^Résolue par Ana le /)).toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Rouvrir' })).toBeInTheDocument()
  })

  it('Résoudre inscrit la résolution dans la conversation et replie la remarque', async () => {
    const calls = setup()
    fireEvent.click(await screen.findByRole('button', { name: /Ouverte/ }))
    fireEvent.click(await screen.findByRole('button', { name: 'Résoudre' }))
    expect(await screen.findByRole('button', { name: 'Rouvrir' })).toBeInTheDocument()
    expect(calls.find((c) => c.method === 'POST' && !c.url.endsWith('/read'))?.url).toBe('/api/spaces/s1/remarks/r1/resolve')
    const thread = screen.getByRole('list', { name: 'Conversation' })
    expect(within(thread).getAllByRole('listitem')).toHaveLength(2)
    expect(within(thread).getByText(/^Résolue par Ana le /)).toBeInTheDocument()
    fireEvent.click(screen.getByRole('button', { name: '← Toutes les remarques' }))
    await waitFor(() => expect(screen.getByText('2 remarques résolues')).toBeInTheDocument())
  })

  it('sans être auteur ni destinataire : ni Résoudre ni Rouvrir', async () => {
    setup({ canResolve: false })
    fireEvent.click(await screen.findByRole('button', { name: /Ouverte/ }))
    await screen.findByRole('list', { name: 'Conversation' })
    expect(screen.queryByRole('button', { name: 'Résoudre' })).not.toBeInTheDocument()
  })
})
