import { render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { MemoryRouter, Route, Routes } from 'react-router-dom'
import { afterEach, beforeAll, beforeEach, describe, expect, it, vi } from 'vitest'
import i18n from '../i18n'
import { api } from '../apiClient'
import type { ContractNamingPreview, NamingPreset } from '../apiClient'
import { ApiRequestError } from '../errors'
import { SourcesPage } from './SourcesPage'

// Onglet « Nommage des contrats » de la fenêtre d'une source Git (ticket 02db8d37) et ses
// préréglages (ticket 369cfbd2). Exemples inventés : une boutique en ligne, une librairie.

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

const CONTROLEURS: NamingPreset = {
  slug: 'controleurs',
  path: 'sources/controleurs.naming.yaml',
  label: 'Contrôleurs',
  template: '{titre}',
  remove_words: ['ApiController', 'Controller'],
  errors: [],
  used_by: ['boutique', 'librairie'],
}

// Les préréglages que la liste de l'espace rend (un test peut la changer).
let presets: () => NamingPreset[] = () => []

beforeAll(async () => {
  await i18n.changeLanguage('fr')
})
afterEach(() => vi.restoreAllMocks())
beforeEach(() => {
  presets = () => []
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
  // Les forges de l'espace de la source (ticket d6c0e8f2).
  vi.spyOn(api, 'listSpaceConnections').mockResolvedValue({
    can_manage: false,
    forges: [{ id: 'f1', slug: 'gh', label: 'GitHub', identity: 'moi' }],
    databases: [],
  } as never)
  vi.spyOn(api, 'listSpaceForgeRepositories').mockResolvedValue({ repositories: [], total: 0 })
  vi.spyOn(api, 'listSpaceForgeBranches').mockResolvedValue({ branches: ['main'], default: 'main' })
  vi.spyOn(api, 'listNamingPresets').mockImplementation(async () => ({ presets: presets() }))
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

async function choose(dialog: HTMLElement, option: string) {
  await userEvent.selectOptions(within(dialog).getByLabelText('Règle de nommage'), option)
}

async function saveSource(dialog: HTMLElement, update: ReturnType<typeof setup>) {
  await userEvent.click(within(dialog).getByRole('button', { name: 'Enregistrer' }))
  await waitFor(() => expect(update).toHaveBeenCalled())
  return update.mock.calls[0][3].contract_naming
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
    // Sans règle : « Aucune » ; les champs n'apparaissent qu'avec une règle propre.
    expect(within(dialog).getByLabelText('Règle de nommage')).toHaveValue('none')
    expect(within(dialog).queryByLabelText('Gabarit du nom')).not.toBeInTheDocument()
    await choose(dialog, 'Règle propre à cette source')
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
    // Gael, 17/12/2026 : l'aperçu est sous les deux colonnes, sur toute la largeur de la fenêtre.
    expect(table.closest('.master-detail')).toBeNull()
    expect(within(dialog).getByRole('status')).toHaveTextContent('1 clé est donnée à plusieurs fichiers')
    // Le manifeste affiché montre la règle.
    expect(within(dialog).getByText(/contract_naming:/)).toHaveTextContent('template: BOUTIQUE {titre}')

    expect(await saveSource(dialog, update)).toEqual({
      template: 'BOUTIQUE {titre}',
      remove_words: ['ApiController', 'Controller'],
    })
  })

  it('règle en place relue ; gabarit vidé : les mots restent une règle, tout vidé : retirée', async () => {
    const update = setup({ ...GIT, contract_naming: { template: '{titre}', remove_words: ['Web'] } })
    vi.spyOn(api, 'previewContractNaming').mockResolvedValue({ contracts: [], duplicates: 0 })
    const dialog = await openNaming()
    expect(within(dialog).getByLabelText('Règle de nommage')).toHaveValue('own')
    const template = within(dialog).getByLabelText('Gabarit du nom')
    expect(template).toHaveValue('{titre}')
    const words = within(dialog).getByLabelText('Mots à retirer')
    expect(words).toHaveValue('Web')
    expect(await within(dialog).findByText('Aucun contrat collecté pour cette source.')).toBeInTheDocument()
    // Ticket d24ccd99 : des mots seuls font une règle, sans gabarit dans le manifeste.
    await userEvent.clear(template)
    const manifest = within(dialog).getByText(/contract_naming:/)
    expect(manifest).toHaveTextContent('remove_words')
    expect(manifest).not.toHaveTextContent('template')
    expect(within(dialog).getByRole('button', { name: 'Enregistrer comme préréglage' })).toBeEnabled()
    await userEvent.clear(words)
    expect(within(dialog).queryByText(/contract_naming:/)).not.toBeInTheDocument()
    expect(within(dialog).getByRole('button', { name: 'Enregistrer comme préréglage' })).toBeDisabled()
    expect(await saveSource(dialog, update)).toEqual({ template: '' })
  })

  it('mots seuls : aperçu demandé, préréglage créé sans gabarit du nom', async () => {
    const update = setup({ ...GIT, contract_naming: { remove_words: ['Controller', 'Web'] } })
    const preview = vi.spyOn(api, 'previewContractNaming').mockResolvedValue(PREVIEW)
    const created: NamingPreset = { ...CONTROLEURS, template: '', remove_words: ['Controller', 'Web'], used_by: [] }
    const save = vi.spyOn(api, 'saveNamingPreset').mockImplementation(async () => {
      presets = () => [created]
      return created
    })
    const dialog = await openNaming()
    expect(within(dialog).getByLabelText('Règle de nommage')).toHaveValue('own')
    expect(within(dialog).getByLabelText('Gabarit du nom')).toHaveValue('')
    await waitFor(() =>
      expect(preview).toHaveBeenLastCalledWith('s1', 'b1', 'boutique', {
        label: 'Boutique',
        contract_naming: { template: '', remove_words: ['Controller', 'Web'] },
      }),
    )
    await userEvent.click(within(dialog).getByRole('button', { name: 'Enregistrer comme préréglage' }))
    await userEvent.type(within(dialog).getByLabelText('Nom du préréglage'), 'Contrôleurs')
    await userEvent.click(within(dialog).getByRole('button', { name: 'Créer le préréglage' }))
    await waitFor(() =>
      expect(save).toHaveBeenCalledWith(
        's1',
        'b1',
        'controleurs',
        { label: 'Contrôleurs', template: '', remove_words: ['Controller', 'Web'] },
        true,
      ),
    )
    await waitFor(() => expect(within(dialog).getByLabelText('Règle de nommage')).toHaveValue('preset:controleurs'))
    expect(await saveSource(dialog, update)).toEqual({ preset: 'controleurs' })
  })

  it('variable inconnue : le refus du serveur se lit dans l’onglet', async () => {
    setup(GIT)
    vi.spyOn(api, 'previewContractNaming').mockRejectedValue(
      new ApiRequestError({ error: 'contract_naming_template_invalid', error_args: { variable: '{inconnu}' } }, 400),
    )
    const dialog = await openNaming()
    await choose(dialog, 'Règle propre à cette source')
    await userEvent.type(within(dialog).getByLabelText('Gabarit du nom'), '{{inconnu}')
    expect(await within(dialog).findByText(/« \{inconnu\} » n’est pas une variable connue/)).toBeInTheDocument()
  })
})

