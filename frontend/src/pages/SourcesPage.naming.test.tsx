import { render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { MemoryRouter, Route, Routes } from 'react-router-dom'
import { afterEach, beforeAll, beforeEach, describe, expect, it, vi } from 'vitest'
import i18n from '../i18n'
import { api } from '../apiClient'
import type { ContractNamingPreview } from '../apiClient'
import { ApiRequestError } from '../errors'
import { SourcesPage } from './SourcesPage'

// Onglet « Nommage des contrats » de la fenêtre d'une source Git (ticket 02db8d37).
// Exemples inventés : une boutique en ligne.

vi.mock('../workspace', () => ({
  useWorkspace: () => ({ spaceId: 's1', branchId: 'b1', spaces: [{ id: 's1', name: 'TEST' }], branches: [{ id: 'b1', name: 'main' }] }),
}))

const GIT = {
  slug: 'boutique', label: 'Boutique', type: 'git', ok: true,
  connection: { slug: 'gh', label: 'GitHub', kind: 'forge', forge: 'github' },
  parameters: { repository: 'acme/boutique', branch: 'main', parsing_profile: 'p1' },
  triage_count: 0, classification: [],
}

const PREVIEW: ContractNamingPreview = {
  contracts: [
    { path: 'a.code.openapi.yaml', exposure_path: 'a.code.openapi.yaml', title: 'AvisController', origin: 'code', name: 'AVIS', key: 'AVIS', by_rule: true, duplicate: true },
    { path: 'b.code.openapi.yaml', exposure_path: 'b.code.openapi.yaml', title: 'AvisApiController', origin: 'code', name: 'AVIS', key: 'AVIS', by_rule: true, duplicate: true },
    { path: 'c.code.openapi.yaml', exposure_path: 'c.code.openapi.yaml', title: 'Controller', origin: 'code', name: 'CTR C', key: 'C-CODE-OPENAPI', by_rule: false, duplicate: false },
  ],
  duplicates: 1,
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
})

function setup(source: unknown) {
  vi.spyOn(api, 'listSources').mockResolvedValue({ sources: [source] } as never)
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
  return vi.spyOn(api, 'updateSource').mockResolvedValue(source as never)
}

async function openNaming() {
  await screen.findByText('Boutique')
  await userEvent.click(screen.getByRole('button', { name: 'Modifier' }))
  const dialog = await screen.findByRole('dialog')
  await userEvent.click(within(dialog).getByRole('tab', { name: 'Nommage des contrats' }))
  return dialog
}

describe('SourcesPage — onglet « Nommage des contrats » (02db8d37)', () => {
  it('les champs de la source restent dans le premier onglet', async () => {
    setup(GIT)
    await screen.findByText('Boutique')
    await userEvent.click(screen.getByRole('button', { name: 'Modifier' }))
    const dialog = await screen.findByRole('dialog')
    expect(within(dialog).getByRole('tab', { name: 'Source' })).toHaveAttribute('aria-selected', 'true')
    expect(within(dialog).getByLabelText('Répertoires à parcourir')).toBeVisible()
    expect(within(dialog).queryByLabelText('Gabarit du nom')).not.toBeInTheDocument()
  })

  it('aperçu par le serveur, doublons signalés, règle écrite dans le manifeste et enregistrée', async () => {
    const update = setup(GIT)
    const preview = vi.spyOn(api, 'previewContractNaming').mockResolvedValue(PREVIEW)
    const dialog = await openNaming()
    // Ticket 1ffc4aab : une règle changée ne renomme aucun contrat, l'onglet le dit.
    expect(within(dialog).getByText(/ne renomme aucun contrat existant/)).toBeInTheDocument()
    await userEvent.type(within(dialog).getByLabelText('Gabarit du nom'), 'BOUTIQUE {{titre}')
    await userEvent.type(within(dialog).getByLabelText('Mots à retirer'), 'ApiController, Controller')
    await waitFor(() =>
      expect(preview).toHaveBeenLastCalledWith('s1', 'b1', 'boutique', {
        label: 'Boutique',
        contract_naming: { template: 'BOUTIQUE {titre}', remove_words: ['ApiController', 'Controller'] },
      }),
    )
    const table = await within(dialog).findByRole('table', { name: 'Aperçu sur les contrats collectés' })
    expect(within(table).getAllByText('en double')).toHaveLength(2)
    expect(within(table).getByText('proposition actuelle')).toBeInTheDocument()
    expect(within(dialog).getByRole('status')).toHaveTextContent('1 clé est donnée à plusieurs fichiers')
    // Le manifeste affiché montre la règle.
    expect(within(dialog).getByText(/contract_naming:/)).toHaveTextContent('template: BOUTIQUE {titre}')

    await userEvent.click(within(dialog).getByRole('button', { name: 'Enregistrer' }))
    await waitFor(() => expect(update).toHaveBeenCalled())
    expect(update.mock.calls[0][3].contract_naming).toEqual({
      template: 'BOUTIQUE {titre}',
      remove_words: ['ApiController', 'Controller'],
    })
  })

  it('règle en place relue ; gabarit vidé : la règle est retirée', async () => {
    const update = setup({ ...GIT, contract_naming: { template: '{titre}', remove_words: ['Web'] } })
    vi.spyOn(api, 'previewContractNaming').mockResolvedValue({ contracts: [], duplicates: 0 })
    const dialog = await openNaming()
    const template = within(dialog).getByLabelText('Gabarit du nom')
    expect(template).toHaveValue('{titre}')
    expect(within(dialog).getByLabelText('Mots à retirer')).toHaveValue('Web')
    expect(await within(dialog).findByText('Aucun contrat collecté pour cette source.')).toBeInTheDocument()
    await userEvent.clear(template)
    expect(within(dialog).queryByText(/contract_naming:/)).not.toBeInTheDocument()
    await userEvent.click(within(dialog).getByRole('button', { name: 'Enregistrer' }))
    await waitFor(() => expect(update).toHaveBeenCalled())
    expect(update.mock.calls[0][3].contract_naming).toEqual({ template: '', remove_words: ['Web'] })
  })

  it('variable inconnue : le refus du serveur se lit dans l’onglet', async () => {
    setup(GIT)
    vi.spyOn(api, 'previewContractNaming').mockRejectedValue(
      new ApiRequestError({ error: 'contract_naming_template_invalid', error_args: { variable: '{inconnu}' } }, 400),
    )
    const dialog = await openNaming()
    await userEvent.type(within(dialog).getByLabelText('Gabarit du nom'), '{{inconnu}')
    expect(await within(dialog).findByText(/« \{inconnu\} » n’est pas une variable connue/)).toBeInTheDocument()
  })
})
