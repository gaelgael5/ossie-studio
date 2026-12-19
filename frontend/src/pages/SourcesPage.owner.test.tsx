import { render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { MemoryRouter, Route, Routes } from 'react-router-dom'
import { afterEach, beforeAll, beforeEach, describe, expect, it, vi } from 'vitest'
import i18n from '../i18n'
import { api } from '../apiClient'
import { SourcesPage } from './SourcesPage'

// Propriétaire d'une source (ticket 83d5fc46) : un objet de la cartographie, choisi parmi les
// types associables aux sources dans l'onglet « Source », écrit dans le manifeste. Exemples
// inventés : une boutique en ligne, son composant applicatif « Boutique en ligne ».

vi.mock('../workspace', () => ({
  useWorkspace: () => ({ spaceId: 's1', branchId: 'b1', spaces: [{ id: 's1', name: 'TEST' }], branches: [{ id: 'b1', name: 'main' }] }),
}))

const GIT = {
  slug: 'boutique', label: 'Boutique', type: 'git', ok: true,
  connection: { slug: 'gh', label: 'GitHub', kind: 'forge', forge: 'github' },
  parameters: { repository: 'acme/boutique', branch: 'main', parsing_profile: 'p1' },
  triage_count: 0, classification: [],
}

const object = (key: string, type: string, type_title: string, name: string) => ({
  key, type, ref: `${type}/${key}`, type_title, archimate: '', name, excerpt: '', properties: [], relations: 0,
  is_relation: false, source: null, target: null, path: '', dates: null, state: null,
})

let caps: string[] = []

beforeAll(async () => {
  await i18n.changeLanguage('fr')
})
afterEach(() => vi.restoreAllMocks())
beforeEach(() => {
  caps = ['sources:read', 'sources:declare', 'cartographie:read']
  vi.spyOn(api, 'session').mockResolvedValue({ bootstrap_required: false, authenticated: true, user: null, capabilities: [] })
  vi.spyOn(api, 'mySpaceCapabilities').mockImplementation(async () => ({ capabilities: caps }))
  vi.spyOn(api, 'getKindRights').mockResolvedValue({ defaults: { asset: [] }, kinds: {} })
})

function setup(source: Record<string, unknown>) {
  vi.spyOn(api, 'listSources').mockResolvedValue({ sources: [source] } as never)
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
    objects: [
      object('APP-01', 'application', 'Application', 'Boutique en ligne'),
      object('LIV-01', 'donnee', 'Donnée', 'Livre'),
    ],
  } as never)
  vi.spyOn(api, 'listCartoTypes').mockResolvedValue({
    readonly: false,
    types: [
      { slug: 'application', title: 'Application', source_owner: true },
      { slug: 'donnee', title: 'Donnée', source_owner: false },
    ],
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
  return vi.spyOn(api, 'updateSource').mockResolvedValue(source as never)
}

async function openEdit() {
  await screen.findByText('Boutique')
  await userEvent.click(screen.getByRole('button', { name: 'Modifier' }))
  return screen.findByRole('dialog')
}

const ownerGroup = (dialog: HTMLElement) => within(dialog).getByRole('group', { name: 'Propriétaire' })

async function save(dialog: HTMLElement, update: ReturnType<typeof setup>) {
  await userEvent.click(within(dialog).getByRole('button', { name: 'Enregistrer' }))
  await waitFor(() => expect(update).toHaveBeenCalled())
  return update.mock.calls[0][3].owner
}

describe('SourcesPage — propriétaire de la source (83d5fc46)', () => {
  it('choisi parmi les types associables, montré dans le manifeste, enregistré', async () => {
    const update = setup(GIT)
    const dialog = await openEdit()
    expect(ownerGroup(dialog)).toHaveTextContent('Aucun propriétaire')
    await userEvent.click(await within(dialog).findByRole('button', { name: 'Choisir un propriétaire' }))
    await userEvent.click(within(dialog).getByRole('button', { name: /Application/ }))
    // Un objet d'un type non associable n'est pas proposé.
    expect(within(dialog).queryByRole('option', { name: /LIV-01/ })).not.toBeInTheDocument()
    await userEvent.click(within(dialog).getByRole('option', { name: 'APP-01 — Boutique en ligne' }))
    expect(ownerGroup(dialog)).toHaveTextContent('Application — Boutique en ligne')
    expect(within(dialog).getByText(/owner: application\/APP-01/)).toBeInTheDocument()
    expect(await save(dialog, update)).toBe('application/APP-01')
  })

  it('retiré : la clé quitte le manifeste et une valeur vide est envoyée', async () => {
    const update = setup({ ...GIT, owner: 'application/APP-01' })
    const dialog = await openEdit()
    await waitFor(() => expect(ownerGroup(dialog)).toHaveTextContent('Application — Boutique en ligne'))
    expect(within(dialog).getByText(/owner: application\/APP-01/)).toBeInTheDocument()
    await userEvent.click(within(dialog).getByRole('button', { name: 'Retirer le propriétaire' }))
    expect(within(dialog).queryByText(/owner:/)).not.toBeInTheDocument()
    expect(await save(dialog, update)).toBe('')
  })

  it('objet disparu : signalé dans la fenêtre et sur la ligne de la source, gardé', async () => {
    const update = setup({ ...GIT, owner: 'application/APP-77', owner_problem: 'unknown' })
    expect(await screen.findByText(/propriétaire introuvable/)).toBeInTheDocument()
    const dialog = await openEdit()
    expect(await within(dialog).findByText(/Propriétaire introuvable \(application\/APP-77\)/)).toBeInTheDocument()
    expect(await save(dialog, update)).toBe('application/APP-77')
  })

  it('sans lire la cartographie : la référence seule, on peut seulement la retirer', async () => {
    caps = ['sources:read', 'sources:declare']
    setup({ ...GIT, owner: 'application/APP-01' })
    const dialog = await openEdit()
    expect(ownerGroup(dialog)).toHaveTextContent('application/APP-01')
    expect(within(dialog).queryByRole('button', { name: 'Changer' })).not.toBeInTheDocument()
    expect(within(dialog).getByRole('button', { name: 'Retirer le propriétaire' })).toBeInTheDocument()
  })
})

// Gael, 19/12/2026 : le domaine des contrats de la source, choisi parmi ceux de l'espace
// Contrats, écrit dans le manifeste ; l'exposition le présélectionne (ExposureDomain.test.tsx).
describe('SourcesPage — domaine des contrats de la source', () => {
  it('choisi dans la liste, montré dans le manifeste, enregistré', async () => {
    caps = ['sources:read', 'sources:declare', 'contrats:read']
    vi.spyOn(api, 'listContrats').mockResolvedValue({
      contracts: [],
      problems: [],
      formats: [],
      domains: [{ slug: 'ventes', label: 'Ventes', contracts: 0 }],
    } as never)
    const update = setup(GIT)
    const dialog = await openEdit()
    const field = within(dialog).getByRole('combobox', { name: 'Domaine des contrats' })
    await within(dialog).findByRole('option', { name: 'Ventes' })
    await userEvent.selectOptions(field, 'ventes')
    expect(within(dialog).getByText(/contract_domain: ventes/)).toBeInTheDocument()
    await userEvent.click(within(dialog).getByRole('button', { name: 'Enregistrer' }))
    await waitFor(() => expect(update).toHaveBeenCalled())
    expect(update.mock.calls[0][3].contract_domain).toBe('ventes')
  })
})