describe('SourcesPage — gabarit de clé (9b83d39f)', () => {
  it('gabarit de clé facultatif : envoyé à l’aperçu, la colonne clé suit, enregistré', async () => {
    const update = setup({ ...GIT, contract_naming: { template: '{source} {dossier:2} {titre}' } })
    const preview = vi.spyOn(api, 'previewContractNaming').mockResolvedValue({
      contracts: [
        {
          path: 'r.code.openapi.yaml',
          exposure_path: 'src/Boutique.Web/Areas/Livres/Controllers/RecommandesApiController.cs',
          title: 'RecommandesApiController',
          origin: 'code',
          name: 'BOUTIQUE LIVRES RECOMMANDES',
          key: 'LIVRES-RECOMMANDES',
          by_rule: true,
          duplicate: false,
        },
      ],
      duplicates: 0,
    })
    const dialog = await openNaming()
    const key = within(dialog).getByLabelText('Gabarit de la clé (facultatif)')
    // Vide : la clé est tirée du nom, rien n'est envoyé pour elle.
    expect(key).toHaveValue('')
    await waitFor(() =>
      expect(preview).toHaveBeenLastCalledWith('s1', 'b1', 'boutique', {
        label: 'Boutique',
        contract_naming: { template: '{source} {dossier:2} {titre}' },
      }),
    )
    await userEvent.type(key, '{{dossier:2}-{{titre}')
    await waitFor(() =>
      expect(preview).toHaveBeenLastCalledWith('s1', 'b1', 'boutique', {
        label: 'Boutique',
        contract_naming: { template: '{source} {dossier:2} {titre}', key_template: '{dossier:2}-{titre}' },
      }),
    )
    const table = await within(dialog).findByRole('table', { name: 'Aperçu sur les contrats collectés' })
    expect(within(table).getByText('BOUTIQUE LIVRES RECOMMANDES')).toBeInTheDocument()
    expect(within(table).getByText('LIVRES-RECOMMANDES')).toBeInTheDocument()
    expect(within(dialog).getByText(/contract_naming:/)).toHaveTextContent('key_template: {dossier:2}-{titre}')
    expect(await saveSource(dialog, update)).toEqual({
      template: '{source} {dossier:2} {titre}',
      key_template: '{dossier:2}-{titre}',
    })
  })

  it('préréglage avec gabarit de clé : montré en lecture, modifié, recopié au détachement', async () => {
    const keyed: NamingPreset = { ...CONTROLEURS, key_template: '{dossier:2}-{titre}' }
    presets = () => [keyed]
    const update = setup({ ...GIT, contract_naming: { preset: 'controleurs' } })
    vi.spyOn(api, 'previewContractNaming').mockResolvedValue(PREVIEW)
    const save = vi.spyOn(api, 'saveNamingPreset').mockResolvedValue(keyed)
    const dialog = await openNaming()
    const key = await within(dialog).findByLabelText('Gabarit de la clé (facultatif)')
    await waitFor(() => expect(key).toHaveValue('{dossier:2}-{titre}'))
    expect(key).toHaveAttribute('readonly')

    await userEvent.click(within(dialog).getByRole('button', { name: 'Modifier le préréglage' }))
    const edited = within(dialog).getByLabelText('Gabarit de la clé (facultatif)')
    await userEvent.clear(edited)
    await userEvent.type(edited, '{{titre}')
    await userEvent.click(within(dialog).getByRole('button', { name: 'Enregistrer le préréglage' }))
    await waitFor(() =>
      expect(save).toHaveBeenCalledWith(
        's1',
        'b1',
        'controleurs',
        {
          label: 'Contrôleurs',
          template: '{titre}',
          remove_words: ['ApiController', 'Controller'],
          key_template: '{titre}',
        },
        false,
      ),
    )

    await userEvent.click(await within(dialog).findByRole('button', { name: 'Détacher' }))
    expect(await saveSource(dialog, update)).toEqual({
      template: '{titre}',
      remove_words: ['ApiController', 'Controller'],
      key_template: '{dossier:2}-{titre}',
    })
  })
})

