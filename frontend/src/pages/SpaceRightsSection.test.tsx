import { render, screen, waitFor } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import i18n from '../i18n'
import { SpaceRightsSection } from './SpaceRightsSection'

// Décision de Gael, ticket 19a24032 : l'administrateur global et l'administrateur d'un
// espace accordent et retirent, par personne, l'administration de l'espace et le droit
// de le supprimer.

type Reply = { status: number; body: unknown }
type Call = { method: string; path: string; body: string | undefined }

function mockApi(replies: Record<string, Reply>): Call[] {
  const calls: Call[] = []
  vi.stubGlobal(
    'fetch',
    vi.fn((path: string, init?: RequestInit) => {
      const method = init?.method ?? 'GET'
      calls.push({ method, path, body: init?.body as string | undefined })
      const reply = replies[`${method} ${path}`] ?? { status: 404, body: { error: 'not_found' } }
      return Promise.resolve({
        ok: reply.status < 400,
        status: reply.status,
        text: () => Promise.resolve(reply.body === null ? '' : JSON.stringify(reply.body)),
      })
    }),
  )
  return calls
}

function renderSection() {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  return render(
    <QueryClientProvider client={client}>
      <SpaceRightsSection spaceId="s1" />
    </QueryClientProvider>,
  )
}

const ADMIN_ME = { status: 200, body: { capabilities: ['spaces:read', 'spaces:admin'] } }
const BOB = { user_id: 'u1', email: 'bob@x.org', display_name: 'Bob', rights: ['spaces:delete'] }

beforeEach(async () => {
  await i18n.changeLanguage('fr')
})
afterEach(() => vi.unstubAllGlobals())

describe('SpaceRightsSection', () => {
  it('reste cachée à qui n’administre pas l’espace, sans lire la liste des droits', async () => {
    const calls = mockApi({ 'GET /api/spaces/s1/me': { status: 200, body: { capabilities: ['spaces:read'] } } })
    renderSection()
    await waitFor(() => expect(calls.some((c) => c.path === '/api/spaces/s1/me')).toBe(true))
    expect(screen.queryByRole('heading', { name: 'Administrateurs de l’espace' })).toBeNull()
    expect(calls.some((c) => c.path === '/api/spaces/s1/rights')).toBe(false)
  })

  it('liste les personnes et leurs droits, et retire un droit', async () => {
    const calls = mockApi({
      'GET /api/spaces/s1/me': ADMIN_ME,
      'GET /api/spaces/s1/rights': { status: 200, body: { rights: [BOB] } },
      'DELETE /api/spaces/s1/rights/u1/spaces:delete': { status: 204, body: null },
    })
    renderSection()
    const row = (await screen.findByText('bob@x.org')).closest('tr')
    expect(row).toHaveTextContent('Supprimer l’espace')
    expect(row).not.toHaveTextContent('Administrer l’espace')
    await userEvent.click(screen.getByRole('button', { name: 'Retirer « Supprimer l’espace » à bob@x.org' }))
    await waitFor(() =>
      expect(calls.some((c) => c.method === 'DELETE' && c.path === '/api/spaces/s1/rights/u1/spaces:delete')).toBe(true),
    )
  })

  it('accorde un droit à une personne désignée par son adresse', async () => {
    const calls = mockApi({
      'GET /api/spaces/s1/me': ADMIN_ME,
      'GET /api/spaces/s1/rights': { status: 200, body: { rights: [] } },
      'POST /api/spaces/s1/rights': { status: 200, body: { rights: [BOB] } },
    })
    const user = userEvent.setup()
    renderSection()
    expect(await screen.findByText('Aucun droit accordé sur cet espace.')).toBeInTheDocument()
    await user.type(screen.getByLabelText('Adresse de la personne'), 'bob@x.org')
    await user.selectOptions(screen.getByLabelText('Droit'), 'spaces:delete')
    await user.click(screen.getByRole('button', { name: 'Accorder' }))
    await waitFor(() => expect(calls.some((c) => c.method === 'POST')).toBe(true))
    const post = calls.find((c) => c.method === 'POST')
    expect(JSON.parse(post?.body ?? '{}')).toEqual({ email: 'bob@x.org', right: 'spaces:delete' })
  })

  // Ticket 3e06da82 : un espace garde toujours un administrateur nommé.
  it('désactive le retrait du dernier administrateur, et le dit', async () => {
    const ana = { user_id: 'u2', email: 'ana@x.org', display_name: '', rights: ['spaces:admin', 'spaces:delete'] }
    mockApi({
      'GET /api/spaces/s1/me': ADMIN_ME,
      'GET /api/spaces/s1/rights': { status: 200, body: { rights: [ana, BOB] } },
    })
    renderSection()
    const last = await screen.findByRole('button', { name: 'Retirer « Administrer l’espace » à ana@x.org' })
    expect(last).toBeDisabled()
    expect(last).toHaveAttribute('title', i18n.t('spaceRightsLastAdmin'))
    expect(screen.getByText(i18n.t('spaceRightsLastAdmin'), { selector: 'p' })).toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Retirer « Supprimer l’espace » à ana@x.org' })).toBeEnabled()
  })

  it('laisse retirer un administrateur quand il en reste un autre, et affiche le refus du serveur', async () => {
    const ana = { user_id: 'u2', email: 'ana@x.org', display_name: '', rights: ['spaces:admin'] }
    const cid = { user_id: 'u3', email: 'cid@x.org', display_name: '', rights: ['spaces:admin'] }
    mockApi({
      'GET /api/spaces/s1/me': ADMIN_ME,
      'GET /api/spaces/s1/rights': { status: 200, body: { rights: [ana, cid] } },
      // Un autre administrateur vient d'être retiré ailleurs : le serveur refuse.
      'DELETE /api/spaces/s1/rights/u2/spaces:admin': { status: 409, body: { error: 'space_last_admin' } },
    })
    renderSection()
    const button = await screen.findByRole('button', { name: 'Retirer « Administrer l’espace » à ana@x.org' })
    expect(button).toBeEnabled()
    expect(screen.queryByText(i18n.t('spaceRightsLastAdmin'), { selector: 'p' })).toBeNull()
    await userEvent.click(button)
    expect(await screen.findByRole('alert')).toHaveTextContent(i18n.t('errors.space_last_admin'))
  })

  it('dit qu’aucun compte ne porte cette adresse', async () => {
    mockApi({
      'GET /api/spaces/s1/me': ADMIN_ME,
      'GET /api/spaces/s1/rights': { status: 200, body: { rights: [] } },
      'POST /api/spaces/s1/rights': { status: 404, body: { error: 'user_not_found' } },
    })
    const user = userEvent.setup()
    renderSection()
    await screen.findByText('Aucun droit accordé sur cet espace.')
    await user.type(screen.getByLabelText('Adresse de la personne'), 'personne@x.org')
    await user.click(screen.getByRole('button', { name: 'Accorder' }))
    expect(await screen.findByRole('alert')).toHaveTextContent(i18n.t('errors.user_not_found'))
  })
})
