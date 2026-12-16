import { render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { MemoryRouter, Route, Routes } from 'react-router-dom'
import { afterEach, beforeAll, beforeEach, describe, expect, it, vi } from 'vitest'
import i18n from '../i18n'
import { api } from '../apiClient'
import { ApiRequestError } from '../errors'
import { SourcesPage } from './SourcesPage'

vi.mock('../workspace', () => ({
  useWorkspace: () => ({ spaceId: 's1', branchId: 'b1', spaces: [{ id: 's1', name: 'TEST' }], branches: [{ id: 'b1', name: 'main' }] }),
}))

const SF = {
  slug: 'dv', label: 'Datavault', type: 'snowflake', ok: true,
  connection: { slug: 'sf', label: 'SF', kind: 'db', engine: 'snowflake' },
  parameters: { database: 'DB_SHOP_DEV' }, triage_count: 0, classification: [],
}

beforeAll(async () => {
  await i18n.changeLanguage('fr')
})
afterEach(() => vi.restoreAllMocks())
// Déclarer, modifier, collecter et régler le tri : droits de l'espace regardé (ticket 86c29891).
beforeEach(() => {
  vi.spyOn(api, 'session').mockResolvedValue({ bootstrap_required: false, authenticated: true, user: null, capabilities: [] })
  vi.spyOn(api, 'mySpaceCapabilities').mockResolvedValue({
    capabilities: ['sources:read', 'sources:declare', 'sources:collect', 'curation:rules'],
  })
  vi.spyOn(api, 'getKindRights').mockResolvedValue({ defaults: { asset: ['create', 'update', 'delete', 'review', 'rules'] }, kinds: {} })
})

describe('SourcesPage — modifier une source base (0d85e746)', () => {
  it('« Enregistrer et collecter » enregistre, collecte et ouvre la source', async () => {
    vi.spyOn(api, 'listSources').mockResolvedValue({ sources: [SF] } as never)
    vi.spyOn(api, 'listSchemes').mockResolvedValue({ schemes: [] } as never)
    vi.spyOn(api, 'listDbConnections').mockResolvedValue({
      connections: [{ id: 'c1', slug: 'sf', label: 'SF', engine: 'snowflake' }],
    } as never)
    vi.spyOn(api, 'listDbSchemas').mockResolvedValue({ schemas: [] })
    vi.spyOn(api, 'getCurationRules').mockResolvedValue({ rules: [] } as never)
    vi.spyOn(api, 'listRelationProfiles').mockResolvedValue({
      profiles: [{ id: 'ossie-datavault', path: '', errors: [], builtin: true, profile: { id: 'ossie-datavault', name: 'Data Vault 2.0', rules: [] } }],
    })
    const update = vi.spyOn(api, 'updateSource').mockResolvedValue(SF as never)
    const collect = vi.spyOn(api, 'collectSource').mockResolvedValue({} as never)
    const client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
    render(
      <QueryClientProvider client={client}>
        <MemoryRouter initialEntries={['/sources']}>
          <Routes>
            <Route path="/sources" element={<SourcesPage />} />
            <Route path="/sources/:slug" element={<output>page de la source</output>} />
          </Routes>
        </MemoryRouter>
      </QueryClientProvider>,
    )
    await screen.findByText('Datavault')
    // La ligne d'une source base a maintenant son lien « Collecter ».
    expect(screen.getByRole('link', { name: 'Collecter' })).toHaveAttribute('href', '/sources/dv')
    await userEvent.click(screen.getByRole('button', { name: 'Modifier' }))
    const dialog = await screen.findByRole('dialog')
    expect(within(dialog).queryByRole('button', { name: 'Déclarer' })).not.toBeInTheDocument()
    const both = within(dialog).getByRole('button', { name: 'Enregistrer et collecter' })
    await waitFor(() => expect(both).toBeEnabled())
    // Profils de relations choisis dans la popup (b5f333b4).
    await userEvent.click(within(dialog).getByRole('checkbox', { name: 'Data Vault 2.0' }))
    await userEvent.click(both)
    await waitFor(() => expect(collect).toHaveBeenCalledWith('s1', 'b1', 'dv', false))
    expect(update.mock.calls[0][3].parameters).toMatchObject({ relation_profiles: ['ossie-datavault'] })
    expect(update).toHaveBeenCalled()
    expect(await screen.findByText('page de la source')).toBeInTheDocument()
  })
})

// Ticket 2539ed94 : la connexion d'une source peut appartenir à un collègue qui ne la
// partage pas ; elle n'est alors pas dans la liste des connexions que je vois. La source
// la garde (le serveur l'accepte : `kept`), et je peux enregistrer mes autres changements.
describe('SourcesPage — modifier une source dont la connexion n’est pas visible (2539ed94)', () => {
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
  function common(source: unknown) {
    vi.spyOn(api, 'listSources').mockResolvedValue({ sources: [source] } as never)
    vi.spyOn(api, 'listSchemes').mockResolvedValue({ schemes: [] } as never)
    vi.spyOn(api, 'getCurationRules').mockResolvedValue({ rules: [] } as never)
    vi.spyOn(api, 'listRelationProfiles').mockResolvedValue({ profiles: [] })
    vi.spyOn(api, 'listDbSchemas').mockResolvedValue({ schemas: [] })
    vi.spyOn(api, 'listCodePlugins').mockResolvedValue({ plugins: [] })
    vi.spyOn(api, 'listParsingProfiles').mockResolvedValue({ profiles: [{ slug: 'p1', label: 'Profil 1', parsers: ['x'] }] })
  }
  async function openEdit(label: string) {
    await screen.findByText(label)
    await userEvent.click(screen.getByRole('button', { name: 'Modifier' }))
    return screen.findByRole('dialog')
  }

  it('base SQL : la connexion gardée s’affiche, « Enregistrer » est actif et le PUT renvoie son slug', async () => {
    common({ ...SF, connection: { slug: 'crm-db', label: 'CRM d’Alice', kind: 'db', engine: 'snowflake' } })
    // Je ne vois qu'une autre connexion : pas celle de la source.
    vi.spyOn(api, 'listDbConnections').mockResolvedValue({
      connections: [{ id: 'c9', slug: 'mine', label: 'La mienne', engine: 'snowflake' }],
    } as never)
    const update = vi.spyOn(api, 'updateSource').mockResolvedValue(SF as never)
    const invalidated = vi.spyOn(QueryClient.prototype, 'invalidateQueries')
    renderPage()
    const dialog = await openEdit('Datavault')
    expect(await within(dialog).findByText(/CRM d’Alice/)).toBeInTheDocument()
    const save = within(dialog).getByRole('button', { name: 'Enregistrer' })
    await waitFor(() => expect(save).toBeEnabled())
    await userEvent.click(save)
    await waitFor(() => expect(update).toHaveBeenCalled())
    expect(update.mock.calls[0][3]).toMatchObject({ connection: 'crm-db', parameters: { database: 'DB_SHOP_DEV' } })
    // Ticket aa63e0f2 : le manifeste est écrit dans le brouillon, son compteur est relu.
    await waitFor(() => expect(invalidated).toHaveBeenCalledWith({ queryKey: ['draft'] }))
    expect(invalidated).toHaveBeenCalledWith({ queryKey: ['draftChanges'] })
  })

  it('org Salesforce : même chose', async () => {
    const org = {
      slug: 'org-acme', label: 'Org Acme', type: 'salesforce', ok: true,
      connection: { slug: 'acme', label: 'Acme d’Alice', kind: 'db', engine: 'salesforce' },
      parameters: {}, triage_count: 0, classification: [],
    }
    common(org)
    vi.spyOn(api, 'listDbConnections').mockResolvedValue({ connections: [] } as never)
    const update = vi.spyOn(api, 'updateSource').mockResolvedValue(org as never)
    renderPage()
    const dialog = await openEdit('Org Acme')
    expect(await within(dialog).findByText(/Acme d’Alice/)).toBeInTheDocument()
    const save = within(dialog).getByRole('button', { name: 'Enregistrer' })
    await waitFor(() => expect(save).toBeEnabled())
    await userEvent.click(save)
    await waitFor(() => expect(update).toHaveBeenCalled())
    expect(update.mock.calls[0][3]).toMatchObject({ connection: 'acme' })
  })

  it('Git : dépôt et branche de la source gardés sans rien choisir ; choisir une de mes connexions les fait rechoisir', async () => {
    const git = {
      slug: 'app', label: 'Application', type: 'git', ok: true,
      connection: { slug: 'gh-alice', label: 'GitHub d’Alice', kind: 'forge', forge: 'github' },
      parameters: { repository: 'acme/app', branch: 'main', parsing_profile: 'p1' },
      triage_count: 0, classification: [],
    }
    common(git)
    vi.spyOn(api, 'listConnections').mockResolvedValue({
      connections: [{ id: 'f1', slug: 'gh-bob', label: 'GitHub de Bob', identity: 'bob' }],
    } as never)
    vi.spyOn(api, 'listConnectionRepositories').mockResolvedValue({ repositories: [] } as never)
    const update = vi.spyOn(api, 'updateSource').mockResolvedValue(git as never)
    renderPage()
    const dialog = await openEdit('Application')
    const select = within(dialog).getByLabelText('Connexion')
    await waitFor(() => expect(within(select).getByRole('option', { name: /GitHub d’Alice/ })).toBeInTheDocument())
    const save = within(dialog).getByRole('button', { name: 'Enregistrer' })
    await waitFor(() => expect(save).toBeEnabled())
    await userEvent.click(save)
    await waitFor(() => expect(update).toHaveBeenCalled())
    expect(update.mock.calls[0][3]).toMatchObject({
      connection: 'gh-alice',
      parameters: { repository: 'acme/app', branch: 'main', parsing_profile: 'p1' },
    })
    // Une de mes connexions : comportement d'avant, dépôt et branche à rechoisir.
    await userEvent.selectOptions(select, 'f1')
    expect(save).toBeDisabled()
  })

  it('connexion introuvable : le refus du serveur s’affiche dans la fenêtre', async () => {
    common({ ...SF, connection: { slug: 'gone', kind: 'missing' } })
    vi.spyOn(api, 'listDbConnections').mockResolvedValue({ connections: [] } as never)
    vi.spyOn(api, 'updateSource').mockRejectedValue(
      new ApiRequestError({ error: 'invalid_request', error_args: { fields: ['connection_invalid'] } }, 400),
    )
    renderPage()
    const dialog = await openEdit('Datavault')
    expect(await within(dialog).findByText(/Connexion introuvable/)).toBeInTheDocument()
    const save = within(dialog).getByRole('button', { name: 'Enregistrer' })
    await waitFor(() => expect(save).toBeEnabled())
    await userEvent.click(save)
    expect(await within(dialog).findByText(/Connexion inexistante ou d’un autre genre/)).toBeInTheDocument()
  })

  it('connexion visible : présélectionnée dans la liste, sans mention de connexion gardée', async () => {
    common(SF)
    vi.spyOn(api, 'listDbConnections').mockResolvedValue({
      connections: [{ id: 'c1', slug: 'sf', label: 'SF', engine: 'snowflake' }],
    } as never)
    renderPage()
    const dialog = await openEdit('Datavault')
    await waitFor(() => expect(within(dialog).getByLabelText('Connexion')).toHaveValue('c1'))
    expect(within(dialog).queryByText(/non partagée/)).not.toBeInTheDocument()
  })
})

// Ticket 590c6db9 : le code Apex d'un dépôt se relie aux objets d'une org collectée à
// part. Automatique (rien d'écrit) : l'org unique de l'espace ; sinon on la choisit ici.
describe('SourcesPage — org Salesforce d’une source Git (590c6db9)', () => {
  const GIT = {
    slug: 'app', label: 'Application', type: 'git', ok: true,
    connection: { slug: 'gh', label: 'GitHub', kind: 'forge', forge: 'github' },
    parameters: { repository: 'acme/app', branch: 'main', parsing_profile: 'p1' },
    triage_count: 0, classification: [],
  }
  const ORG = {
    slug: 'org-acme', label: 'Org Acme', type: 'salesforce', ok: true,
    connection: { slug: 'acme', label: 'Acme', kind: 'db', engine: 'salesforce' },
    parameters: {}, triage_count: 0, classification: [],
  }
  function setup(sources: unknown[]) {
    vi.spyOn(api, 'listSources').mockResolvedValue({ sources } as never)
    vi.spyOn(api, 'listSchemes').mockResolvedValue({ schemes: [] } as never)
    vi.spyOn(api, 'getCurationRules').mockResolvedValue({ rules: [] } as never)
    vi.spyOn(api, 'listCodePlugins').mockResolvedValue({ plugins: [] })
    vi.spyOn(api, 'listParsingProfiles').mockResolvedValue({ profiles: [{ slug: 'p1', label: 'Profil 1', parsers: ['x'] }] })
    vi.spyOn(api, 'listConnections').mockResolvedValue({
      connections: [{ id: 'f1', slug: 'gh', label: 'GitHub', identity: 'moi' }],
    } as never)
    vi.spyOn(api, 'listConnectionRepositories').mockResolvedValue({ repositories: [] } as never)
    vi.spyOn(api, 'listConnectionBranches').mockResolvedValue({ branches: ['main'], default: 'main' } as never)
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
    return vi.spyOn(api, 'updateSource').mockResolvedValue(GIT as never)
  }
  async function openGit() {
    await screen.findByText('Application')
    const row = screen.getByText('Application').closest('tr') as HTMLElement
    await userEvent.click(within(row).getByRole('button', { name: 'Modifier' }))
    return screen.findByRole('dialog')
  }

  it('choisir l’org l’écrit dans le manifeste ; « Automatique » n’écrit rien', async () => {
    const update = setup([GIT, ORG])
    const dialog = await openGit()
    const select = within(dialog).getByLabelText('Org Salesforce')
    expect(select).toHaveValue('')
    await userEvent.selectOptions(select, 'org-acme')
    const save = within(dialog).getByRole('button', { name: 'Enregistrer' })
    await waitFor(() => expect(save).toBeEnabled())
    await userEvent.click(save)
    await waitFor(() => expect(update).toHaveBeenCalled())
    expect(update.mock.calls[0][3].parameters).toMatchObject({ salesforce_org: 'org-acme' })
  })

  it('sans org sur la branche, le champ ne s’affiche pas et rien n’est écrit', async () => {
    const update = setup([GIT])
    const dialog = await openGit()
    expect(within(dialog).queryByLabelText('Org Salesforce')).not.toBeInTheDocument()
    const save = within(dialog).getByRole('button', { name: 'Enregistrer' })
    await waitFor(() => expect(save).toBeEnabled())
    await userEvent.click(save)
    await waitFor(() => expect(update).toHaveBeenCalled())
    expect(update.mock.calls[0][3].parameters).not.toHaveProperty('salesforce_org')
  })

  it('org déclarée puis retirée : elle reste affichée, et le refus du serveur se lit', async () => {
    setup([{ ...GIT, parameters: { ...GIT.parameters, salesforce_org: 'org-old' } }])
    vi.spyOn(api, 'updateSource').mockRejectedValue(
      new ApiRequestError(
        { error: 'invalid_request', error_args: { fields: ['salesforce_org_unknown'], org: 'org-old' } },
        400,
      ),
    )
    const dialog = await openGit()
    expect(within(dialog).getByLabelText('Org Salesforce')).toHaveValue('org-old')
    const save = within(dialog).getByRole('button', { name: 'Enregistrer' })
    await waitFor(() => expect(save).toBeEnabled())
    await userEvent.click(save)
    expect(await within(dialog).findByText(/« org-old » : aucune source de ce slug/)).toBeInTheDocument()
  })
})

describe('SourcesPage — droits de l’espace courant (ticket 86c29891)', () => {
  function renderList() {
    vi.spyOn(api, 'listSources').mockResolvedValue({ sources: [SF] } as never)
    vi.spyOn(api, 'listSchemes').mockResolvedValue({ schemes: [] } as never)
    vi.spyOn(api, 'listDbConnections').mockResolvedValue({
      connections: [{ id: 'c1', slug: 'sf', label: 'SF', engine: 'snowflake' }],
    } as never)
    vi.spyOn(api, 'listDbSchemas').mockResolvedValue({ schemas: [] })
    vi.spyOn(api, 'getCurationRules').mockResolvedValue({ rules: [] } as never)
    vi.spyOn(api, 'listRelationProfiles').mockResolvedValue({ profiles: [] })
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

  it('lecteur de l’espace (contributeur ailleurs) : ni Déclarer, ni Collecter, ni Modifier, ni Supprimer', async () => {
    vi.spyOn(api, 'session').mockResolvedValue({
      bootstrap_required: false,
      authenticated: true,
      user: null,
      capabilities: [],
      space_capabilities: ['sources:declare', 'sources:collect'],
    })
    vi.spyOn(api, 'mySpaceCapabilities').mockResolvedValue({ capabilities: ['sources:read'] })
    renderList()
    await screen.findByText('Datavault')
    await new Promise((resolve) => setTimeout(resolve, 30))
    expect(screen.queryByRole('button', { name: /Déclarer une source/ })).not.toBeInTheDocument()
    expect(screen.queryByRole('link', { name: 'Collecter' })).not.toBeInTheDocument()
    expect(screen.queryByRole('button', { name: 'Modifier' })).not.toBeInTheDocument()
    expect(screen.queryByRole('button', { name: 'Supprimer' })).not.toBeInTheDocument()
  })

  it('déclarer sans le droit `rules` des assets : la fenêtre de modification n’a pas l’éditeur des règles de tri', async () => {
    vi.spyOn(api, 'mySpaceCapabilities').mockResolvedValue({ capabilities: ['sources:read', 'sources:declare'] })
    vi.spyOn(api, 'getKindRights').mockResolvedValue({ defaults: { asset: [] }, kinds: {} })
    renderList()
    await userEvent.click(await screen.findByRole('button', { name: 'Modifier' }))
    const dialog = await screen.findByRole('dialog')
    expect(within(dialog).getByLabelText('Libellé')).toBeInTheDocument()
    expect(within(dialog).queryByText('Règles de tri')).not.toBeInTheDocument()
  })

  it('avec le droit `rules` des assets, l’éditeur des règles de tri est là', async () => {
    renderList()
    await userEvent.click(await screen.findByRole('button', { name: 'Modifier' }))
    const dialog = await screen.findByRole('dialog')
    expect(await within(dialog).findByText('Règles de tri')).toBeInTheDocument()
  })
})
