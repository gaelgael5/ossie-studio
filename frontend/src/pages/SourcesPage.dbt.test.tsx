import { render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { MemoryRouter, Route, Routes } from 'react-router'
import { afterEach, beforeAll, beforeEach, describe, expect, it, vi } from 'vitest'
import i18n from '../i18n'
import { api } from '../apiClient'
import { SourcesPage } from './SourcesPage'

// Source « environnement dbt Cloud » (ticket 8871061f) : un compte dbt de l'espace, un
// environnement de déploiement choisi dans la liste que rend la connexion.

vi.mock('../workspace', () => ({
  useWorkspace: () => ({ spaceId: 's1', branchId: 'b1', spaces: [{ id: 's1', name: 'TEST' }], branches: [{ id: 'b1', name: 'main' }] }),
}))

const DBT = {
  slug: 'dbt-prod', label: 'dbt Production', type: 'dbt-cloud', ok: true,
  connection: { slug: 'acme-dbt', label: 'Acme dbt', kind: 'db', engine: 'dbt-cloud' },
  parameters: { environment_id: '102' }, triage_count: 0, classification: [],
}
const CONNECTIONS = {
  can_manage: false,
  forges: [],
  databases: [
    { id: 'c1', slug: 'pg', label: 'Entrepôt', engine: 'postgres' },
    { id: 'c3', slug: 'acme-dbt', label: 'Acme dbt', engine: 'dbt-cloud' },
  ],
}
const ENVIRONMENTS = {
  environments: [
    { id: '102', name: 'Production', project_id: '11', project_name: 'Librairie', deployment_type: 'production' },
    { id: '201', name: 'Recette', project_id: '11', project_name: 'Librairie', deployment_type: 'staging' },
  ],
}

function renderPage() {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  return render(
    <QueryClientProvider client={client}>
      <MemoryRouter initialEntries={['/sources']}>
        <Routes>
          <Route path="/sources" element={<SourcesPage />} />
          <Route path="/sources/:slug" element={<output>page de la source</output>} />
        </Routes>
      </MemoryRouter>
    </QueryClientProvider>,
  )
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

describe('SourcesPage — source dbt Cloud (8871061f)', () => {
  it('déclare un environnement choisi dans la liste du compte', async () => {
    vi.spyOn(api, 'listSources').mockResolvedValue({ sources: [] } as never)
    vi.spyOn(api, 'listSpaceConnections').mockResolvedValue(CONNECTIONS as never)
    vi.spyOn(api, 'getCurationRules').mockResolvedValue({ rules: [] } as never)
    const envs = vi.spyOn(api, 'listSpaceDbtEnvironments').mockResolvedValue(ENVIRONMENTS as never)
    const declare = vi.spyOn(api, 'declareSource').mockResolvedValue(DBT as never)
    renderPage()
    await userEvent.click(await screen.findByRole('button', { name: /Déclarer une source/ }))
    await userEvent.click(screen.getByRole('button', { name: 'Environnement dbt Cloud' }))
    const dialog = await screen.findByRole('dialog', { name: 'Nouvelle source — environnement dbt Cloud' })
    expect(within(dialog).getByText(/aucun job n’est lancé/)).toBeInTheDocument()
    await userEvent.type(within(dialog).getByLabelText('Libellé'), 'dbt Production')
    // Seuls les comptes dbt Cloud sont proposés.
    const select = within(dialog).getByLabelText('Connexion')
    await waitFor(() => expect(within(select).getByRole('option', { name: 'Acme dbt' })).toBeInTheDocument())
    expect(within(select).queryByRole('option', { name: /Entrepôt/ })).not.toBeInTheDocument()
    const submit = within(dialog).getByRole('button', { name: 'Déclarer' })
    await userEvent.selectOptions(select, 'c3')
    expect(envs).toHaveBeenCalledWith('s1', 'c3')
    const env = within(dialog).getByLabelText('Environnement de déploiement')
    await waitFor(() =>
      expect(within(env).getByRole('option', { name: 'Librairie › Production (production)' })).toBeInTheDocument(),
    )
    expect(submit).toBeDisabled()
    await userEvent.selectOptions(env, '102')
    await waitFor(() => expect(submit).toBeEnabled())
    await userEvent.click(submit)
    await waitFor(() => expect(declare).toHaveBeenCalled())
    expect(declare.mock.calls[0][2]).toEqual({
      slug: 'dbt-production',
      label: 'dbt Production',
      type: 'dbt-cloud',
      connection: 'acme-dbt',
      parameters: { environment_id: '102' },
    })
  })

  it('la liste dit l’environnement ; une source SQL ne propose pas le compte dbt', async () => {
    vi.spyOn(api, 'listSources').mockResolvedValue({ sources: [DBT] } as never)
    vi.spyOn(api, 'listSchemes').mockResolvedValue({ schemes: [] } as never)
    vi.spyOn(api, 'listSpaceConnections').mockResolvedValue(CONNECTIONS as never)
    vi.spyOn(api, 'getCurationRules').mockResolvedValue({ rules: [] } as never)
    renderPage()
    await screen.findByText('dbt Production')
    expect(screen.getByText('environnement 102 · tous les nœuds')).toBeInTheDocument()
    await userEvent.click(screen.getByRole('button', { name: /Déclarer une source/ }))
    await userEvent.click(screen.getByRole('button', { name: /Base de données/ }))
    const dialog = await screen.findByRole('dialog')
    const select = within(dialog).getByLabelText('Connexion')
    await waitFor(() => expect(within(select).getByRole('option', { name: /Entrepôt/ })).toBeInTheDocument())
    expect(within(select).queryByRole('option', { name: /Acme dbt/ })).not.toBeInTheDocument()
  })
})
