import { fireEvent, render, screen, waitFor } from '@testing-library/react'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import i18n from '../i18n'
import { SpaceAbandonedBranchesSection } from './SpaceAbandonedBranchesSection'

// Ticket 66f3d824 : les branches de publication abandonnées sur la forge, dans les
// réglages de l'espace, pour l'administrateur de l'espace ; ticket 05058285 : les supprimer.

type Reply = { status: number; body: unknown }

function mockApi(replies: Record<string, Reply | (() => Reply)>, bodies: unknown[] = []): string[] {
  const paths: string[] = []
  vi.stubGlobal(
    'fetch',
    vi.fn((path: string, init?: { body?: string }) => {
      paths.push(path)
      if (init?.body) bodies.push(JSON.parse(init.body))
      const found = replies[path]
      const reply = (typeof found === 'function' ? found() : found) ?? { status: 404, body: { error: 'not_found' } }
      return Promise.resolve({
        ok: reply.status < 400,
        status: reply.status,
        text: () => Promise.resolve(JSON.stringify(reply.body)),
      })
    }),
  )
  return paths
}

function renderSection() {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  return render(
    <QueryClientProvider client={client}>
      <SpaceAbandonedBranchesSection spaceId="s1" />
    </QueryClientProvider>,
  )
}

const ADMIN_ME = { status: 200, body: { capabilities: ['spaces:read', 'spaces:admin'] } }
const LIST = '/api/spaces/s1/abandoned-branches'

beforeEach(async () => {
  await i18n.changeLanguage('fr')
})
afterEach(() => vi.unstubAllGlobals())

describe('SpaceAbandonedBranchesSection', () => {
  it('reste cachée à qui n’administre pas l’espace, sans lire la forge', async () => {
    const paths = mockApi({ '/api/spaces/s1/me': { status: 200, body: { capabilities: ['spaces:read'] } } })
    renderSection()
    await waitFor(() => expect(paths).toContain('/api/spaces/s1/me'))
    expect(screen.queryByRole('heading', { name: 'Branches de publication abandonnées' })).toBeNull()
    expect(paths).not.toContain(LIST)
  })

  it('liste chaque branche avec son cas, sa date, son créateur et ses liens', async () => {
    mockApi({
      '/api/spaces/s1/me': ADMIN_ME,
      [LIST]: {
        status: 200,
        body: {
          truncated: false,
          branches: [
            {
              branch: 'ossie/alice-1/main',
              case: 'settled',
              committed_at: '2026-12-20T10:15:00Z',
              creator: 'Alice',
              creator_source: 'ossie',
              branch_url: 'https://forge.example.org/b/1',
              pr_url: 'https://forge.example.org/pr/1',
              publication_status: 'withdrawn',
            },
            {
              branch: 'ossie/x-2/main',
              case: 'unknown',
              committed_at: null,
              creator: 'Initech Bot',
              creator_source: 'forge',
              branch_url: 'https://forge.example.org/b/2',
              pr_url: null,
              publication_status: null,
            },
          ],
        },
      },
    })
    renderSection()
    const first = (await screen.findByText('ossie/alice-1/main')).closest('tr')
    expect(first).toHaveTextContent('Publication réglée, branche restée')
    expect(first).toHaveTextContent('Alice')
    expect(first).toHaveTextContent('2026')
    expect(screen.getAllByRole('link', { name: 'PR' })[0]).toHaveAttribute('href', 'https://forge.example.org/pr/1')
    const second = screen.getByText('ossie/x-2/main').closest('tr')
    expect(second).toHaveTextContent('Inconnue d’Ossie')
    expect(second).toHaveTextContent('inconnu')
    expect(second).toHaveTextContent('Initech Bot (compte de la forge)')
  })

  it('dit qu’il n’y a aucune branche abandonnée', async () => {
    mockApi({ '/api/spaces/s1/me': ADMIN_ME, [LIST]: { status: 200, body: { branches: [], truncated: false } } })
    renderSection()
    expect(await screen.findByText('Aucune branche abandonnée.')).toBeInTheDocument()
  })

  it('une forge en erreur ne passe pas pour une liste vide', async () => {
    mockApi({ '/api/spaces/s1/me': ADMIN_ME, [LIST]: { status: 502, body: { error: 'connection_url_unreachable' } } })
    renderSection()
    expect(await screen.findByText('La forge n’a pas pu être lue.')).toBeInTheDocument()
    expect(screen.queryByText('Aucune branche abandonnée.')).toBeNull()
  })

  const ROW = {
    branch: 'ossie/bruno-3/main',
    case: 'author_gone',
    committed_at: '2026-12-20T10:15:00Z',
    creator: 'Bruno',
    creator_source: 'ossie',
    branch_url: 'https://forge.example.org/b/3',
    pr_url: 'https://forge.example.org/pr/3',
    publication_status: 'pending',
  }
  const DELETE = '/api/spaces/s1/abandoned-branches/delete'

  it('supprime une branche après confirmation, puis relit la liste', async () => {
    let listed = 0
    const bodies: unknown[] = []
    const paths = mockApi(
      {
        '/api/spaces/s1/me': ADMIN_ME,
        [LIST]: () => ({ status: 200, body: { truncated: false, branches: listed++ === 0 ? [ROW] : [] } }),
        [DELETE]: { status: 200, body: { branch: ROW.branch, deleted: true, closed_pull_requests: [ROW.pr_url] } },
      },
      bodies,
    )
    const confirm = vi.fn(() => true)
    vi.stubGlobal('confirm', confirm)
    renderSection()
    fireEvent.click(await screen.findByRole('button', { name: 'Supprimer la branche ossie/bruno-3/main' }))
    // La PR encore ouverte est annoncée : elle sera fermée sans fusion.
    expect(confirm).toHaveBeenCalledWith(expect.stringContaining('fermée sans fusion'))
    expect(await screen.findByText('Branche « ossie/bruno-3/main » supprimée.')).toBeInTheDocument()
    expect(bodies).toEqual([{ branch: ROW.branch }])
    expect(await screen.findByText('Aucune branche abandonnée.')).toBeInTheDocument()
    expect(paths.filter((p) => p === LIST)).toHaveLength(2)
  })

  it('rien n’est envoyé si la confirmation est refusée', async () => {
    const paths = mockApi({
      '/api/spaces/s1/me': ADMIN_ME,
      [LIST]: { status: 200, body: { truncated: false, branches: [ROW] } },
    })
    vi.stubGlobal('confirm', vi.fn(() => false))
    renderSection()
    fireEvent.click(await screen.findByRole('button', { name: 'Supprimer la branche ossie/bruno-3/main' }))
    expect(paths).not.toContain(DELETE)
  })

  it('affiche le refus, par exemple sans identifiant personnel', async () => {
    mockApi({
      '/api/spaces/s1/me': ADMIN_ME,
      [LIST]: { status: 200, body: { truncated: false, branches: [ROW] } },
      [DELETE]: { status: 409, body: { error: 'abandoned_branch_credential_missing' } },
    })
    vi.stubGlobal('confirm', vi.fn(() => true))
    renderSection()
    fireEvent.click(await screen.findByRole('button', { name: 'Supprimer la branche ossie/bruno-3/main' }))
    expect(await screen.findByText(/Votre identifiant personnel sur la forge est nécessaire/)).toBeInTheDocument()
    expect(screen.getByText('ossie/bruno-3/main')).toBeInTheDocument()
  })
})
