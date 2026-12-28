import { render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { MemoryRouter, Route, Routes } from 'react-router'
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

/** Les connexions de l'espace de la source : seules proposées (ticket d6c0e8f2). */
function spaceConnections(forges: unknown[], databases: unknown[]) {
  return vi.spyOn(api, 'listSpaceConnections').mockResolvedValue({ can_manage: false, forges, databases } as never)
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
    spaceConnections([], [{ id: 'c1', slug: 'sf', label: 'SF', engine: 'snowflake' }])
    vi.spyOn(api, 'listSpaceDbSchemas').mockResolvedValue({ schemas: [] })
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

// Ticket d6c0e8f2 : une source ne cite qu'une connexion de son espace. Une source qui en
// cite une autre (connexion personnelle d'avant la règle, ou poussée dans le dépôt) n'est
// plus collectée : à sa modification, l'écran le dit et fait choisir une connexion de
// l'espace ; rien ne s'enregistre avec l'autre connexion.
describe('SourcesPage — connexion qui n’est pas de l’espace (d6c0e8f2)', () => {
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
    vi.spyOn(api, 'listSpaceDbSchemas').mockResolvedValue({ schemas: [] })
    vi.spyOn(api, 'listCodePlugins').mockResolvedValue({ plugins: [] })
    vi.spyOn(api, 'listParsingProfiles').mockResolvedValue({ profiles: [{ slug: 'p1', label: 'Profil 1', parsers: ['x'] }] })
  }
  async function openEdit(label: string) {
    await screen.findByText(label)
    await userEvent.click(screen.getByRole('button', { name: 'Modifier' }))
    return screen.findByRole('dialog')
  }

  it('la liste des sources le dit sur la ligne de la source', async () => {
    common({ ...SF, connection: { slug: 'crm-db', kind: 'missing' } })
    spaceConnections([], [])
    renderPage()
    expect(await screen.findByText('« crm-db » n’est pas une connexion de l’espace')).toBeInTheDocument()
  })

  // Ticket 7fb154f5 (vérification d'intention, scénario 2) : la ligne gardait « Valide » et
  // « Collecter » alors que le serveur refuse la collecte.
  it('la source est en erreur : ni « Valide » ni « Collecter », « Modifier » et « Supprimer » gardés', async () => {
    const out = { ...SF, slug: 'copie', label: 'Copie', connection: { slug: 'crm-db', kind: 'missing' } }
    common(out)
    vi.spyOn(api, 'listSources').mockResolvedValue({ sources: [out, SF] } as never)
    spaceConnections([], [{ id: 'c1', slug: 'sf', label: 'SF', engine: 'snowflake' }])
    renderPage()
    const row = (await screen.findByText('Copie')).closest('tr') as HTMLElement
    const motif = within(row).getByText('« crm-db » n’est pas une connexion de l’espace')
    expect(motif).toHaveClass('text-danger')
    expect(within(row).queryByText('Valide')).not.toBeInTheDocument()
    expect(within(row).queryByRole('link', { name: 'Collecter' })).not.toBeInTheDocument()
    expect(within(row).getByRole('button', { name: 'Modifier' })).toBeInTheDocument()
    expect(within(row).getByRole('button', { name: 'Supprimer' })).toBeInTheDocument()
    // La source dont la connexion est de l'espace ne change pas (critère 5).
    const ok = screen.getByText('Datavault').closest('tr') as HTMLElement
    expect(within(ok).getByText('Valide')).toBeInTheDocument()
    expect(within(ok).getByRole('link', { name: 'Collecter' })).toHaveAttribute('href', '/sources/dv')
  })

  it('en lecture seule : le même état en erreur, sans aucun bouton', async () => {
    vi.spyOn(api, 'mySpaceCapabilities').mockResolvedValue({ capabilities: ['sources:read'] })
    common({ ...SF, connection: { slug: 'crm-db', kind: 'missing' } })
    spaceConnections([], [])
    renderPage()
    const row = (await screen.findByText('Datavault')).closest('tr') as HTMLElement
    expect(within(row).getByText('« crm-db » n’est pas une connexion de l’espace')).toHaveClass('text-danger')
    expect(within(row).queryByText('Valide')).not.toBeInTheDocument()
    expect(within(row).queryByRole('link', { name: 'Collecter' })).toBeNull()
    expect(within(row).queryByRole('button')).toBeNull()
  })

  it('base SQL : message, « Enregistrer » inactif tant qu’une base de l’espace n’est pas choisie', async () => {
    common({ ...SF, connection: { slug: 'crm-db', kind: 'missing' } })
    // L'espace a une base du même moteur, et une autre d'un autre moteur, non proposée.
    spaceConnections(
      [],
      [
        { id: 'c9', slug: 'entrepot', label: 'Entrepôt', engine: 'snowflake' },
        { id: 'c8', slug: 'pg', label: 'PG', engine: 'postgres' },
      ],
    )
    const update = vi.spyOn(api, 'updateSource').mockResolvedValue(SF as never)
    renderPage()
    const dialog = await openEdit('Datavault')
    expect(await within(dialog).findByText(/cite la connexion « crm-db », qui n’est pas une connexion de cet espace/)).toBeInTheDocument()
    const save = within(dialog).getByRole('button', { name: 'Enregistrer' })
    expect(save).toBeDisabled()
    const select = within(dialog).getByLabelText('Connexion')
    expect(select).toBeEnabled()
    expect(within(select).queryByRole('option', { name: /PG/ })).not.toBeInTheDocument()
    await userEvent.selectOptions(select, 'c9')
    await waitFor(() => expect(save).toBeEnabled())
    await userEvent.click(save)
    await waitFor(() => expect(update).toHaveBeenCalled())
    expect(update.mock.calls[0][3]).toMatchObject({ connection: 'entrepot', parameters: { database: 'DB_SHOP_DEV' } })
  })

  it('org Salesforce sans org dans l’espace : rien à enregistrer', async () => {
    const org = {
      slug: 'org-acme', label: 'Org Acme', type: 'salesforce', ok: true,
      connection: { slug: 'acme', kind: 'missing' },
      parameters: {}, triage_count: 0, classification: [],
    }
    common(org)
    spaceConnections([], [])
    renderPage()
    const dialog = await openEdit('Org Acme')
    expect(await within(dialog).findByText(/Aucune org Salesforce utilisable dans cet espace/)).toBeInTheDocument()
    expect(within(dialog).getByText(/cite la connexion « acme »/)).toBeInTheDocument()
    expect(within(dialog).getByRole('button', { name: 'Enregistrer' })).toBeDisabled()
  })

  it('Git : une forge de l’espace remplace l’autre connexion, dépôt et branche gardés', async () => {
    const git = {
      slug: 'app', label: 'Application', type: 'git', ok: true,
      connection: { slug: 'gh-perso', kind: 'missing' },
      parameters: { repository: 'acme/app', branch: 'main', parsing_profile: 'p1' },
      triage_count: 0, classification: [],
    }
    common(git)
    spaceConnections([{ id: 'f1', slug: 'gh-espace', label: 'GitHub de l’espace', identity: 'robot' }], [])
    const repos = vi.spyOn(api, 'listSpaceForgeRepositories').mockResolvedValue({ repositories: [], total: 0 })
    const branches = vi
      .spyOn(api, 'listSpaceForgeBranches')
      .mockResolvedValue({ branches: ['main'], default: 'main' })
    const update = vi.spyOn(api, 'updateSource').mockResolvedValue(git as never)
    renderPage()
    const dialog = await openEdit('Application')
    expect(await within(dialog).findByText(/cite la connexion « gh-perso »/)).toBeInTheDocument()
    const save = within(dialog).getByRole('button', { name: 'Enregistrer' })
    expect(save).toBeDisabled()
    await userEvent.selectOptions(within(dialog).getByLabelText('Connexion'), 'f1')
    await waitFor(() => expect(save).toBeEnabled())
    // Les dépôts et les branches sont lus avec la forge de l'espace de la source.
    expect(repos).toHaveBeenCalledWith('s1', 'f1')
    expect(branches).toHaveBeenCalledWith('s1', 'f1', 'acme/app')
    await userEvent.click(save)
    await waitFor(() => expect(update).toHaveBeenCalled())
    expect(update.mock.calls[0][3]).toMatchObject({
      connection: 'gh-espace',
      parameters: { repository: 'acme/app', branch: 'main', parsing_profile: 'p1' },
    })
  })

  it('le refus du serveur se lit dans la fenêtre', async () => {
    common(SF)
    spaceConnections([], [{ id: 'c1', slug: 'sf', label: 'SF', engine: 'snowflake' }])
    vi.spyOn(api, 'updateSource').mockRejectedValue(
      new ApiRequestError({ error: 'source_connection_not_in_space', error_args: { connection: 'sf' } }, 400),
    )
    renderPage()
    const dialog = await openEdit('Datavault')
    const save = within(dialog).getByRole('button', { name: 'Enregistrer' })
    await waitFor(() => expect(save).toBeEnabled())
    await userEvent.click(save)
    expect(
      await within(dialog).findByText(/La connexion « sf » n’est pas une connexion de cet espace/),
    ).toBeInTheDocument()
  })

  it('connexion de l’espace : présélectionnée, liste figée, aucun message', async () => {
    common(SF)
    spaceConnections([], [{ id: 'c1', slug: 'sf', label: 'SF', engine: 'snowflake' }])
    renderPage()
    const dialog = await openEdit('Datavault')
    const select = within(dialog).getByLabelText('Connexion')
    await waitFor(() => expect(select).toHaveValue('c1'))
    expect(select).toBeDisabled()
    expect(within(dialog).queryByText(/n’est pas une connexion de cet espace/)).not.toBeInTheDocument()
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
    spaceConnections([{ id: 'f1', slug: 'gh', label: 'GitHub', identity: 'moi' }], [])
    vi.spyOn(api, 'listSpaceForgeRepositories').mockResolvedValue({ repositories: [], total: 0 })
    vi.spyOn(api, 'listSpaceForgeBranches').mockResolvedValue({ branches: ['main'], default: 'main' })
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
    spaceConnections([], [{ id: 'c1', slug: 'sf', label: 'SF', engine: 'snowflake' }])
    vi.spyOn(api, 'listSpaceDbSchemas').mockResolvedValue({ schemas: [] })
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

// Ticket aba7b174 : un libellé que la base ne peut pas enregistrer est refusé à la lecture
// du manifeste ; une source déclarée ainsi avant la correction est en erreur, et la liste
// nomme le libellé comme cause (critère 4).
describe('SourcesPage — libellé que la base refuse (aba7b174)', () => {
  it('la ligne de la source nomme le libellé', async () => {
    vi.spyOn(api, 'listSources').mockResolvedValue({
      sources: [{ slug: 'livres', ok: false, error: 'label_unstorable' }],
    } as never)
    vi.spyOn(api, 'listSchemes').mockResolvedValue({ schemes: [] } as never)
    spaceConnections([], [])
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
    expect(await screen.findByText(/^Libellé refusé : il contient un caractère/)).toBeInTheDocument()
    expect(screen.queryByText('Manifeste invalide.')).not.toBeInTheDocument()
    expect(screen.queryByRole('link', { name: 'Collecter' })).not.toBeInTheDocument()
  })
})
