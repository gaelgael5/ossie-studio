import { render, screen, within } from '@testing-library/react'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { afterEach, describe, expect, it, vi } from 'vitest'
import '../i18n'
import type { RemarkDetail, RemarkMessage } from '../apiClient'
import { RemarkThread } from './RemarksPanel'

// Remarques, ticket 5 : une remarque résolue par une publication (objet ou propriété
// supprimés) le dit dans sa conversation ; une remarque orpheline porte un badge.

const PATH = 'cartographie/objets/livre/liv-1.yaml'
const ANA = { id: 'u-ana', label: 'Ana' }

function message(patch: Partial<RemarkMessage>): RemarkMessage {
  return { id: 'm1', author: ANA, by_agent: false, agent_label: null, kind: 'message', body: 'Texte', created_at: '2026-12-21T10:00:00+00:00', ...patch }
}

function remark(patch: Partial<RemarkDetail>): RemarkDetail {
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
    resolved_by: null,
    orphaned_at: null,
    can_resolve: true,
    recipients: [],
    message_count: 1,
    text: 'Le bon éditeur ?',
    messages: [message({ body: 'Le bon éditeur ?' })],
    ...patch,
  }
}

function show(data: RemarkDetail) {
  vi.stubGlobal(
    'fetch',
    vi.fn((input: string) => {
      const body = String(input) === '/api/spaces/s1/remarks/r1' ? data : {}
      return Promise.resolve({ ok: true, status: 200, text: () => Promise.resolve(JSON.stringify(body)) })
    }),
  )
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  render(
    <QueryClientProvider client={client}>
      <RemarkThread
        target={{ spaceId: 's1', branchId: 'b1', path: PATH, title: 'Un livre', properties: [] }}
        id="r1"
        propertyLabel={() => null}
        onBack={() => undefined}
      />
    </QueryClientProvider>,
  )
}

afterEach(() => vi.unstubAllGlobals())

describe('Remarques : suivre l’objet', () => {
  it('résolue par la suppression de l’objet : le message système le dit', async () => {
    show(
      remark({
        resolved_at: '2026-12-21T12:00:00+00:00',
        messages: [
          message({ body: 'Le bon éditeur ?' }),
          message({ id: 'm2', kind: 'object_deleted', author: { id: null, label: '' }, body: '', created_at: '2026-12-21T12:00:00+00:00' }),
        ],
      }),
    )
    const thread = await screen.findByRole('list', { name: 'Conversation' })
    expect(within(thread).getByText(/l’objet a été supprimé par une publication$/)).toBeInTheDocument()
    expect(screen.queryByText('Orpheline')).not.toBeInTheDocument()
  })

  it('résolue par la suppression de la propriété visée', async () => {
    show(
      remark({
        resolved_at: '2026-12-21T12:00:00+00:00',
        messages: [message({}), message({ id: 'm2', kind: 'property_deleted', author: { id: null, label: '' }, body: '' })],
      }),
    )
    const thread = await screen.findByRole('list', { name: 'Conversation' })
    expect(within(thread).getByText(/la propriété visée a été supprimée par une publication$/)).toBeInTheDocument()
  })

  it('orpheline : un badge, la remarque reste lisible', async () => {
    show(remark({ orphaned_at: '2026-12-21T12:00:00+00:00' }))
    const badge = await screen.findByText('Orpheline')
    expect(badge).toHaveAttribute('title', expect.stringContaining('ne sont plus trouvés'))
    expect(screen.getByText('Le bon éditeur ?')).toBeInTheDocument()
  })
})