describe('SourcesPage — préréglages de nommage (369cfbd2)', () => {
  it('préréglage référencé : champs en lecture, sources annoncées, aperçu et référence enregistrée', async () => {
    presets = () => [CONTROLEURS]
    const update = setup({ ...GIT, contract_naming: { preset: 'controleurs' } })
    const preview = vi.spyOn(api, 'previewContractNaming').mockResolvedValue(PREVIEW)
    const dialog = await openNaming()
    await waitFor(() => expect(within(dialog).getByLabelText('Règle de nommage')).toHaveValue('preset:controleurs'))
    expect(within(dialog).getByLabelText('Gabarit du nom')).toHaveAttribute('readonly')
    expect(within(dialog).getByLabelText('Mots à retirer')).toHaveValue('ApiController, Controller')
    expect(within(dialog).getByText('Utilisé par 2 sources : boutique, librairie.')).toBeInTheDocument()
    await waitFor(() =>
      expect(preview).toHaveBeenLastCalledWith('s1', 'b1', 'boutique', {
        label: 'Boutique',
        contract_naming: { preset: 'controleurs' },
      }),
    )
    expect(within(dialog).getByText(/contract_naming:/)).toHaveTextContent('preset: controleurs')
    expect(await saveSource(dialog, update)).toEqual({ preset: 'controleurs' })
  })

  it('modifier le préréglage : enregistrable avec seulement des mots, pas sans aucun champ', async () => {
    presets = () => [CONTROLEURS]
    setup({ ...GIT, contract_naming: { preset: 'controleurs' } })
    vi.spyOn(api, 'previewContractNaming').mockResolvedValue(PREVIEW)
    const save = vi.spyOn(api, 'saveNamingPreset').mockResolvedValue(CONTROLEURS)
    const dialog = await openNaming()
    await userEvent.click(await within(dialog).findByRole('button', { name: 'Modifier le préréglage' }))
    const saveButton = within(dialog).getByRole('button', { name: 'Enregistrer le préréglage' })
    await userEvent.clear(within(dialog).getByLabelText('Gabarit du nom'))
    expect(saveButton).toBeEnabled()
    const words = within(dialog).getByLabelText('Mots à retirer')
    await userEvent.clear(words)
    expect(saveButton).toBeDisabled()
    await userEvent.type(words, 'Controller')
    await userEvent.click(saveButton)
    await waitFor(() =>
      expect(save).toHaveBeenCalledWith(
        's1',
        'b1',
        'controleurs',
        { label: 'Contrôleurs', template: '', remove_words: ['Controller'] },
        false,
      ),
    )
  })

  it('modifier le préréglage annonce les sources, prévisualise et écrit le préréglage', async () => {
    presets = () => [CONTROLEURS]
    setup({ ...GIT, contract_naming: { preset: 'controleurs' } })
    const preview = vi.spyOn(api, 'previewContractNaming').mockResolvedValue(PREVIEW)
    const save = vi.spyOn(api, 'saveNamingPreset').mockResolvedValue(CONTROLEURS)
    const dialog = await openNaming()
    await userEvent.click(await within(dialog).findByRole('button', { name: 'Modifier le préréglage' }))
    expect(within(dialog).getByText(/utilisé par 2 sources \(boutique, librairie\)/)).toBeInTheDocument()
    const words = within(dialog).getByLabelText('Mots à retirer')
    await userEvent.type(words, ', V2')
    // L'aperçu montre les valeurs en cours de saisie avant d'écrire pour toutes les sources.
    await waitFor(() =>
      expect(preview).toHaveBeenLastCalledWith('s1', 'b1', 'boutique', {
        label: 'Boutique',
        contract_naming: { template: '{titre}', remove_words: ['ApiController', 'Controller', 'V2'] },
      }),
    )
    await userEvent.click(within(dialog).getByRole('button', { name: 'Enregistrer le préréglage' }))
    await waitFor(() =>
      expect(save).toHaveBeenCalledWith(
        's1',
        'b1',
        'controleurs',
        { label: 'Contrôleurs', template: '{titre}', remove_words: ['ApiController', 'Controller', 'V2'] },
        false,
      ),
    )
  })

  it('détacher recopie les valeurs en règle propre', async () => {
    presets = () => [CONTROLEURS]
    const update = setup({ ...GIT, contract_naming: { preset: 'controleurs' } })
    vi.spyOn(api, 'previewContractNaming').mockResolvedValue(PREVIEW)
    const dialog = await openNaming()
    await userEvent.click(await within(dialog).findByRole('button', { name: 'Détacher' }))
    expect(within(dialog).getByLabelText('Règle de nommage')).toHaveValue('own')
    expect(within(dialog).getByLabelText('Gabarit du nom')).not.toHaveAttribute('readonly')
    expect(await saveSource(dialog, update)).toEqual({
      template: '{titre}',
      remove_words: ['ApiController', 'Controller'],
    })
  })

  it('enregistrer comme préréglage : le préréglage est créé et la source passe à lui', async () => {
    const update = setup({ ...GIT, contract_naming: { template: '{titre}', remove_words: ['Controller'] } })
    vi.spyOn(api, 'previewContractNaming').mockResolvedValue(PREVIEW)
    const created: NamingPreset = { ...CONTROLEURS, remove_words: ['Controller'], used_by: [] }
    const save = vi.spyOn(api, 'saveNamingPreset').mockImplementation(async () => {
      presets = () => [created]
      return created
    })
    const dialog = await openNaming()
    await userEvent.click(within(dialog).getByRole('button', { name: 'Enregistrer comme préréglage' }))
    await userEvent.type(within(dialog).getByLabelText('Nom du préréglage'), 'Contrôleurs')
    expect(within(dialog).getByLabelText('Slug du préréglage')).toHaveValue('controleurs')
    await userEvent.click(within(dialog).getByRole('button', { name: 'Créer le préréglage' }))
    await waitFor(() =>
      expect(save).toHaveBeenCalledWith(
        's1',
        'b1',
        'controleurs',
        { label: 'Contrôleurs', template: '{titre}', remove_words: ['Controller'] },
        true,
      ),
    )
    await waitFor(() => expect(within(dialog).getByLabelText('Règle de nommage')).toHaveValue('preset:controleurs'))
    expect(await saveSource(dialog, update)).toEqual({ preset: 'controleurs' })
  })

  it('supprimer un préréglage utilisé : le refus liste les sources', async () => {
    presets = () => [CONTROLEURS]
    setup({ ...GIT, contract_naming: { preset: 'controleurs' } })
    vi.spyOn(api, 'previewContractNaming').mockResolvedValue(PREVIEW)
    const remove = vi.spyOn(api, 'deleteNamingPreset').mockRejectedValue(
      new ApiRequestError(
        {
          error: 'contract_naming_preset_in_use',
          error_args: { preset: 'controleurs', sources: 'boutique, librairie', count: 2 },
        },
        409,
      ),
    )
    const dialog = await openNaming()
    await userEvent.click(await within(dialog).findByRole('button', { name: 'Supprimer le préréglage' }))
    // Confirmation avant de supprimer.
    expect(remove).not.toHaveBeenCalled()
    expect(within(dialog).getByText(/Supprimer le préréglage « Contrôleurs » \?/)).toBeInTheDocument()
    const confirm = within(dialog).getAllByRole('button', { name: 'Supprimer le préréglage' })
    await userEvent.click(confirm[0])
    expect(await within(dialog).findByText(/utilisé par 2 source\(s\) : boutique, librairie/)).toBeInTheDocument()
    expect(remove).toHaveBeenCalledWith('s1', 'b1', 'controleurs')
  })

  it('préréglage absent : signalé dans la liste et dans l’onglet', async () => {
    setup({ ...GIT, contract_naming: { preset: 'disparu' }, naming_preset_missing: true })
    vi.spyOn(api, 'previewContractNaming').mockResolvedValue({ contracts: [], duplicates: 0, preset_missing: true })
    expect(await screen.findByText(/préréglage de nommage absent/)).toBeInTheDocument()
    const dialog = await openNaming()
    expect(await within(dialog).findByRole('alert')).toHaveTextContent('Le préréglage « disparu » n’existe plus')
    expect(within(dialog).getByLabelText('Règle de nommage')).toHaveValue('preset:disparu')
  })

  it('« Aucune » retire la règle', async () => {
    const update = setup({ ...GIT, contract_naming: { template: '{titre}' } })
    vi.spyOn(api, 'previewContractNaming').mockResolvedValue(PREVIEW)
    const dialog = await openNaming()
    await choose(dialog, 'Aucune')
    expect(within(dialog).queryByLabelText('Gabarit du nom')).not.toBeInTheDocument()
    expect(await saveSource(dialog, update)).toEqual({ template: '' })
  })
})
