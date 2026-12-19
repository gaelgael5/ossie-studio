import { render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { MemoryRouter, Route, Routes } from 'react-router-dom'
import { afterEach, beforeAll, beforeEach, describe, expect, it, vi } from 'vitest'
import i18n from '../i18n'
import { api } from '../apiClient'
import type { SourceOwnedContract } from '../apiClient'
import { SourcesPage } from './SourcesPage'

// Propriétaire d'une source changé : proposer la mise à jour des contrats exposés depuis elle
// (ticket a7e882d1). Exemples inventés : la source « Boutique » d'une boutique en ligne passe
// du composant « Boutique en ligne » (APP-01) à « Caisse » (APP-02) ; « Entrepôt » (APP-03) est
// un autre propriétaire posé à la main sur le contrat AVIS.

vi.mock('../workspace', () => ({
  useWorkspace: () => ({ spaceId: 's1', branchId: 'b1', spaces: [{ id: 's1', name: 'TEST' }], branches: [{ id: 'b1', name: 'main' }] }),
}))

const X = 'application/APP-01'
const Y = 'application/APP-02'
const Z = 'application/APP-03'

const GIT = {
  slug: 'boutique', label: 'Boutique', type: 'git', ok: true, owner: X,
  connection: { slug: 'gh', label: 'GitHub', kind: 'forge', forge: 'github' },
  parameters: { repository: 'acme/boutique', branch: 'main', parsing_profile: 'p1' },
  triage_count: 0, classification: [],
}

const CONTRACTS: SourceOwnedContract[] = [
  { key: 'AVIS', name: 'Avis', owner: Z, checked: false },
  { key: 'COMMANDES', name: 'Commandes', owner: null, checked: true },
  { key: 'PANIERS', name: 'Paniers', owner: X, checked: true },
]

const object = (key: string, name: string) => ({
  key, type: 'application', ref: `application/${key}`, type_title: 'Application', archimate: '', name, excerpt: '',
  properties: [], relations: 0, is_relation: false, source: null, target: null, path: '', dates: null, state: null,
})

let caps: string[] = []

beforeAll(async () => {
  await i18n.changeLanguage('fr')
})
afterEach(() => vi.restoreAllMocks())
beforeEach(() => {
  caps = ['sources:read', 'sources:declare', 'cartographie:read', 'contrats:read', 'contrats:write']
  vi.spyOn(api, 'session').mockResolvedValue({ bootstrap_required: false, authenticated: true, user: null, capabilities: [] })
  vi.spyOn(api, 'mySpaceCapabilities').mockImplementation(async () => ({ capabilities: caps }))
  vi.spyOn(api, 'getKindRights').mockResolvedValue({ defaults: { asset: [] }, kinds: {} })
})

function setup(contracts: SourceOwnedContract[] = CONTRACTS) {
  vi.spyOn(api, 'listSources').mockResolvedValue({ sources: [GIT] } as never)
  vi.spyOn(api, 'listSchemes').mockResolvedValue({ schemes: [] } as never)
  vi.spyOn(api, 'getCurationRules').mockResolvedValue({ rules: [] } as never)
  vi.spyOn(api, 'listCodePlugins').mockResolvedValue({ plugins: [] })
  vi.spyOn(api, 'listParsingProfiles').mockResolvedValue({ profiles: [{ slug: 'p1', label: 'Profil 1', parsers: ['x'] }] })
  // Les forges de l'espace de la source (ticket d6c0e8f2).
  vi.spyOn(api, 'listSpaceConnections').mockResolvedValue({
    can_manage: false,
    forges: [{ id: 'f1', slug: 'gh', label: 'GitHub', identity: 'moi' }],
    databases: [],
  } as never)
  vi.spyOn(api, 'listSpaceForgeRepositories').mockResolvedValue({ repositories: [], total: 0 })
  vi.spyOn(api, 'listSpaceForgeBranches').mockResolvedValue({ branches: ['main'], default: 'main' })
  vi.spyOn(api, 'listNamingPresets').mockResolvedValue({ presets: [] })
  vi.spyOn(api, 'listCartoObjects').mockResolvedValue({
    readonly: false,
    objects: [object('APP-01', 'Boutique en ligne'), object('APP-02', 'Caisse'), object('APP-03', 'Entrepôt')],
  } as never)
  vi.spyOn(api, 'listCartoTypes').mockResolvedValue({
    readonly: false,
    types: [{ slug: 'application', title: 'Application', source_owner: true }],
  } as never)
  render(
    <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
      <MemoryRouter initialEntries={['/sources']}>
        <Routes>
          <Route path="/sources" element={<SourcesPage />} />
        </Routes>
      </MemoryRouter>
    </QueryClientProvider>,
  )
  return {
    update: vi.spyOn(api, 'updateSource').mockResolvedValue(GIT as never),
    list: vi.spyOn(api, 'listSourceOwnedContracts').mockResolvedValue({ contracts }),
    apply: vi.spyOn(api, 'saveSourceOwnedContracts').mockResolvedValue({ contracts: [], revision: 'r2' }),
  }
}

async function openEdit() {
  await screen.findByText('Boutique')
  await userEvent.click(screen.getByRole('button', { name: 'Modifier' }))
  return screen.findByRole('dialog')
}

async function chooseCaisse(dialog: HTMLElement) {
  await userEvent.click(await within(dialog).findByRole('button', { name: 'Changer' }))
  // Le groupe du propriétaire en place s'ouvre déplié : un clic le replierait.
  if (!within(dialog).queryByRole('option', { name: 'APP-02 — Caisse' })) {
    await userEvent.click(within(dialog).getByRole('button', { name: /Application/ }))
  }
  await userEvent.click(within(dialog).getByRole('option', { name: 'APP-02 — Caisse' }))
}

const box = (dialog: HTMLElement, key: string) =>
  within(dialog).getByRole('checkbox', { name: `Mettre à jour le contrat ${key}` })

const saveButton = (dialog: HTMLElement) => within(dialog).getByRole('button', { name: 'Enregistrer' })

describe('SourcesPage — propriétaire changé, contrats exposés (a7e882d1)', () => {
  it('liste les contrats, coche ancien propriétaire ou aucun, écrit la source puis les cochés', async () => {
    const { update, list, apply } = setup()
    const dialog = await openEdit()
    await chooseCaisse(dialog)
    await userEvent.click(saveButton(dialog))
    await waitFor(() => expect(list).toHaveBeenCalledWith('s1', 'b1', 'boutique', X))
    // Rien n'est écrit avant que la personne confirme.
    expect(update).not.toHaveBeenCalled()
    expect(await within(dialog).findByText(/nouveau propriétaire \(Application — Caisse\)/)).toBeInTheDocument()
    expect(box(dialog, 'PANIERS')).toBeChecked()
    expect(box(dialog, 'COMMANDES')).toBeChecked()
    expect(box(dialog, 'AVIS')).not.toBeChecked()
    expect(within(dialog).getByText('Application — Entrepôt')).toBeInTheDocument()
    await userEvent.click(saveButton(dialog))
    await waitFor(() => expect(apply).toHaveBeenCalled())
    expect(update.mock.calls[0][3].owner).toBe(Y)
    expect(apply).toHaveBeenCalledWith('s1', 'b1', 'boutique', Y, ['COMMANDES', 'PANIERS'])
    expect(update.mock.invocationCallOrder[0]).toBeLessThan(apply.mock.invocationCallOrder[0])
    await waitFor(() => expect(screen.queryByRole('dialog')).not.toBeInTheDocument())
  })

  it('une case changée à la main est respectée ; retirer le propriétaire le retire des cochés', async () => {
    const { apply } = setup()
    const dialog = await openEdit()
    await userEvent.click(within(dialog).getByRole('button', { name: 'Retirer le propriétaire' }))
    await userEvent.click(saveButton(dialog))
    expect(await within(dialog).findByText(/La source n’a plus de propriétaire/)).toBeInTheDocument()
    await userEvent.click(box(dialog, 'PANIERS'))
    await userEvent.click(box(dialog, 'AVIS'))
    await userEvent.click(saveButton(dialog))
    await waitFor(() => expect(apply).toHaveBeenCalledWith('s1', 'b1', 'boutique', '', ['COMMANDES', 'AVIS']))
  })

  it('aucun contrat concerné : enregistrement direct', async () => {
    const { update, apply } = setup([])
    const dialog = await openEdit()
    await chooseCaisse(dialog)
    await userEvent.click(saveButton(dialog))
    await waitFor(() => expect(update).toHaveBeenCalled())
    expect(apply).not.toHaveBeenCalled()
    await waitFor(() => expect(screen.queryByRole('dialog')).not.toBeInTheDocument())
  })

  it('propriétaire inchangé : la liste ne s’ouvre pas', async () => {
    const { update, list } = setup()
    const dialog = await openEdit()
    await userEvent.click(saveButton(dialog))
    await waitFor(() => expect(update).toHaveBeenCalled())
    expect(list).not.toHaveBeenCalled()
  })

  it('sans droit de modifier les contrats : la source seule, et un message le dit', async () => {
    caps = ['sources:read', 'sources:declare', 'cartographie:read', 'contrats:read']
    const { update, list, apply } = setup()
    const dialog = await openEdit()
    await chooseCaisse(dialog)
    expect(within(dialog).getByText(/garderont leur propriétaire/)).toBeInTheDocument()
    await userEvent.click(saveButton(dialog))
    await waitFor(() => expect(update).toHaveBeenCalled())
    expect(list).not.toHaveBeenCalled()
    expect(apply).not.toHaveBeenCalled()
  })

  it('un contrat refusé : rapporté par contrat, la source reste enregistrée', async () => {
    const { update, apply } = setup()
    apply.mockResolvedValue({
      contracts: [
        { key: 'COMMANDES', owner: Y, updated: true },
        { key: 'PANIERS', error: 'contract_owner_unknown', detail: Y },
      ],
      revision: 'r2',
    })
    const dialog = await openEdit()
    await chooseCaisse(dialog)
    await userEvent.click(saveButton(dialog))
    await userEvent.click(await within(dialog).findByRole('button', { name: 'Enregistrer' }))
    expect(await within(dialog).findByText(/La source est enregistrée/)).toBeInTheDocument()
    expect(within(dialog).getByText(/Contrat PANIERS : Aucun objet « application\/APP-02 »/)).toBeInTheDocument()
    expect(update).toHaveBeenCalledTimes(1)
    await userEvent.click(within(dialog).getByRole('button', { name: 'Fermer' }))
    await waitFor(() => expect(screen.queryByRole('dialog')).not.toBeInTheDocument())
  })
})
