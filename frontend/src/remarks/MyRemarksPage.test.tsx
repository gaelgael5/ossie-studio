import { fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { MemoryRouter, useLocation, useNavigate } from 'react-router'
import { afterEach, describe, expect, it, vi } from 'vitest'
import '../i18n'
import type { MyRemark, RemarkDetail } from '../apiClient'
import { MyRemarksPage } from './MyRemarksPage'
import { RemarksEnvelope } from './RemarksEnvelope'
import { useUnreadRemarks } from './inbox'
import { RemarksPanel } from './RemarksPanel'
import { RemarksProvider, useRemarkTarget } from './RemarksProvider'

// « Mes remarques » et l'enveloppe du menu utilisateur (epic « Remarques », ticket 4).

vi.mock('../workspace', () => ({ useOptionalWorkspace: () => ({ spaceId: 's1' }) }))

const PATH = 'cartographie/objets/livre/liv-1.yaml'

function mine(patch: Partial<MyRemark> = {}): MyRemark {
  return {
    id: 'r1',
    space: { id: 's1', name: 'Librairie' },
    path: PATH,
    property_path: null,
    visibility: 'private',
    author: { id: 'u-ana', label: 'Ana' },
    created_at: '2026-12-21T10:00:00+00:00',
    last_activity_at: '2026-12-21T10:00:00+00:00',
    resolved_at: null,
    state: 'open',
    unread: true,
    message_count: 1,
    text: 'Le bon éditeur ?',
    object: { name: 'Un livre', url: '/cartographie/objets/livre/LIV-1?espace=s1&remarque=r1' },
    ...patch,
  }
}

function detail(id: string, text: string): RemarkDetail {
  return {
    id,
    space_id: 's1',
    path: PATH,
    property_path: null,
    visibility: 'private',
    author: { id: 'u-ana', label: 'Ana' },
    created_at: '2026-12-21T10:00:00+00:00',
    last_activity_at: '2026-12-21T10:00:00+00:00',
    resolved_at: null,
    resolved_by: null,
    orphaned_at: null,
    can_resolve: false,
    recipients: [],
    message_count: 1,
    text,
    messages: [{ id: `m-${id}`, author: { id: 'u-ana', label: 'Ana' }, by_agent: false, agent_label: null, kind: 'message', body: text, created_at: '2026-12-21T10:00:00+00:00' }],
  }
}

type Call = { url: string; method: string }

function stubApi(remarks: MyRemark[], unread = { count: 1 }) {
  const calls: Call[] = []
  const reply = (body: unknown, status = 200) =>
    Promise.resolve({ ok: status < 400, status, text: () => Promise.resolve(body === undefined ? '' : JSON.stringify(body)) })
  vi.stubGlobal(
    'fetch',
    vi.fn((input: string, init?: RequestInit) => {
      const url = String(input)
      const method = init?.method ?? 'GET'
      calls.push({ url, method })
      if (url === '/api/me/remarks') return reply({ remarks, unread: remarks.filter((r) => r.unread).length })
      if (url === '/api/me/remarks/unread') return reply(unread)
      if (url.endsWith('/read') && method === 'POST') return Promise.resolve({ ok: true, status: 204, text: () => Promise.resolve('') })
      if (url === '/api/session') return reply({ authenticated: true, bootstrap_required: false, user: null, capabilities: [] })
      if (url === '/api/spaces/s1/me') return reply({ capabilities: ['remarks:use'] })
      if (url.startsWith('/api/spaces/s1/remarks/target')) return reply({ published: true, recipients: [] })
      if (url.startsWith('/api/spaces/s1/remarks?')) return reply({ remarks: [detail('r1', 'Le bon éditeur ?'), detail('r2', 'La date ?')] })
      const found = url.match(/^\/api\/spaces\/s1\/remarks\/(r\d)$/)
      if (found) return reply(detail(found[1], found[1] === 'r2' ? 'La date ?' : 'Le bon éditeur ?'))
      return reply({ error: 'not_found' }, 404)
    }),
  )
  return calls
}

function client() {
  return new QueryClient({ defaultOptions: { queries: { retry: false } } })
}

afterEach(() => vi.unstubAllGlobals())

describe('Mes remarques', () => {
  it('liste les remarques taguées : objet cliquable, auteur, état, non lues distinguées', async () => {
    stubApi([
      mine(),
      mine({ id: 'r2', unread: false, state: 'resolved', resolved_at: '2026-12-21T12:00:00+00:00', text: 'La date ?' }),
    ])
    render(
      <QueryClientProvider client={client()}>
        <MemoryRouter>
          <MyRemarksPage />
        </MemoryRouter>
      </QueryClientProvider>,
    )
    const link = await screen.findAllByRole('link', { name: 'Un livre' })
    expect(link[0]).toHaveAttribute('href', '/cartographie/objets/livre/LIV-1?espace=s1&remarque=r1')
    const rows = screen.getAllByRole('row').slice(1)
    expect(rows).toHaveLength(2)
    expect(rows[0]).toHaveClass('my-remark-unread')
    expect(within(rows[0]).getByText('Non lue')).toBeInTheDocument()
    expect(within(rows[0]).getByText('Ouverte')).toBeInTheDocument()
    expect(within(rows[0]).getByText('Ana')).toBeInTheDocument()
    expect(within(rows[0]).getByText('Librairie')).toBeInTheDocument()
    expect(rows[1]).not.toHaveClass('my-remark-unread')
    expect(within(rows[1]).getByText('Résolue')).toBeInTheDocument()
    // Filtres.
    fireEvent.click(screen.getByRole('button', { name: 'Non lues' }))
    expect(screen.getAllByRole('row')).toHaveLength(2)
    fireEvent.click(screen.getByRole('button', { name: 'Résolues' }))
    expect(screen.getAllByRole('row')).toHaveLength(2)
    expect(screen.getByText('La date ?')).toBeInTheDocument()
  })

  it('une remarque dont l’objet est introuvable reste listée et s’ouvre ; l’ouvrir la marque lue (critères 1, 5)', async () => {
    const calls = stubApi([mine({ object: null, state: 'orphan' })])
    render(
      <QueryClientProvider client={client()}>
        <MemoryRouter>
          <MyRemarksPage />
        </MemoryRouter>
      </QueryClientProvider>,
    )
    expect(await screen.findByText('(Objet introuvable)')).toBeInTheDocument()
    expect(screen.getByText('Orpheline')).toBeInTheDocument()
    expect(screen.queryByRole('link')).not.toBeInTheDocument()
    fireEvent.click(screen.getByRole('button', { name: 'Lire' }))
    const thread = await screen.findByRole('list', { name: 'Conversation' })
    expect(thread).toHaveTextContent('Le bon éditeur ?')
    await waitFor(() => expect(calls).toContainEqual({ url: '/api/spaces/s1/remarks/r1/read', method: 'POST' }))
  })

  it('aucune remarque : le dit', async () => {
    stubApi([])
    render(
      <QueryClientProvider client={client()}>
        <MemoryRouter>
          <MyRemarksPage />
        </MemoryRouter>
      </QueryClientProvider>,
    )
    expect(await screen.findByText('Aucune remarque ne vous est adressée.')).toBeInTheDocument()
  })
})

function Envelope({ enabled }: { enabled: boolean }) {
  return <RemarksEnvelope count={useUnreadRemarks(enabled)} />
}

describe('Enveloppe', () => {
  it('apparaît quand une remarque taguée n’est pas lue, et pas à zéro', async () => {
    stubApi([], { count: 2 })
    const { unmount } = render(
      <QueryClientProvider client={client()}>
        <MemoryRouter>
          <Envelope enabled />
        </MemoryRouter>
      </QueryClientProvider>,
    )
    expect(await screen.findByRole('img', { name: '2 remarques non lues' })).toBeInTheDocument()
    unmount()
    stubApi([], { count: 0 })
    render(
      <QueryClientProvider client={client()}>
        <MemoryRouter>
          <Envelope enabled />
        </MemoryRouter>
      </QueryClientProvider>,
    )
    await waitFor(() => expect(fetch).toHaveBeenCalled())
    expect(screen.queryByRole('img')).not.toBeInTheDocument()
  })

  it('sans le droit, rien n’est demandé ni montré (critère 6)', async () => {
    const calls = stubApi([], { count: 3 })
    render(
      <QueryClientProvider client={client()}>
        <MemoryRouter>
          <Envelope enabled={false} />
        </MemoryRouter>
      </QueryClientProvider>,
    )
    await new Promise((r) => setTimeout(r, 20))
    expect(calls.filter((c) => c.url.startsWith('/api/me/remarks'))).toEqual([])
    expect(screen.queryByRole('img')).not.toBeInTheDocument()
  })

  it('se relit à la navigation suivante (critère 7)', async () => {
    const calls = stubApi([], { count: 1 })
    function Go() {
      const navigate = useNavigate()
      return (
        <button type="button" onClick={() => navigate('/b')}>
          aller
        </button>
      )
    }
    render(
      <QueryClientProvider client={client()}>
        <MemoryRouter initialEntries={['/a']}>
          <Envelope enabled />
          <Go />
        </MemoryRouter>
      </QueryClientProvider>,
    )
    await screen.findByRole('img')
    const reads = () => calls.filter((c) => c.url === '/api/me/remarks/unread').length
    const before = reads()
    fireEvent.click(screen.getByRole('button', { name: 'aller' }))
    await waitFor(() => expect(reads()).toBeGreaterThan(before))
  })
})

describe('Lien vers la fiche', () => {
  it('?remarque= ouvre l’onglet sur la remarque et retire le paramètre', async () => {
    const calls = stubApi([])
    function Target() {
      useRemarkTarget({ spaceId: 's1', branchId: 'b1', path: PATH, title: 'Un livre', properties: [] })
      return null
    }
    function Where() {
      return <span data-testid="where">{useLocation().search}</span>
    }
    render(
      <QueryClientProvider client={client()}>
        <MemoryRouter initialEntries={['/cartographie/objets/livre/LIV-1?espace=s1&remarque=r2']}>
          <RemarksProvider>
            <Target />
            <Where />
            <RemarksPanel />
          </RemarksProvider>
        </MemoryRouter>
      </QueryClientProvider>,
    )
    const thread = await screen.findByRole('list', { name: 'Conversation' })
    expect(thread).toHaveTextContent('La date ?')
    await waitFor(() => expect(screen.getByTestId('where').textContent).toBe('?espace=s1'))
    await waitFor(() => expect(calls).toContainEqual({ url: '/api/spaces/s1/remarks/r2/read', method: 'POST' }))
  })
})
