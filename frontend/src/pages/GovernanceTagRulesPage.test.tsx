import { render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { MemoryRouter } from 'react-router'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { setCurrentWorkspace } from '../apiClient'
import { GovernanceTagRulesPage } from './GovernanceTagRulesPage'
import { ELSEWHERE, renderUnderDataRouter } from './leaveGuardTesting'

vi.mock('../workspace', () => ({ useWorkspace: () => ({ spaceId: 's1', branchId: 'b1' }) }))

const BASE = '/api/spaces/s1/branches/b1'

const CTRL = {
  id: 'ctrl',
  path: 'governance/tag-rules/ctrl.yaml',
  errors: [],
  builtin: false,
  rule: {
    id: 'ctrl',
    name: 'Contrôleurs',
    enabled: true,
    files: ['*.cs'],
    match: 'any',
    when: { inherits: ['ControllerBase'], annotation: ['ApiController'] },
    tags: ['technique/service'],
    inherit_tags: true,
  },
}
const BROKEN = { id: 'broken', path: 'governance/tag-rules/broken.yaml', errors: ['tag_rule_files_invalid'], rule: null, builtin: false }
const PROVIDED = {
  id: 'ossie-data-contact',
  path: '',
  errors: [],
  builtin: true,
  rule: { ...CTRL.rule, id: 'ossie-data-contact', name: 'Données — contact', when: { field: ['*email*'] }, tags: ['donnees/personnelles/contact'], inherit_tags: false },
}

const HITS = {
  objects: 3,
  inherited: 2,
  examples: [{ slug: 'app', file: 'orders.schema.yaml', title: 'OrdersController', folder: 'src/Api', inherited: false }],
}

const SF_RULE = {
  id: 'sf-perso',
  path: 'governance/tag-rules/sf-perso.yaml',
  errors: [],
  builtin: false,
  rule: { ...CTRL.rule, id: 'sf-perso', name: 'Objets personnalisés', files: [], sources: ['salesforce'], when: { name: ['/.*__c$/'] }, inherit_tags: false },
}

function mockApi(
  capabilities: string[] = ['governance:read', 'governance:write', 'sources:read'],
  rules: unknown[] = [PROVIDED, CTRL, BROKEN],
) {
  const calls: { method: string; path: string; body?: string }[] = []
  vi.stubGlobal(
    'fetch',
    vi.fn((path: string, init?: RequestInit) => {
      const method = init?.method ?? 'GET'
      calls.push({ method, path, body: init?.body as string | undefined })
      let body: unknown = {}
      let status = 200
      if (path === '/api/session') body = { authenticated: true, capabilities }
      else if (path.startsWith(`${BASE}/governance/tag-rules`) && method === 'GET') body = { rules }
      else if (path.startsWith(`${BASE}/governance/tags`)) body = { tags: [{ id: 'technique/service', owner: '', description: '', links: {}, properties: {} }] }
      else if (path.startsWith(`${BASE}/raw-explorer/tag-rules/usage`)) body = { rules: { ctrl: HITS } }
      else if (path.startsWith(`${BASE}/raw-explorer/tag-rules/preview`)) body = HITS
      else if (method === 'PUT' && path.endsWith('/state')) body = { ...PROVIDED, created_tags: [] }
      else if (method === 'PUT' && path.endsWith('/governance/tag-rules/ctrl?create=true')) {
        // Ticket d86cb6ef : « ctrl » existe, le serveur refuse d'y CRÉER une règle.
        status = 409
        body = { error: 'tag_rule_id_taken', error_args: { rule_id: 'ctrl' } }
      } else if (method === 'PUT' && path.includes('/governance/tag-rules/')) {
        const sent = JSON.parse(init?.body as string)
        if (sent.files.length === 0 && !sent.sources?.length) {
          status = 400
          body = { error: 'tag_rule_invalid', error_args: { fields: ['tag_rule_files_invalid'] } }
        } else body = { ...CTRL, created_tags: ['technique/dto'] }
      }
      return Promise.resolve({
        ok: status < 400,
        status,
        text: () => Promise.resolve(JSON.stringify(body)),
        json: () => Promise.resolve(body),
      })
    }),
  )
  return calls
}

function renderPage() {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  return render(
    <QueryClientProvider client={client}>
      <MemoryRouter>
        <GovernanceTagRulesPage />
      </MemoryRouter>
    </QueryClientProvider>,
  )
}

beforeEach(() => setCurrentWorkspace('s1', 'b1'))
afterEach(() => vi.unstubAllGlobals())

describe('GovernanceTagRulesPage', () => {
  it('liste les règles avec état et décompte, détaille conditions et exemples', async () => {
    mockApi()
    const user = userEvent.setup()
    renderPage()
    expect(await screen.findByText('Contrôleurs')).toBeInTheDocument()
    expect(screen.getByText('invalide')).toBeInTheDocument()
    expect(await screen.findByText('3 objet(s) tagué(s)')).toBeInTheDocument()
    await user.click(screen.getByText('Contrôleurs'))
    expect(screen.getByText('hérite de ControllerBase, ou porte ApiController')).toBeInTheDocument()
    expect(screen.getByText('3 objet(s), dont 2 par héritage.')).toBeInTheDocument()
    expect(screen.getByRole('link', { name: 'OrdersController' })).toHaveAttribute(
      'href',
      '/sources?tab=raw&source=app&sel=orders.schema.yaml&path=src%2FApi',
    )
    // Une règle invalide montre ses erreurs dans les mots du journal de validation.
    await user.click(screen.getByText('broken'))
    expect(screen.getByText(/indiquez au moins un motif de fichiers/)).toBeInTheDocument()
  })

  it('désactiver réenregistre la règle avec enabled à false', async () => {
    const calls = mockApi()
    // Ticket aa63e0f2 : l'écriture relit aussi le compteur du brouillon de l'en-tête.
    const invalidated = vi.spyOn(QueryClient.prototype, 'invalidateQueries')
    const user = userEvent.setup()
    renderPage()
    await user.click(await screen.findByText('Contrôleurs'))
    await user.click(screen.getByRole('button', { name: 'Désactiver' }))
    await waitFor(() => expect(calls.some((c) => c.method === 'PUT')).toBe(true))
    const put = calls.find((c) => c.method === 'PUT')!
    expect(put.path).toBe(`${BASE}/governance/tag-rules/ctrl`)
    expect(JSON.parse(put.body!).enabled).toBe(false)
    await waitFor(() => expect(invalidated).toHaveBeenCalledWith({ queryKey: ['draft'] }))
    expect(invalidated).toHaveBeenCalledWith({ queryKey: ['draftChanges'] })
    invalidated.mockRestore()
  })

  it('crée une règle : identifiant dérivé, aperçu en direct, tags nouveaux signalés', async () => {
    const calls = mockApi()
    const user = userEvent.setup()
    renderPage()
    await user.click(await screen.findByRole('button', { name: '+ Nouvelle règle' }))
    await user.type(screen.getByLabelText('Nom'), 'Objets DTO')
    expect(screen.getByLabelText('Identifiant (nom du fichier)')).toHaveValue('objets-dto')
    await user.selectOptions(screen.getByRole('combobox', { name: 'Type de condition' }), 'name')
    await user.type(screen.getByRole('textbox', { name: 'Valeurs (séparées par des virgules)' }), '*Dto')
    await user.type(screen.getByLabelText('Tags posés'), 'technique/dto')
    expect(screen.getByText(/ajouté\(s\) automatiquement à l’enregistrement : technique\/dto/)).toBeInTheDocument()
    const preview = await screen.findByText('3 objet(s), dont 2 par héritage.', {}, { timeout: 3000 })
    expect(preview).toBeInTheDocument()
    const sentPreview = calls.filter((c) => c.path.includes('/preview')).pop()!
    expect(JSON.parse(sentPreview.body!)).toMatchObject({
      files: ['*.cs'],
      when: { name: ['*Dto'] },
      tags: ['technique/dto'],
    })
    await user.click(screen.getByRole('button', { name: 'Enregistrer dans le brouillon' }))
    expect(
      await screen.findByText('Règle enregistrée dans le brouillon. Tags ajoutés au vocabulaire : technique/dto.'),
    ).toBeInTheDocument()
    // Créer le dit au serveur (ticket d86cb6ef) : il refuse un identifiant déjà pris.
    expect(calls.find((c) => c.method === 'PUT')!.path).toBe(`${BASE}/governance/tag-rules/objets-dto?create=true`)
  })

  it('modifier une règle la réenregistre sous son identifiant, sans drapeau de création (d86cb6ef)', async () => {
    const calls = mockApi()
    const user = userEvent.setup()
    renderPage()
    await user.click(await screen.findByText('Contrôleurs'))
    await user.click(screen.getByRole('button', { name: 'Modifier la règle' }))
    expect(screen.getByLabelText('Identifiant (nom du fichier)')).toBeDisabled()
    await user.click(screen.getByRole('button', { name: 'Enregistrer dans le brouillon' }))
    await waitFor(() => expect(calls.some((c) => c.method === 'PUT')).toBe(true))
    expect(calls.find((c) => c.method === 'PUT')!.path).toBe(`${BASE}/governance/tag-rules/ctrl`)
  })

  it('créer sous un identifiant déjà pris : refus qui nomme l’identifiant, formulaire et saisie gardés (d86cb6ef)', async () => {
    const calls = mockApi()
    const user = userEvent.setup()
    renderPage()
    await user.click(await screen.findByRole('button', { name: '+ Nouvelle règle' }))
    // « Ctrl » donne l'identifiant « ctrl », celui de la règle « Contrôleurs ».
    await user.type(screen.getByLabelText('Nom'), 'Ctrl')
    await user.type(screen.getByLabelText('Tags posés'), 'technique/dto')
    await user.click(screen.getByRole('button', { name: 'Enregistrer dans le brouillon' }))
    expect(await screen.findByText(/Une règle de tags porte déjà l'identifiant « ctrl »/)).toBeInTheDocument()
    expect(calls.find((c) => c.method === 'PUT')!.path).toBe(`${BASE}/governance/tag-rules/ctrl?create=true`)
    expect(screen.queryByText(/Règle enregistrée/)).not.toBeInTheDocument()
    expect(screen.getByLabelText('Nom')).toHaveValue('Ctrl')
    expect(screen.getByLabelText('Identifiant (nom du fichier)')).toHaveValue('ctrl')
    expect(screen.getByLabelText('Tags posés')).toHaveValue('technique/dto')
  })

  it('une saisie refusée affiche ce qu’il faut corriger', async () => {
    mockApi()
    const user = userEvent.setup()
    renderPage()
    await user.click(await screen.findByRole('button', { name: '+ Nouvelle règle' }))
    await user.type(screen.getByLabelText('Nom'), 'X')
    await user.clear(screen.getByLabelText('Fichiers ciblés'))
    await user.click(screen.getByRole('button', { name: 'Enregistrer dans le brouillon' }))
    expect(await screen.findByText(/indiquez au moins un motif de fichiers/)).toBeInTheDocument()
  })

  it('règle sur les tables Snowflake : type de source coché, sans fichiers, motif /regex/ entier (39e009e0)', async () => {
    const calls = mockApi()
    const user = userEvent.setup()
    renderPage()
    await user.click(await screen.findByRole('button', { name: '+ Nouvelle règle' }))
    await user.type(screen.getByLabelText('Nom'), 'Datamart faits')
    await user.clear(screen.getByLabelText('Fichiers ciblés'))
    await user.click(screen.getByRole('checkbox', { name: 'snowflake' }))
    await user.selectOptions(screen.getByRole('combobox', { name: 'Type de condition' }), 'name')
    await user.type(screen.getByRole('textbox', { name: 'Valeurs (séparées par des virgules)' }), '/FACT_[[A-Z]{{2,}/')
    await user.type(screen.getByLabelText('Tags posés'), 'datamart/fait')
    await user.click(screen.getByRole('button', { name: 'Enregistrer dans le brouillon' }))
    await waitFor(() => expect(calls.find((c) => c.method === 'PUT')).toBeTruthy())
    // La virgule de {2,} ne coupe pas l’expression.
    expect(JSON.parse(calls.find((c) => c.method === 'PUT')!.body!)).toMatchObject({
      files: [],
      sources: ['snowflake'],
      when: { name: ['/FACT_[A-Z]{2,}/'] },
      tags: ['datamart/fait'],
    })
  })

  it('règle sur les objets d’une org Salesforce : la case salesforce s’enregistre et se relit (bfd576fb)', async () => {
    const calls = mockApi(undefined, [PROVIDED, CTRL, SF_RULE])
    const user = userEvent.setup()
    renderPage()
    // Relue : la fiche de la règle montre le type visé, et le formulaire le coche.
    await user.click(await screen.findByText('Objets personnalisés'))
    const panel = screen.getByText('governance/tag-rules/sf-perso.yaml').closest('.panel') as HTMLElement
    expect(within(panel).getByText('salesforce')).toBeInTheDocument()
    await user.click(within(panel).getByRole('button', { name: 'Modifier la règle' }))
    expect(screen.getByRole('checkbox', { name: 'salesforce' })).toBeChecked()
    expect(screen.getByRole('checkbox', { name: 'git' })).not.toBeChecked()
    // Enregistrée : le type part tel quel.
    await user.click(screen.getByRole('checkbox', { name: 'git' }))
    await user.click(screen.getByRole('button', { name: 'Enregistrer dans le brouillon' }))
    await waitFor(() => expect(calls.find((c) => c.method === 'PUT')).toBeTruthy())
    expect(JSON.parse(calls.find((c) => c.method === 'PUT')!.body!)).toMatchObject({
      sources: ['salesforce', 'git'],
    })
  })

  it('sans governance:write : lecture seule', async () => {
    mockApi(['governance:read'])
    const user = userEvent.setup()
    renderPage()
    await user.click(await screen.findByText('Contrôleurs'))
    expect(screen.queryByRole('button', { name: '+ Nouvelle règle' })).not.toBeInTheDocument()
    const panel = screen.getByText('governance/tag-rules/ctrl.yaml').closest('.panel') as HTMLElement
    expect(within(panel).queryByRole('button', { name: 'Désactiver' })).not.toBeInTheDocument()
  })

  it('règle fournie par Ossie : ni modifiable ni supprimable, désactivation par son état', async () => {
    const calls = mockApi()
    const user = userEvent.setup()
    renderPage()
    await user.click(await screen.findByText('Données — contact'))
    expect(screen.getByText('contient le champ *email*')).toBeInTheDocument()
    expect(screen.queryByRole('button', { name: 'Modifier la règle' })).not.toBeInTheDocument()
    expect(screen.queryByRole('button', { name: 'Supprimer' })).not.toBeInTheDocument()
    await user.click(screen.getByRole('button', { name: 'Désactiver' }))
    await waitFor(() => expect(calls.some((c) => c.path.endsWith('/state'))).toBe(true))
    const put = calls.find((c) => c.path.endsWith('/state'))!
    expect(put.path).toBe(`${BASE}/governance/tag-rules/ossie-data-contact/state`)
    expect(JSON.parse(put.body!)).toEqual({ enabled: false })
  })
})

// Garde de sortie (ticket 2 de l'epic « Ne jamais perdre une saisie ») : le formulaire d'une
// règle retient la sortie de la page, l'ouverture d'une autre règle et « Annuler ».
describe('GovernanceTagRulesPage — garde de sortie', () => {
  it('une règle modifiée : une autre règle ou « Annuler » posent la question ; sans modification, rien', async () => {
    const calls = mockApi()
    const user = userEvent.setup()
    renderUnderDataRouter(<GovernanceTagRulesPage />)
    await user.click(await screen.findByText('Contrôleurs'))
    await user.click(screen.getByRole('button', { name: 'Modifier la règle' }))
    // Ouvert sans rien changer : une autre règle s'ouvre sans question.
    await user.click(screen.getByText('broken'))
    expect(screen.queryByRole('dialog')).not.toBeInTheDocument()
    await user.click(screen.getByText('Contrôleurs'))
    await user.click(screen.getByRole('button', { name: 'Modifier la règle' }))
    await user.type(screen.getByLabelText('Nom'), ' web')

    await user.click(screen.getByText('broken'))
    const dialog = await screen.findByRole('dialog', { name: 'Modifications non enregistrées' })
    expect(dialog).toHaveTextContent('Modifier la règle')
    await user.click(within(dialog).getByRole('button', { name: 'Rester' }))
    expect(screen.getByLabelText('Nom')).toHaveValue('Contrôleurs web')

    await user.click(screen.getByRole('button', { name: 'Annuler' }))
    await user.click(await screen.findByRole('button', { name: 'Continuer sans enregistrer' }))
    expect(screen.queryByLabelText('Nom')).not.toBeInTheDocument()
    expect(calls.some((c) => c.method === 'PUT')).toBe(false)
  })

  it('création refusée par « Enregistrer et quitter » : on reste, la saisie est intacte, le refus se voit', async () => {
    mockApi()
    const user = userEvent.setup()
    const { leave } = renderUnderDataRouter(<GovernanceTagRulesPage />)
    await user.click(await screen.findByRole('button', { name: '+ Nouvelle règle' }))
    await user.type(screen.getByLabelText('Nom'), 'Ctrl')
    await user.type(screen.getByLabelText('Tags posés'), 'technique/dto')
    await leave()
    const dialog = await screen.findByRole('dialog', { name: 'Modifications non enregistrées' })
    expect(dialog).toHaveTextContent('Nouvelle règle de tags')
    await user.click(within(dialog).getByRole('button', { name: 'Enregistrer et quitter' }))
    expect(await screen.findByText(/Une règle de tags porte déjà l'identifiant « ctrl »/)).toBeInTheDocument()
    expect(screen.queryByRole('dialog')).not.toBeInTheDocument()
    expect(screen.queryByText(ELSEWHERE)).not.toBeInTheDocument()
    expect(screen.getByLabelText('Nom')).toHaveValue('Ctrl')
  })
})
