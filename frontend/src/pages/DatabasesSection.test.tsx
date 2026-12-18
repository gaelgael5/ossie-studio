import { render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { MemoryRouter } from 'react-router-dom'
import { afterEach, describe, expect, it, vi } from 'vitest'
import { DatabasesSection } from './DatabasesSection'
import { stubSessionFetch } from '../sessionStub'

// Connexions de base personnelles : ce que la liste montre et propose.

function row(over: Record<string, unknown> = {}) {
  return {
    id: 'pg-1',
    label: 'PG ventes',
    slug: 'pg-ventes',
    engine: 'postgres',
    target: 'pg.example:5432/ventes',
    identity: 'ossie',
    server_version: '16.2',
    last_status: 'valid',
    last_error_code: null,
    last_checked_at: null,
    secret_slug: 'pg',
    secret_label: 'Mot de passe',
    secret_used_by_others: 0,
    owner: 'me',
    can_manage: true,
    ...over,
  }
}

function setup(rows: unknown[], refusal?: { error: string; error_args: Record<string, unknown> }) {
  const deleted: string[] = []
  stubSessionFetch(
    'fetch',
    vi.fn((path: string, init?: RequestInit) => {
      const method = init?.method ?? 'GET'
      let status = 200
      let body: unknown = {}
      if (method === 'DELETE') {
        deleted.push(path)
        if (refusal) {
          status = 409
          body = refusal
        }
      } else if (path === '/api/db-connections') body = { connections: rows }
      else if (path === '/api/db-connections/engines') body = { engines: [] }
      return Promise.resolve({ ok: status < 400, status, text: () => Promise.resolve(JSON.stringify(body)) })
    }),
  )
  render(
    <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
      <MemoryRouter>
        <DatabasesSection />
      </MemoryRouter>
    </QueryClientProvider>,
  )
  return deleted
}

afterEach(() => vi.unstubAllGlobals())

// Ticket d6c0e8f2 : une source ne cite qu'une connexion de son espace. Une connexion
// personnelle n'est citée par aucune source et ne se partage pas : ni compteur de sources,
// ni bouton « Partager » ; sa suppression n'est pas refusée pour des sources.
describe('DatabasesSection — connexion personnelle (d6c0e8f2)', () => {
  it('ni compteur de sources ni partage ; « Tester » reste', async () => {
    setup([row()])
    const line = within((await screen.findByText('PG ventes')).closest('tr') as HTMLElement)
    expect(line.queryByText(/Utilisée par/)).not.toBeInTheDocument()
    expect(line.queryByRole('button', { name: /partager/i })).not.toBeInTheDocument()
    expect(line.getByRole('button', { name: 'Tester' })).toBeInTheDocument()
  })

  it('se supprime sans refus lié aux sources', async () => {
    const deleted = setup([row()])
    const user = userEvent.setup()
    await user.click(await screen.findByRole('button', { name: 'Supprimer' }))
    await user.click(screen.getByRole('button', { name: 'Confirmer la suppression' }))
    await waitFor(() => expect(deleted).toEqual(['/api/db-connections/pg-1?delete_secret=false']))
  })
})

describe('DatabasesSection — supprimer aussi le secret (ticket 0c59c37d)', () => {
  it('ne propose la case que si la suppression du secret aura un effet', async () => {
    setup([row({ secret_deletable: false })])
    const user = userEvent.setup()
    await user.click(await screen.findByRole('button', { name: 'Supprimer' }))
    expect(screen.getByRole('button', { name: 'Confirmer la suppression' })).toBeInTheDocument()
    expect(screen.queryByRole('checkbox')).not.toBeInTheDocument()
  })

  it('propose la case pour un secret que la personne peut supprimer', async () => {
    const deleted = setup([row({ secret_deletable: true })])
    const user = userEvent.setup()
    await user.click(await screen.findByRole('button', { name: 'Supprimer' }))
    await user.click(screen.getByRole('checkbox'))
    await user.click(screen.getByRole('button', { name: 'Confirmer la suppression' }))
    expect(deleted).toEqual(['/api/db-connections/pg-1?delete_secret=true'])
  })
})
