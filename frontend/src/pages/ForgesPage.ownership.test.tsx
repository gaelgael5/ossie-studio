import { render, screen, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { MemoryRouter } from 'react-router'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import i18n from '../i18n'
import { ForgesPage } from './ForgesPage'
import { stubSessionFetch } from '../sessionStub'

// Ticket afb659c1 : la page « Forges et connexions » montre les connexions personnelles,
// leur espace, et où déclarer celles que partage une équipe.

const forge = (over: Record<string, unknown>) => ({
  id: 'f1', label: 'Forge de Léa', slug: 'forge-lea', forge: 'gitlab', url: 'https://gitlab.example.org',
  identity: 'lea', last_status: 'valid', last_error_code: null, last_checked_at: null, secret_slug: 's',
  secret_label: 'Jeton', secret_used_by_others: 0, owner: 'me', space_id: 's1', space_name: 'Librairie',
  needs_space: false, ...over,
})
const db = (over: Record<string, unknown>) => ({
  id: 'd1', label: 'Stock de Léa', slug: 'stock-lea', engine: 'postgres', target: '192.0.2.10:5432/stock',
  identity: 'lea', server_version: '16', last_status: 'valid', last_error_code: null, last_checked_at: null,
  secret_slug: 'p', secret_label: 'Mot de passe', secret_used_by_others: 0, owner: 'me', space_id: 's2',
  space_name: 'Boutique', needs_space: false, ...over,
})
const OTHER = { owner: 'person', owner_id: 'u-max', owner_label: 'Max' }
const SPACES = [
  { id: 's1', name: 'Librairie', my_rights: ['spaces:admin'] },
  { id: 's2', name: 'Boutique', my_rights: [] },
]

function setup(connections: unknown[], databases: unknown[], extra: Record<string, unknown> = {}) {
  const replies: Record<string, unknown> = {
    ...extra,
    '/api/connections': { connections },
    '/api/connections/forges': { forges: [] },
    '/api/db-connections': { connections: databases },
    '/api/db-connections/engines': { engines: [] },
    '/api/spaces': { spaces: SPACES },
  }
  const fetched = vi.fn((path: string) =>
    Promise.resolve({ ok: true, status: 200, text: () => Promise.resolve(JSON.stringify(replies[path] ?? {})) }),
  )
  stubSessionFetch('fetch', fetched)
  render(
    <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
      <MemoryRouter>
        <ForgesPage />
      </MemoryRouter>
    </QueryClientProvider>,
  )
  return fetched
}

const INTRO = /Ce sont vos connexions personnelles : chacune sert dans vos sources de son espace/
const rowOf = async (label: string) => (await screen.findByText(label)).closest('tr') as HTMLElement

beforeEach(async () => {
  await i18n.changeLanguage('fr')
})
afterEach(() => vi.unstubAllGlobals())

describe('ForgesPage : connexions personnelles', () => {
  it('le texte dit à qui elles sont, avec un lien vers les réglages des seuls espaces administrés', async () => {
    setup([forge({})], [db({})])
    expect(await screen.findByText(INTRO)).toHaveTextContent(
      'Les connexions partagées par l’équipe d’un espace, les connexions de l’espace, se déclarent dans les réglages de cet espace.',
    )
    expect(await screen.findByRole('link', { name: 'Librairie' })).toHaveAttribute('href', '/spaces/s1')
    expect(screen.queryByRole('link', { name: 'Boutique' })).toBeNull()
  })

  it('sans aucune connexion : le même texte, et le même lien', async () => {
    setup([], [])
    expect(await screen.findByText(INTRO)).toBeInTheDocument()
    expect(await screen.findByRole('link', { name: 'Librairie' })).toBeInTheDocument()
  })

  it('chaque connexion montre son espace ; celle sans espace est à rattacher', async () => {
    setup([forge({}), forge({ id: 'f2', label: 'Ancienne forge', space_id: null, space_name: '', needs_space: true })], [db({})])
    expect(within(await rowOf('Forge de Léa')).getByText('Librairie')).toBeInTheDocument()
    expect(within(await rowOf('Stock de Léa')).getByText('Boutique')).toBeInTheDocument()
    const old = await rowOf('Ancienne forge')
    expect(within(old).getByText('à rattacher à un espace')).toBeInTheDocument()
    expect(within(old).getByRole('button', { name: 'Rattacher à un espace' })).toBeInTheDocument()
  })

  it('sans connexion d’une autre personne : aucun filtre', async () => {
    setup([forge({})], [db({})])
    await rowOf('Stock de Léa')
    expect(screen.queryByLabelText('Propriétaire')).toBeNull()
  })

  it('administrateur global : propriétaire montré, filtre par propriétaire et par espace', async () => {
    setup(
      [forge({}), forge({ id: 'f2', label: 'Forge de Max', ...OTHER, space_id: 's2', space_name: 'Boutique' })],
      [db({}), db({ id: 'd2', label: 'Stock de Max', ...OTHER, space_id: null, space_name: '', needs_space: true })],
    )
    expect(within(await rowOf('Forge de Max')).getByText('Max')).toBeInTheDocument()
    await rowOf('Stock de Max')
    const owner = screen.getByLabelText('Propriétaire')
    const space = screen.getByLabelText('Espace')

    await userEvent.selectOptions(owner, 'u-max')
    expect(screen.queryByText('Forge de Léa')).toBeNull()
    expect(screen.queryByText('Stock de Léa')).toBeNull()
    expect(screen.getByText('Forge de Max')).toBeInTheDocument()

    await userEvent.selectOptions(space, 's2')
    expect(screen.getByText('Forge de Max')).toBeInTheDocument()
    expect(screen.queryByText('Stock de Max')).toBeNull()
    expect(screen.getByText('Aucune connexion ne correspond au filtre.')).toBeInTheDocument()

    await userEvent.selectOptions(owner, '')
    expect(screen.getByText('Stock de Léa')).toBeInTheDocument()
    expect(screen.queryByText('Forge de Léa')).toBeNull()

    await userEvent.selectOptions(space, within(space).getByRole('option', { name: 'à rattacher à un espace' }))
    expect(screen.getByText('Stock de Max')).toBeInTheDocument()
    expect(screen.queryByText('Stock de Léa')).toBeNull()
  })

  // Ticket 2d020bda : l'administrateur global gère la connexion d'une autre personne mais ne
  // s'en sert pas (ticket 88bc0595) ; le serveur lui refuse donc la liste des dépôts. Le
  // panneau ne la demande pas et n'affiche aucun nombre, plutôt que « 0 dépôt » qui ferait
  // croire que le jeton ne lit rien.
  it('administrateur global : la forge d’une autre personne ne montre ni dépôts ni nombre', async () => {
    const fetched = setup([forge({ id: 'f2', label: 'Forge de Max', ...OTHER })], [])
    await userEvent.click(await rowOf('Forge de Max'))
    expect(await screen.findByRole('heading', { name: 'Forge de Max' })).toBeInTheDocument()
    expect(screen.queryByText(/Dépôts lisibles/)).toBeNull()
    expect(screen.queryByLabelText('Filtrer les dépôts…')).toBeNull()
    expect(fetched.mock.calls.some(([path]) => String(path).includes('/repositories'))).toBe(false)
  })

  it('propriétaire : sa forge montre ses dépôts et leur nombre', async () => {
    const fetched = setup([forge({})], [], {
      '/api/connections/f1/repositories': { repositories: [{ full_name: 'acme/livres' }], total: 1 },
    })
    await userEvent.click(await rowOf('Forge de Léa'))
    expect(await screen.findByText('Dépôts lisibles : 1')).toBeInTheDocument()
    expect(screen.getByText('acme/livres')).toBeInTheDocument()
    expect(fetched.mock.calls.some(([path]) => String(path).includes('/repositories'))).toBe(true)
  })
})
