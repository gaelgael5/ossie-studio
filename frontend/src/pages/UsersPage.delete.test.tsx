import { render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { MemoryRouter } from 'react-router'
import { afterEach, describe, expect, it, vi } from 'vitest'
import i18n from '../i18n'
import { UsersPage } from './UsersPage'
import { ALL_WRITE, stubSessionFetch } from '../sessionStub'
import type { UserDeparture } from '../apiClient'

// Supprimer un compte avec un successeur (ticket 5f912462) : réservé à l'administrateur de
// l'instance (Gael, 19/12/2026), jamais son propre compte ; la fenêtre montre ce que la
// personne laisse, et rien n'est abandonné sans une case cochée.

const person = (id: string, email: string, display_name: string) => ({
  id, email, display_name, is_oidc: false, last_login_at: null,
  profile_id: null, profile_pinned: false, teams: [], space_rights: [],
})
const ANA = person('u-ana', 'ana@example.org', 'Ana')
const BEA = person('u-bea', 'bea@example.org', 'Bea')
// Le compte de la session (`sessionStub`) : pas de bouton sur sa propre ligne.
const LEA = person('u-lea', 'lea@example.org', 'Léa')

const DRAFT = {
  kind: 'draft' as const, space_id: 's1', space_name: 'Catalogue', branch_id: 'b1', branch_label: 'principale',
}

const report = (over: Partial<UserDeparture> = {}): UserDeparture => ({
  user: { id: ANA.id, email: ANA.email, display_name: ANA.display_name },
  successor: null,
  successor_required: false,
  work: [],
  reviews: [],
  last_admin_spaces: [],
  connections: [],
  secrets: [],
  successor_hidden_spaces: [],
  ...over,
})

type Reply = { status: number; body: unknown }

function setup(
  departure: (successor: string) => UserDeparture,
  { isAdmin = true, deletion = { status: 200, body: { ok: true } } as Reply } = {},
) {
  const calls: { method: string; path: string; body?: unknown }[] = []
  stubSessionFetch(
    'fetch',
    vi.fn((path: string, init?: RequestInit) => {
      const method = init?.method ?? 'GET'
      calls.push({ method, path, body: init?.body ? JSON.parse(String(init.body)) : undefined })
      let reply: Reply = { status: 200, body: {} }
      if (path.startsWith('/api/users/u-ana/departure')) {
        const successor = new URL(path, 'http://test').searchParams.get('successor_id') ?? ''
        reply = { status: 200, body: departure(successor) }
      } else if (method === 'POST' && path === '/api/users/u-ana/deletion') reply = deletion
      else if (path.startsWith('/api/users')) reply = { status: 200, body: { users: [ANA, BEA, LEA], total: 3 } }
      else if (path === '/api/teams') reply = { status: 200, body: { teams: [] } }
      else if (path === '/api/profiles') reply = { status: 200, body: { profiles: [] } }
      return Promise.resolve({
        ok: reply.status < 400,
        status: reply.status,
        text: () => Promise.resolve(JSON.stringify(reply.body)),
      })
    }),
    ALL_WRITE,
    isAdmin,
  )
  render(
    <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
      <MemoryRouter>
        <UsersPage />
      </MemoryRouter>
    </QueryClientProvider>,
  )
  return calls
}

const open = async (name = 'Supprimer le compte de Ana') => {
  await userEvent.click(await screen.findByRole('button', { name }))
  return screen.findByRole('dialog')
}

afterEach(() => {
  vi.unstubAllGlobals()
  vi.restoreAllMocks()
})

describe('UsersPage : supprimer un compte (ticket 5f912462)', () => {
  it('l’administrateur voit « Supprimer » sur les autres comptes, pas sur le sien', async () => {
    await i18n.changeLanguage('fr')
    setup(() => report())
    expect(await screen.findByRole('button', { name: 'Supprimer le compte de Ana' })).toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Supprimer le compte de Bea' })).toBeInTheDocument()
    expect(screen.queryByRole('button', { name: 'Supprimer le compte de Léa' })).toBeNull()
  })

  it('`users:write` sans être administrateur : ni colonne ni bouton', async () => {
    await i18n.changeLanguage('fr')
    setup(() => report(), { isAdmin: false })
    expect(await screen.findByText('Ana — ana@example.org')).toBeInTheDocument()
    expect(screen.queryByRole('columnheader', { name: 'Actions' })).toBeNull()
    expect(screen.queryByRole('button', { name: /Supprimer le compte/ })).toBeNull()
  })

  it('sans travail : connexions et secrets supprimés listés, confirmation sans successeur', async () => {
    await i18n.changeLanguage('fr')
    const calls = setup(() =>
      report({
        connections: [{ kind: 'forge', label: 'GitHub perso' }, { kind: 'database', label: 'Base perso' }],
        secrets: [{ slug: 'jeton', label: 'Mon jeton' }],
      }),
    )
    const dialog = await open()
    expect(await within(dialog).findByText('Aucun travail non publié : un successeur n’est pas nécessaire.')).toBeInTheDocument()
    expect(within(dialog).getByText('Forge · GitHub perso')).toBeInTheDocument()
    expect(within(dialog).getByText('Base · Base perso')).toBeInTheDocument()
    expect(within(dialog).getByText('Mon jeton')).toBeInTheDocument()
    // Un successeur peut reprendre les connexions personnelles ; sans lui, elles partent.
    expect(within(dialog).getByLabelText('Successeur')).toHaveValue('')
    expect(within(dialog).queryByText(/Des sources publiées citent ces connexions/)).toBeNull()
    await userEvent.click(within(dialog).getByRole('button', { name: 'Supprimer le compte' }))
    await waitFor(() => expect(screen.queryByRole('dialog')).toBeNull())
    const posted = calls.find((c) => c.method === 'POST')
    expect(posted?.body).toEqual({ successor_id: '', abandon: [] })
    // La liste est relue après la suppression.
    const lists = calls.filter((c) => c.method === 'GET' && c.path.startsWith('/api/users?'))
    expect(lists.length).toBeGreaterThan(1)
  })

  it('travail non publié : un successeur est exigé, un conflit doit être abandonné à la main', async () => {
    await i18n.changeLanguage('fr')
    const calls = setup((successor) =>
      successor
        ? report({
            successor: { id: BEA.id, email: BEA.email, display_name: BEA.display_name },
            successor_required: true,
            work: [{ ...DRAFT, conflict: true }],
            successor_hidden_spaces: [{ id: 's2', name: 'Archives' }],
          })
        : report({ successor_required: true, work: [{ ...DRAFT, conflict: false }] }),
    )
    const dialog = await open()
    expect(await within(dialog).findByText('Brouillon · Catalogue / principale')).toBeInTheDocument()
    const confirm = within(dialog).getByRole('button', { name: 'Supprimer le compte' })
    expect(confirm).toBeDisabled()
    // La personne qui part n'est pas proposée comme successeur.
    const select = within(dialog).getByLabelText('Successeur')
    await waitFor(() =>
      expect(within(select).getAllByRole('option').map((o) => o.textContent)).toEqual([
        '— Choisir —',
        'Bea — bea@example.org',
        'Léa — lea@example.org',
      ]),
    )
    await userEvent.selectOptions(select, BEA.id)
    const abandon = await within(dialog).findByLabelText('Abandonner : le successeur en a déjà un sur cette branche')
    expect(within(dialog).getByText(/ne voit pas encore ces espaces.*Archives/)).toBeInTheDocument()
    expect(confirm).toBeDisabled()
    await userEvent.click(abandon)
    await waitFor(() => expect(confirm).toBeEnabled())
    await userEvent.click(confirm)
    await waitFor(() => expect(screen.queryByRole('dialog')).toBeNull())
    expect(calls.find((c) => c.method === 'POST')?.body).toEqual({
      successor_id: BEA.id,
      abandon: [{ kind: 'draft', branch_id: 'b1' }],
    })
  })

  it('connexion citée par une source publiée : un successeur est exigé pour la reprendre', async () => {
    await i18n.changeLanguage('fr')
    const cited = [{ kind: 'forge' as const, label: 'GitHub perso', sources: 2 }]
    const calls = setup((successor) =>
      successor
        ? report({
            successor: { id: BEA.id, email: BEA.email, display_name: BEA.display_name },
            successor_required: true,
            connections: cited,
            connections_follow: true,
          })
        : report({ successor_required: true, connections: cited }),
    )
    const dialog = await open()
    expect(await within(dialog).findByText('Forge · GitHub perso · citée par 2 sources publiées')).toBeInTheDocument()
    expect(within(dialog).getByText(/Des sources publiées citent ces connexions/)).toBeInTheDocument()
    expect(within(dialog).queryByText(/un successeur n’est pas nécessaire/)).toBeNull()
    const confirm = within(dialog).getByRole('button', { name: 'Supprimer le compte' })
    expect(confirm).toBeDisabled()
    await userEvent.selectOptions(within(dialog).getByLabelText('Successeur'), BEA.id)
    expect(await within(dialog).findByText('Connexions personnelles reprises par le successeur')).toBeInTheDocument()
    expect(within(dialog).queryByText(/Des sources publiées citent ces connexions/)).toBeNull()
    await waitFor(() => expect(confirm).toBeEnabled())
    await userEvent.click(confirm)
    await waitFor(() => expect(screen.queryByRole('dialog')).toBeNull())
    expect(calls.find((c) => c.method === 'POST')?.body).toEqual({ successor_id: BEA.id, abandon: [] })
  })

  it('dernier administrateur d’un espace : la suppression est bloquée, l’espace est lié', async () => {
    await i18n.changeLanguage('fr')
    setup(() => report({ last_admin_spaces: [{ id: 's1', name: 'Catalogue' }] }))
    const dialog = await open()
    expect(await within(dialog).findByText(/Dernier administrateur de ces espaces/)).toBeInTheDocument()
    expect(within(dialog).getByRole('link', { name: 'Catalogue' })).toHaveAttribute('href', '/spaces/s1')
    expect(within(dialog).getByRole('button', { name: 'Supprimer le compte' })).toBeDisabled()
  })

  it('un refus du serveur s’affiche en clair et le bilan est relu', async () => {
    await i18n.changeLanguage('fr')
    const calls = setup(() => report(), {
      deletion: { status: 409, body: { error: 'account_successor_conflict', error_args: { count: 1 } } },
    })
    const dialog = await open()
    await userEvent.click(await within(dialog).findByRole('button', { name: 'Supprimer le compte' }))
    expect(await within(dialog).findByRole('alert')).toHaveTextContent('déjà un travail du même genre sur 1 branche')
    await waitFor(() => expect(calls.filter((c) => c.path.includes('/departure')).length).toBe(2))
  })

  it('en anglais', async () => {
    await i18n.changeLanguage('en')
    setup(() => report({ reviews: [{ ...DRAFT, kind: 'review' }] }))
    const dialog = await open('Delete the account of Ana')
    expect(await within(dialog).findByText(/Reviews in progress stopped \(1\)/)).toBeInTheDocument()
    expect(within(dialog).getByRole('button', { name: 'Delete the account' })).toBeEnabled()
  })
})
