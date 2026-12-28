import { render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { MemoryRouter, Route, Routes } from 'react-router'
import { afterEach, beforeAll, beforeEach, describe, expect, it, vi } from 'vitest'
import i18n from '../i18n'
import { api } from '../apiClient'
import { SourcesPage } from './SourcesPage'

// Ticket 7ed258bb : une source peut citer une connexion personnelle de son espace. Seul son
// propriétaire la choisit ; tout le monde collecte la source ; seuls le propriétaire et les
// administrateurs la modifient. Des paramètres changés hors d'Ossie la bloquent.

vi.mock('../workspace', () => ({
  useWorkspace: () => ({ spaceId: 's1', branchId: 'b1', spaces: [{ id: 's1', name: 'TEST' }], branches: [{ id: 'b1', name: 'main' }] }),
}))

const GIT = {
  slug: 'librairie', label: 'Librairie', type: 'git', ok: true,
  connection: { slug: 'alice-gh', label: 'GitHub d’Alice', kind: 'forge', forge: 'github', personal: true, owner_id: 'u-alice', owner_label: 'Alice' },
  parameters: { repository: 'acme/librairie', branch: 'main', parsing_profile: 'p1' },
  triage_count: 0, classification: [], connection_problem: null, edit_locked: false,
}

function connections(personalForges: unknown[], forges: unknown[] = []) {
  return vi.spyOn(api, 'listSpaceConnections').mockResolvedValue({
    can_manage: false, forges, databases: [], apis: [], personal: { forges: personalForges, databases: [] },
  } as never)
}

function renderPage() {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  render(
    <QueryClientProvider client={client}>
      <MemoryRouter initialEntries={['/sources']}>
        <Routes>
          <Route path="/sources" element={<SourcesPage />} />
        </Routes>
      </MemoryRouter>
    </QueryClientProvider>,
  )
}

function listing(source: unknown) {
  vi.spyOn(api, 'listSources').mockResolvedValue({ sources: [source] } as never)
}

async function openEdit(label: string) {
  const row = (await screen.findByText(label)).closest('tr') as HTMLElement
  await userEvent.click(within(row).getByRole('button', { name: 'Modifier' }))
  return screen.findByRole('dialog')
}

beforeAll(async () => {
  await i18n.changeLanguage('fr')
})
afterEach(() => vi.restoreAllMocks())
beforeEach(() => {
  vi.spyOn(api, 'session').mockResolvedValue({ bootstrap_required: false, authenticated: true, user: null, capabilities: [] })
  vi.spyOn(api, 'mySpaceCapabilities').mockResolvedValue({
    capabilities: ['sources:read', 'sources:declare', 'sources:collect', 'curation:rules'],
  })
  vi.spyOn(api, 'getKindRights').mockResolvedValue({ defaults: { asset: ['create', 'update', 'delete', 'review', 'rules'] }, kinds: {} })
  vi.spyOn(api, 'listSchemes').mockResolvedValue({ schemes: [] } as never)
  vi.spyOn(api, 'getCurationRules').mockResolvedValue({ rules: [] } as never)
  vi.spyOn(api, 'listCodePlugins').mockResolvedValue({ plugins: [] })
  vi.spyOn(api, 'listParsingProfiles').mockResolvedValue({ profiles: [{ slug: 'p1', label: 'Profil 1', parsers: ['x'] }] })
})

describe('SourcesPage — connexion personnelle citée par une source (7ed258bb)', () => {
  it('la ligne dit « personnelle · propriétaire » sous le type, « Valide » et « Collecter » restent', async () => {
    listing(GIT)
    connections([])
    renderPage()
    const row = (await screen.findByText('Librairie')).closest('tr') as HTMLElement
    expect(within(row).getByText('personnelle · Alice')).toBeInTheDocument()
    expect(within(row).queryByText(/GitHub d’Alice|alice-gh/)).toBeNull()
    expect(within(row).getByText('Valide')).toBeInTheDocument()
    expect(within(row).getByRole('link', { name: 'Collecter' })).toHaveAttribute('href', '/sources/librairie')
    expect(within(row).getByRole('button', { name: 'Modifier' })).toBeInTheDocument()
  })

  it('le propriétaire voit sa connexion proposée, marquée personnelle, et la parcourt', async () => {
    listing(GIT)
    connections(
      [{ id: 'p1', slug: 'alice-gh', label: 'GitHub d’Alice', identity: 'alice', personal: true, forge: 'github' }],
      [{ id: 'f1', slug: 'gh-espace', label: 'GitHub de l’espace', identity: 'robot' }],
    )
    const repos = vi.spyOn(api, 'listSpaceForgeRepositories').mockResolvedValue({ repositories: [], total: 0 })
    vi.spyOn(api, 'listSpaceForgeBranches').mockResolvedValue({ branches: ['main'], default: 'main' })
    renderPage()
    const dialog = await openEdit('Librairie')
    const select = within(dialog).getByLabelText('Connexion')
    await waitFor(() => expect(select).toHaveValue('p1'))
    expect(within(select).getByRole('option', { name: 'GitHub d’Alice · alice · personnelle' })).toBeInTheDocument()
    expect(within(select).getByRole('option', { name: 'GitHub de l’espace · robot' })).toBeInTheDocument()
    await waitFor(() => expect(repos).toHaveBeenCalledWith('s1', 'p1'))
  })

  it('un administrateur garde la connexion d’une autre personne sans la parcourir', async () => {
    listing(GIT)
    connections([], [{ id: 'f1', slug: 'gh-espace', label: 'GitHub de l’espace', identity: 'robot' }])
    const repos = vi.spyOn(api, 'listSpaceForgeRepositories').mockResolvedValue({ repositories: [], total: 0 })
    const branches = vi.spyOn(api, 'listSpaceForgeBranches').mockResolvedValue({ branches: [], default: '' })
    const update = vi.spyOn(api, 'updateSource').mockResolvedValue(GIT as never)
    renderPage()
    const dialog = await openEdit('Librairie')
    const select = within(dialog).getByLabelText('Connexion')
    await waitFor(() => expect(select).toHaveValue('cited'))
    expect(within(select).getByRole('option', { name: 'GitHub d’Alice · Alice · personnelle' })).toBeInTheDocument()
    expect(within(dialog).queryByText(/n’est pas une connexion de cet espace/)).not.toBeInTheDocument()
    const save = within(dialog).getByRole('button', { name: 'Enregistrer' })
    await waitFor(() => expect(save).toBeEnabled())
    await userEvent.click(save)
    await waitFor(() => expect(update).toHaveBeenCalled())
    expect(update.mock.calls[0][3]).toMatchObject({
      connection: 'alice-gh',
      parameters: { repository: 'acme/librairie', branch: 'main' },
    })
    expect(repos).not.toHaveBeenCalled()
    expect(branches).not.toHaveBeenCalled()
  })

  it('une autre personne : « Lecture seule », ni « Modifier » ni « Supprimer », « Collecter » gardé', async () => {
    listing({ ...GIT, edit_locked: true })
    connections([])
    renderPage()
    const row = (await screen.findByText('Librairie')).closest('tr') as HTMLElement
    const note = within(row).getByText('Lecture seule')
    expect(note).toHaveAttribute(
      'title',
      'Cette source utilise la connexion personnelle de Alice ; seuls Alice et les administrateurs la modifient.',
    )
    expect(within(row).queryByRole('button', { name: 'Modifier' })).toBeNull()
    expect(within(row).queryByRole('button', { name: 'Supprimer' })).toBeNull()
    expect(within(row).getByRole('link', { name: 'Collecter' })).toBeInTheDocument()
  })

  it('paramètres changés hors d’Ossie : le motif à la place de « Valide », sans « Collecter »', async () => {
    listing({ ...GIT, connection_problem: 'source_connection_print_mismatch' })
    connections([])
    renderPage()
    const row = (await screen.findByText('Librairie')).closest('tr') as HTMLElement
    const motif = within(row).getByText(
      'Les paramètres de cette source ont changé hors d’Ossie ; Alice ou un administrateur doit les valider.',
    )
    expect(motif).toHaveClass('text-danger')
    expect(within(row).queryByText('Valide')).toBeNull()
    expect(within(row).queryByRole('link', { name: 'Collecter' })).toBeNull()
    expect(within(row).getByRole('button', { name: 'Modifier' })).toBeInTheDocument()
  })

  it('le propriétaire n’a plus de droit sur l’espace : le motif, sans « Collecter »', async () => {
    listing({ ...GIT, connection_problem: 'source_connection_owner_lost_rights' })
    connections([])
    renderPage()
    const row = (await screen.findByText('Librairie')).closest('tr') as HTMLElement
    expect(within(row).getByText(/alice-gh/)).toHaveClass('text-danger')
    expect(within(row).queryByText('Valide')).toBeNull()
    expect(within(row).queryByRole('link', { name: 'Collecter' })).toBeNull()
  })

  it('base SQL : un administrateur peut remplacer la connexion personnelle par une de l’espace', async () => {
    const db = {
      slug: 'stock', label: 'Stock', type: 'postgres', ok: true,
      connection: { slug: 'pg-alice', label: 'PG d’Alice', kind: 'db', engine: 'postgres', personal: true, owner_label: 'Alice' },
      parameters: { database: 'boutique' }, triage_count: 0, classification: [],
    }
    listing(db)
    vi.spyOn(api, 'listSpaceConnections').mockResolvedValue({
      can_manage: true, forges: [], apis: [],
      databases: [{ id: 'd1', slug: 'pg-espace', label: 'PG de l’espace', engine: 'postgres' }],
      personal: { forges: [], databases: [] },
    } as never)
    vi.spyOn(api, 'listRelationProfiles').mockResolvedValue({ profiles: [] })
    const schemas = vi.spyOn(api, 'listSpaceDbSchemas').mockResolvedValue({ schemas: [] })
    const update = vi.spyOn(api, 'updateSource').mockResolvedValue(db as never)
    renderPage()
    const dialog = await openEdit('Stock')
    const select = within(dialog).getByLabelText('Connexion')
    await waitFor(() => expect(select).toHaveValue('cited'))
    expect(select).toBeEnabled()
    await userEvent.selectOptions(select, 'd1')
    const save = within(dialog).getByRole('button', { name: 'Enregistrer' })
    await waitFor(() => expect(save).toBeEnabled())
    await userEvent.click(save)
    await waitFor(() => expect(update).toHaveBeenCalled())
    expect(update.mock.calls[0][3]).toMatchObject({ connection: 'pg-espace', parameters: { database: 'boutique' } })
    // La connexion d'Alice n'a jamais servi à lire les schémas.
    expect(schemas.mock.calls.every((call) => call[1] !== 'cited')).toBe(true)
  })
})

describe('SourcesPage — où créer la connexion qui manque (afb659c1)', () => {
  const session = (capabilities: string[]) =>
    vi.spyOn(api, 'session').mockResolvedValue({ bootstrap_required: false, authenticated: true, user: null, capabilities })

  it('espace sans connexion utilisable : la liste vide renvoie vers les deux endroits', async () => {
    session(['spaces:read', 'connections:read'])
    listing(GIT)
    connections([])
    renderPage()
    await userEvent.click(await screen.findByRole('button', { name: /Déclarer une source/ }))
    await userEvent.click(screen.getByRole('button', { name: /Git/ }))
    const dialog = await screen.findByRole('dialog')
    expect(within(dialog).getByText('Aucune forge utilisable dans cet espace.')).toBeInTheDocument()
    expect(await within(dialog).findByRole('link', { name: 'Connexion de l’espace (réglages de l’espace)' })).toHaveAttribute('href', '/spaces/s1')
    expect(within(dialog).getByRole('link', { name: 'Connexion personnelle (Forges et connexions)' })).toHaveAttribute('href', '/forges')
  })

  it('sans le droit d’ouvrir ces pages : les deux endroits sont nommés, sans lien', async () => {
    listing(GIT)
    connections([])
    renderPage()
    await userEvent.click(await screen.findByRole('button', { name: /Déclarer une source/ }))
    await userEvent.click(screen.getByRole('button', { name: /Git/ }))
    const dialog = await screen.findByRole('dialog')
    expect(within(dialog).getByText('Connexion de l’espace (réglages de l’espace)')).toBeInTheDocument()
    expect(within(dialog).getByText('Connexion personnelle (Forges et connexions)')).toBeInTheDocument()
    expect(within(dialog).queryByRole('link')).toBeNull()
  })

  it('connexion citée inutilisable : le message dit aussi où créer celle qui manque', async () => {
    session(['spaces:read', 'connections:read'])
    listing({ ...GIT, connection: { slug: 'ailleurs', kind: 'missing' }, connection_problem: 'source_connection_not_in_space' })
    connections([], [{ id: 'f1', slug: 'gh-espace', label: 'GitHub de l’espace', identity: 'robot' }])
    vi.spyOn(api, 'listSpaceForgeRepositories').mockResolvedValue({ repositories: [], total: 0 })
    renderPage()
    const dialog = await openEdit('Librairie')
    const note = (await within(dialog).findByText(/« ailleurs », qui n’est pas une connexion de cet espace/)).closest('[role="status"]') as HTMLElement
    expect(note).toHaveTextContent('Choisissez une connexion de l’espace ou l’une de vos connexions personnelles.')
    expect(await within(note).findByRole('link', { name: 'Connexion de l’espace (réglages de l’espace)' })).toBeInTheDocument()
    expect(within(note).getByRole('link', { name: 'Connexion personnelle (Forges et connexions)' })).toBeInTheDocument()
  })
})
