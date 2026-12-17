import { render, screen, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { MemoryRouter } from 'react-router-dom'
import { afterEach, describe, expect, it, vi } from 'vitest'
import { DatabasesSection } from './DatabasesSection'
import { stubSessionFetch } from '../sessionStub'

// Ticket 7d7afcd3 — une connexion de base dit combien de sources publiées la citent, et
// le refus de la supprimer s'affiche avec le nombre et les sources nommées.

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
    used_by_sources: 3,
    owner: 'me',
    shared: false,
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

describe('DatabasesSection — sources qui citent une connexion', () => {
  it('affiche le nombre de sources publiées de chaque connexion', async () => {
    setup([row(), row({ id: 'pg-2', label: 'PG libre', slug: 'pg-libre', used_by_sources: 0 })])
    const used = within((await screen.findByText('PG ventes')).closest('tr') as HTMLElement)
    expect(used.getByText('Utilisée par : 3 source(s)')).toBeInTheDocument()
    const free = within(screen.getByText('PG libre').closest('tr') as HTMLElement)
    expect(free.getByText('Utilisée par : 0 source(s)')).toBeInTheDocument()
  })

  it('affiche le refus de supprimer une connexion citée, avec les sources nommées', async () => {
    const deleted = setup([row()], {
      error: 'connection_used_by_sources',
      error_args: { count: 3, sources: 'Ventes / erp (principale), Ventes / crm (principale)' },
    })
    const user = userEvent.setup()
    await user.click(await screen.findByRole('button', { name: 'Supprimer' }))
    await user.click(screen.getByRole('button', { name: 'Confirmer la suppression' }))
    expect(
      await screen.findByText(
        'Suppression refusée : 3 source(s) publiée(s) citent cette connexion et ne se collecteraient plus. ' +
          'Changez d’abord leur connexion, ou supprimez-les. Ventes / erp (principale), Ventes / crm (principale)',
      ),
    ).toBeInTheDocument()
    expect(deleted).toEqual(['/api/db-connections/pg-1?delete_secret=false'])
    // La connexion est toujours là : rien n'a été supprimé.
    expect(screen.getByText('PG ventes')).toBeInTheDocument()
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
