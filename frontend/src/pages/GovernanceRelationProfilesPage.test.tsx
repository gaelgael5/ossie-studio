import { render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { MemoryRouter } from 'react-router'
import { afterEach, beforeAll, beforeEach, describe, expect, it, vi } from 'vitest'
import i18n from '../i18n'
import { api, setCurrentWorkspace } from '../apiClient'
import { GovernanceRelationProfilesPage } from './GovernanceRelationProfilesPage'
import { ELSEWHERE, renderUnderDataRouter } from './leaveGuardTesting'

vi.mock('../workspace', () => ({ useWorkspace: () => ({ spaceId: 's1', branchId: 'b1' }) }))
vi.mock('../hooks', () => ({ useSession: () => ({ data: { authenticated: true, capabilities: ['governance:read', 'governance:write'] } }) }))

const DV = {
  id: 'ossie-datavault',
  path: '',
  errors: [],
  builtin: true,
  profile: { id: 'ossie-datavault', name: 'Data Vault 2.0', rules: [{ column: '(?P<nom>[A-Za-z0-9_]+?)_HK', table: '{nom}_HUB', target_column: '{nom}_HK' }] },
}

beforeAll(async () => {
  await i18n.changeLanguage('fr')
})
// Écrire demande `governance:write` dans l'espace regardé (ticket 86c29891).
beforeEach(() => {
  vi.spyOn(api, 'mySpaceCapabilities').mockResolvedValue({ capabilities: ['governance:read', 'governance:write'] })
})
afterEach(() => {
  vi.restoreAllMocks()
  vi.unstubAllGlobals()
})

function renderPage() {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  render(
    <QueryClientProvider client={client}>
      <MemoryRouter>
        <GovernanceRelationProfilesPage />
      </MemoryRouter>
    </QueryClientProvider>,
  )
}

describe('GovernanceRelationProfilesPage (b5f333b4)', () => {
  it('liste le profil fourni, crée un profil avec aperçu sur une source SQL', async () => {
    vi.spyOn(api, 'listRelationProfiles').mockResolvedValue({ profiles: [DV] })
    vi.spyOn(api, 'listSources').mockResolvedValue({
      sources: [{ slug: 'dwh', label: 'Datavault', type: 'snowflake', ok: true }],
    } as never)
    const preview = vi.spyOn(api, 'previewRelationProfile').mockResolvedValue({
      relations: 3,
      examples: [{ file: 'f', title: 'SAT_CUSTOMER', field: 'CUSTOMER_HK', target: 'VAULT.CUSTOMER_HUB', column: 'CUSTOMER_HK', profile: 'Étoile' }],
      unresolved: 1,
      unresolved_examples: [{ file: 'g', title: 'SAT_FOO', field: 'FOO_HK', wanted: 'FOO_HUB', reason: 'not_found' }],
    })
    const save = vi.spyOn(api, 'saveRelationProfile').mockResolvedValue(DV as never)
    const user = userEvent.setup()
    renderPage()
    expect(await screen.findByText('Data Vault 2.0')).toBeInTheDocument()
    expect(screen.getByText('fourni par Ossie')).toBeInTheDocument()
    // Le profil fourni non modifié n'a rien à supprimer.
    expect(screen.queryByRole('button', { name: 'Supprimer' })).not.toBeInTheDocument()
    await user.click(screen.getByRole('button', { name: '+ Nouveau profil' }))
    await user.type(screen.getByLabelText('Nom'), 'Étoile')
    expect(screen.getByLabelText('Identifiant (nom du fichier)')).toHaveValue('etoile')
    await user.click(screen.getByRole('button', { name: 'Aperçu' }))
    expect(await screen.findByText('3 relation(s) trouvée(s) ; 1 colonne(s) reconnue(s) sans cible.')).toBeInTheDocument()
    expect(screen.getByText('SAT_CUSTOMER.CUSTOMER_HK → VAULT.CUSTOMER_HUB.CUSTOMER_HK')).toBeInTheDocument()
    expect(screen.getByText(/SAT_FOO.FOO_HK → FOO_HUB : table introuvable/)).toBeInTheDocument()
    expect(preview).toHaveBeenCalledWith('s1', 'b1', 'dwh', expect.objectContaining({ name: 'Étoile' }))
    await user.click(screen.getByRole('button', { name: 'Enregistrer' }))
    await waitFor(() => expect(save).toHaveBeenCalled())
    expect(save.mock.calls[0][0]).toBe('etoile')
    expect(save.mock.calls[0][1].rules[0]).toEqual({ column: '(?<nom>[A-Z0-9_]+)_ID', table: 'DIM_{nom}', target_column: 'ID' })
  })

  it('ligne cliquable : le profil fourni se modifie sous son identifiant (1bce7eb9)', async () => {
    vi.spyOn(api, 'listRelationProfiles').mockResolvedValue({ profiles: [DV] })
    vi.spyOn(api, 'listSources').mockResolvedValue({ sources: [] } as never)
    const save = vi.spyOn(api, 'saveRelationProfile').mockResolvedValue(DV as never)
    const user = userEvent.setup()
    renderPage()
    await user.click(await screen.findByRole('row', { name: 'Ouvrir le profil Data Vault 2.0' }))
    expect(screen.getByLabelText('Nom')).toHaveValue('Data Vault 2.0')
    expect(screen.getByLabelText('Identifiant (nom du fichier)')).toBeDisabled()
    expect(screen.getByText(/l’enregistrer crée la version de cet espace/)).toBeInTheDocument()
    await user.clear(screen.getByLabelText('Nom'))
    await user.type(screen.getByLabelText('Nom'), 'Data Vault maison')
    await user.click(screen.getByRole('button', { name: 'Enregistrer' }))
    await waitFor(() => expect(save).toHaveBeenCalled())
    expect(save.mock.calls[0][0]).toBe('ossie-datavault')
    expect(save.mock.calls[0][1].name).toBe('Data Vault maison')
  })

  it('profil fourni modifié : « Rétablir l’original » supprime la version de l’espace', async () => {
    const custom = { ...DV, path: 'governance/relation-profiles/ossie-datavault.yaml', customized: true }
    vi.spyOn(api, 'listRelationProfiles').mockResolvedValue({ profiles: [custom] })
    vi.spyOn(api, 'listSources').mockResolvedValue({ sources: [] } as never)
    const remove = vi.spyOn(api, 'deleteRelationProfile').mockResolvedValue(undefined as never)
    const user = userEvent.setup()
    renderPage()
    expect(await screen.findByText('modifié')).toBeInTheDocument()
    await user.click(screen.getByRole('button', { name: 'Rétablir l’original' }))
    // Le bouton de la ligne n'ouvre pas l'édition.
    expect(screen.queryByRole('dialog')).not.toBeInTheDocument()
    await user.click(screen.getByRole('button', { name: 'Confirmer : rétablir l’original' }))
    await waitFor(() => expect(remove).toHaveBeenCalledWith('ossie-datavault'))
  })

  it('créer envoie le drapeau de création, modifier ne l’envoie pas (d86cb6ef)', async () => {
    vi.spyOn(api, 'listRelationProfiles').mockResolvedValue({ profiles: [DV] })
    vi.spyOn(api, 'listSources').mockResolvedValue({ sources: [] } as never)
    const save = vi.spyOn(api, 'saveRelationProfile').mockResolvedValue(DV as never)
    // Ticket aa63e0f2 : l'écriture relit aussi le compteur du brouillon de l'en-tête.
    const invalidated = vi.spyOn(QueryClient.prototype, 'invalidateQueries')
    const user = userEvent.setup()
    renderPage()
    await user.click(await screen.findByRole('button', { name: '+ Nouveau profil' }))
    await user.type(screen.getByLabelText('Nom'), 'Étoile')
    await user.click(screen.getByRole('button', { name: 'Enregistrer' }))
    await waitFor(() => expect(save).toHaveBeenCalledTimes(1))
    await waitFor(() => expect(invalidated).toHaveBeenCalledWith({ queryKey: ['draft'] }))
    expect(invalidated).toHaveBeenCalledWith({ queryKey: ['draftChanges'] })
    expect(save.mock.calls[0]).toEqual(['etoile', expect.objectContaining({ name: 'Étoile' }), { create: true }])
    // Personnaliser le profil fourni depuis sa ligne reste une modification (1bce7eb9).
    await user.click(await screen.findByRole('row', { name: 'Ouvrir le profil Data Vault 2.0' }))
    await user.click(screen.getByRole('button', { name: 'Enregistrer' }))
    await waitFor(() => expect(save).toHaveBeenCalledTimes(2))
    expect(save.mock.calls[1]).toEqual([
      'ossie-datavault',
      expect.objectContaining({ name: 'Data Vault 2.0' }),
      { create: false },
    ])
  })

  it('créer sous l’identifiant du profil fourni : refus qui nomme l’identifiant, formulaire et saisie gardés (d86cb6ef)', async () => {
    setCurrentWorkspace('s1', 'b1')
    vi.spyOn(api, 'listRelationProfiles').mockResolvedValue({ profiles: [DV] })
    vi.spyOn(api, 'listSources').mockResolvedValue({ sources: [] } as never)
    // Le serveur refuse d'y CRÉER un profil : l'identifiant est celui du profil fourni.
    const refused = { error: 'relation_profile_id_taken', error_args: { profile_id: 'ossie-datavault' } }
    const fetchMock = vi.fn<(path: string, init?: RequestInit) => Promise<unknown>>(() =>
      Promise.resolve({ ok: false, status: 409, text: () => Promise.resolve(JSON.stringify(refused)) }),
    )
    vi.stubGlobal('fetch', fetchMock)
    const user = userEvent.setup()
    renderPage()
    await user.click(await screen.findByRole('button', { name: '+ Nouveau profil' }))
    await user.type(screen.getByLabelText('Nom'), 'Ossie datavault')
    expect(screen.getByLabelText('Identifiant (nom du fichier)')).toHaveValue('ossie-datavault')
    await user.click(screen.getByRole('button', { name: 'Enregistrer' }))
    expect(
      await screen.findByText(/Un profil de relations porte déjà l'identifiant « ossie-datavault »/),
    ).toBeInTheDocument()
    const put = fetchMock.mock.calls.find(([, init]) => init?.method === 'PUT')!
    expect(put[0]).toBe('/api/spaces/s1/branches/b1/governance/relation-profiles/ossie-datavault?create=true')
    expect(screen.queryByText('Profil enregistré dans le brouillon.')).not.toBeInTheDocument()
    expect(screen.getByRole('dialog')).toBeInTheDocument()
    expect(screen.getByLabelText('Nom')).toHaveValue('Ossie datavault')
  })
})

// Garde de sortie (ticket 2 de l'epic « Ne jamais perdre une saisie ») : le profil en cours de
// saisie retient « Annuler », l'ouverture d'un autre profil et la sortie de la page.
describe('GovernanceRelationProfilesPage — garde de sortie', () => {
  it('un profil saisi : « Annuler » et le changement de page posent la question', async () => {
    vi.spyOn(api, 'listRelationProfiles').mockResolvedValue({ profiles: [DV] })
    vi.spyOn(api, 'listSources').mockResolvedValue({ sources: [] } as never)
    const save = vi.spyOn(api, 'saveRelationProfile').mockResolvedValue(DV as never)
    const user = userEvent.setup()
    const { leave } = renderUnderDataRouter(<GovernanceRelationProfilesPage />)
    await user.click(await screen.findByRole('button', { name: '+ Nouveau profil' }))
    // Rien de saisi : « Annuler » ferme sans question.
    await user.click(screen.getByRole('button', { name: 'Annuler' }))
    expect(screen.queryByLabelText('Nom')).not.toBeInTheDocument()

    await user.click(screen.getByRole('button', { name: '+ Nouveau profil' }))
    await user.type(screen.getByLabelText('Nom'), 'Étoile')
    await user.click(screen.getByRole('button', { name: 'Annuler' }))
    let dialog = await screen.findByRole('dialog', { name: 'Modifications non enregistrées' })
    expect(dialog).toHaveTextContent('Profil de relations')
    await user.click(within(dialog).getByRole('button', { name: 'Rester' }))
    expect(screen.getByLabelText('Nom')).toHaveValue('Étoile')

    await leave()
    dialog = await screen.findByRole('dialog', { name: 'Modifications non enregistrées' })
    await user.click(within(dialog).getByRole('button', { name: 'Enregistrer et quitter' }))
    expect(await screen.findByText(ELSEWHERE)).toBeInTheDocument()
    expect(save).toHaveBeenCalledWith('etoile', expect.objectContaining({ name: 'Étoile' }), { create: true })
  })
})
