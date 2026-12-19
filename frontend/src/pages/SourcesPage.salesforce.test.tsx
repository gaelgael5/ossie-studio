import { render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { MemoryRouter, Route, Routes } from 'react-router-dom'
import { afterEach, beforeAll, beforeEach, describe, expect, it, vi } from 'vitest'
import i18n from '../i18n'
import { api } from '../apiClient'
import { SourcesPage } from './SourcesPage'

// Source « org Salesforce » (ticket 8ee7db0e) : une connexion Salesforce, deux
// réglages de quota, aucun choix d'objets (toute l'org est collectée).

vi.mock('../workspace', () => ({
  useWorkspace: () => ({ spaceId: 's1', branchId: 'b1', spaces: [{ id: 's1', name: 'TEST' }], branches: [{ id: 'b1', name: 'main' }] }),
}))

const ORG = {
  slug: 'org-acme', label: 'Org Acme', type: 'salesforce', ok: true,
  connection: { slug: 'acme', label: 'Acme', kind: 'db', engine: 'salesforce' },
  parameters: { quota_reserve_percent: 25, record_type_values: false }, triage_count: 0, classification: [],
}
// Les connexions de l'espace de la source (ticket d6c0e8f2).
const CONNECTIONS = {
  can_manage: false,
  forges: [],
  databases: [
    { id: 'c1', slug: 'pg', label: 'Entrepôt', engine: 'postgres' },
    { id: 'c2', slug: 'acme', label: 'Acme', engine: 'salesforce' },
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

describe('SourcesPage — source org Salesforce (8ee7db0e)', () => {
  it('déclare une org : connexion Salesforce seulement, réglages par défaut hors du manifeste', async () => {
    vi.spyOn(api, 'listSources').mockResolvedValue({ sources: [] } as never)
    vi.spyOn(api, 'listSpaceConnections').mockResolvedValue(CONNECTIONS as never)
    vi.spyOn(api, 'getCurationRules').mockResolvedValue({ rules: [] } as never)
    const declare = vi.spyOn(api, 'declareSource').mockResolvedValue(ORG as never)
    renderPage()
    await userEvent.click(await screen.findByRole('button', { name: /Déclarer une source/ }))
    await userEvent.click(screen.getByRole('button', { name: 'Org Salesforce' }))
    const dialog = await screen.findByRole('dialog', { name: 'Nouvelle source — org Salesforce' })
    // Ce qui est collecté est dit : tout, la structure seulement.
    expect(within(dialog).getByText(/jamais un enregistrement/)).toBeInTheDocument()
    await userEvent.type(within(dialog).getByLabelText('Libellé'), 'Org Acme')
    // Seules les connexions Salesforce sont proposées.
    const select = within(dialog).getByLabelText('Connexion')
    await waitFor(() => expect(within(select).getByRole('option', { name: 'Acme' })).toBeInTheDocument())
    expect(within(select).queryByRole('option', { name: /Entrepôt/ })).not.toBeInTheDocument()
    const submit = within(dialog).getByRole('button', { name: 'Déclarer' })
    expect(submit).toBeDisabled()
    await userEvent.selectOptions(select, 'c2')
    expect(within(dialog).getByLabelText('Réserve de quota d’API (%)')).toHaveValue(10)
    expect(within(dialog).getByRole('checkbox', { name: /valeurs de picklist/ })).toBeChecked()
    await waitFor(() => expect(submit).toBeEnabled())
    await userEvent.click(submit)
    await waitFor(() => expect(declare).toHaveBeenCalled())
    expect(declare.mock.calls[0][2]).toEqual({
      slug: 'org-acme',
      label: 'Org Acme',
      type: 'salesforce',
      connection: 'acme',
      parameters: {},
    })
  })

  it('refuse une réserve hors de 0 à 100', async () => {
    vi.spyOn(api, 'listSources').mockResolvedValue({ sources: [] } as never)
    vi.spyOn(api, 'listSpaceConnections').mockResolvedValue(CONNECTIONS as never)
    vi.spyOn(api, 'getCurationRules').mockResolvedValue({ rules: [] } as never)
    renderPage()
    await userEvent.click(await screen.findByRole('button', { name: /Déclarer une source/ }))
    await userEvent.click(screen.getByRole('button', { name: 'Org Salesforce' }))
    const dialog = await screen.findByRole('dialog')
    await userEvent.type(within(dialog).getByLabelText('Libellé'), 'Org Acme')
    const select = within(dialog).getByLabelText('Connexion')
    await waitFor(() => expect(within(select).getByRole('option', { name: 'Acme' })).toBeInTheDocument())
    await userEvent.selectOptions(select, 'c2')
    const submit = within(dialog).getByRole('button', { name: 'Déclarer' })
    await waitFor(() => expect(submit).toBeEnabled())
    const reserve = within(dialog).getByLabelText('Réserve de quota d’API (%)')
    await userEvent.clear(reserve)
    await userEvent.type(reserve, '150')
    expect(submit).toBeDisabled()
    await userEvent.clear(reserve)
    await userEvent.type(reserve, '0')
    expect(submit).toBeEnabled()
  })

  it('modifie une org : réglages repris, enregistrés, puis collecte', async () => {
    vi.spyOn(api, 'listSources').mockResolvedValue({ sources: [ORG] } as never)
    vi.spyOn(api, 'listSchemes').mockResolvedValue({ schemes: [] } as never)
    vi.spyOn(api, 'listSpaceConnections').mockResolvedValue(CONNECTIONS as never)
    vi.spyOn(api, 'getCurationRules').mockResolvedValue({ rules: [] } as never)
    const update = vi.spyOn(api, 'updateSource').mockResolvedValue(ORG as never)
    const collect = vi.spyOn(api, 'collectSource').mockResolvedValue({} as never)
    renderPage()
    await screen.findByText('Org Acme')
    // Ce qui est lu : toute l'org ; la ligne a son lien « Collecter ».
    expect(screen.getByText('tous les objets de l’org')).toBeInTheDocument()
    expect(screen.getByRole('link', { name: 'Collecter' })).toHaveAttribute('href', '/sources/org-acme')
    await userEvent.click(screen.getByRole('button', { name: 'Modifier' }))
    const dialog = await screen.findByRole('dialog', { name: 'Modifier la source — org Salesforce' })
    const reserve = within(dialog).getByLabelText('Réserve de quota d’API (%)')
    expect(reserve).toHaveValue(25)
    const values = within(dialog).getByRole('checkbox', { name: /valeurs de picklist/ })
    expect(values).not.toBeChecked()
    await userEvent.click(values)
    await userEvent.clear(reserve)
    await userEvent.type(reserve, '5')
    const both = within(dialog).getByRole('button', { name: 'Enregistrer et collecter' })
    await waitFor(() => expect(both).toBeEnabled())
    await userEvent.click(both)
    await waitFor(() => expect(collect).toHaveBeenCalledWith('s1', 'b1', 'org-acme', false))
    expect(update.mock.calls[0][3]).toMatchObject({
      label: 'Org Acme',
      connection: 'acme',
      parameters: { quota_reserve_percent: 5 },
    })
    expect(update.mock.calls[0][3].parameters).not.toHaveProperty('record_type_values')
    expect(await screen.findByText('page de la source')).toBeInTheDocument()
  })
})
