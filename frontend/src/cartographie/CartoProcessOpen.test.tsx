import { act, render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { MemoryRouter, Route, Routes } from 'react-router'
import { afterEach, beforeAll, describe, expect, it, vi } from 'vitest'
import { CartoProcessPage } from './CartoProcessPage'
import { describeWorkStretch } from './workStretchTesting'
import { chooseDetail, openDetail } from './detailPickerTesting'
import type { BpmnDelegates, BpmnSearchCandidate } from './urbanBpmn'

vi.mock('../workspace', () => ({ useWorkspace: () => ({ spaceId: 's1', branchId: 'b1' }) }))
// Le vrai composant est servi par le backend : ici, un élément de remplacement qui
// garde ce qu'Ossie lui passe.
vi.mock('./urbanBpmn', async (importOriginal) => ({
  ...(await importOriginal<typeof import('./urbanBpmn')>()),
  loadUrbanBpmn: () => Promise.resolve(),
}))

class FakeBpmn extends HTMLElement {
  static last: FakeBpmn | null = null
  /** Les objets posés dans le dessin, comme urban-bpmn 0.5.0 les propose au délégué
   *  `search` (ticket 0ca0822e) : `type/CLÉ` pour un élément rattaché. */
  static placed: BpmnSearchCandidate[] = []
  delegates: BpmnDelegates = {}
  readOnly = false
  loaded: { xml: string; references: unknown } | null = null
  /** Nombre de `loadXml` reçus : l'arrivée d'une lecture ne recharge pas le dessin (G9). */
  loads = 0
  selected: string[] = []
  /** `search(texte)` du composant : son verdict (`trouve`), puis le délégué de l'hôte. */
  async search(texte: string) {
    const wanted = texte.toLowerCase()
    const candidats = FakeBpmn.placed.map((c) => ({ ...c, trouve: c.libelle.toLowerCase().includes(wanted) }))
    const kept = await this.delegates.search!(texte, candidats)
    return kept.flatMap((cle) => candidats.filter((c) => c.cle === cle).map((c) => ({ cle, libelle: c.libelle })))
  }
  select(cle: string) {
    this.selected.push(cle)
    return Promise.resolve(FakeBpmn.placed.some((c) => c.cle === cle))
  }
  fit() {
    return 1
  }
  connectedCallback() {
    FakeBpmn.last = this
  }
  loadXml(xml: string, options: { references?: unknown } = {}) {
    this.loaded = { xml, references: options.references }
    this.loads += 1
    return Promise.resolve({ warnings: [] })
  }
  save() {
    return Promise.resolve({ xml: SAVED_XML })
  }
}

beforeAll(() => {
  customElements.define('urban-bpmn', FakeBpmn)
})

const BASE = '/api/spaces/s1/branches/b1/cartographie'
const XML = '<bpmn:definitions id="PRC-VENTE"/>'
const SAVED_XML = '<bpmn:definitions id="PRC-VENTE"><!-- modifié --></bpmn:definitions>'
const REFERENCES = [{ cle: 'OBJ-COMMANDE', nom: 'Commande client', type: 'objet-metier' }]
// Les objets référencés rendus par `…/contenu` (ticket 933068ae : deux objets de même clé).
let references: { cle: string; nom: string; type: string }[] = REFERENCES
// Les objets que « Rattacher » propose (ticket 0ca0822e, critère 4 : deux objets de même clé).
const ATTACHABLE = [{ cle: 'ROL-CONSEILLER', nom: 'Conseiller', type: 'role' }, { cle: 'ROL-VENDEUR', nom: 'Vendeur', type: 'role' }]
let attachable: { cle: string; nom: string; type: string }[] = ATTACHABLE
const ICON = '<svg viewBox="0 0 16 16"></svg>'

function summary(detail: boolean) {
  return {
    key: 'PRC-VENTE', name: 'Vente — détail', path: 'cartographie/processus/prc-vente.bpmn', errors: 0, readable: true,
    detail_of: detail ? { key: 'PRC-PRISE-COMMANDE', ref: 'processus-metier/PRC-PRISE-COMMANDE', name: 'Prise de commande', exists: true } : null,
    participants: 0, lanes: 0, attached: 0, pools: [], preview: { boxes: [], links: [] }, dates: null, state: null,
    problems: [],
  }
}
const OBJECTS = [
  ['PRC-PRISE-COMMANDE', 'Prise de commande', 'BusinessProcess', 'processus-metier', 'Processus métier'],
  ['ACT-CLIENT', 'Client', 'BusinessActor', 'acteur', 'Acteur'],
  ['ROL-VENDEUR', 'Vendeur', 'BusinessRole', 'role', 'Rôle'],
].map(([key, name, archimate, type, type_title]) => ({
  key, name, archimate, type, ref: `${type}/${key}`, type_title, details: archimate === 'BusinessProcess' ? ['bpmn'] : [], excerpt: '', properties: [], relations: 0, is_relation: false,
  source: null, target: null, path: 'p', dates: null, state: null,
}))
const CATALOG = {
  archimate: '3.2', layers: [], base: [],
  types: [
    { name: 'BusinessActor', kind: 'element', label: 'Acteur', layer: 'business', icon: ICON, attributes: [] },
    { name: 'BusinessProcess', kind: 'element', label: 'Processus', layer: 'business', icon: ICON, attributes: [] },
    { name: 'Assignment', kind: 'relation', label: 'Affectation', layer: '', icon: ICON, attributes: [], verbs: { out: 'est affecté à', in: 'a pour acteur' } },
  ],
}
const DROPS: Record<string, unknown> = {
  'ROL-VENDEUR': { nom: 'Vendeur', type: 'role', genre: 'couloir' },
  'ACT-CLIENT': {
    nom: 'Client', type: 'acteur', genre: 'participant',
    avertissement: {
      code: 'process_drop_not_linked', relation: 'Assignment', source: 'acteur/ACT-CLIENT', source_name: 'Client',
      target: 'processus-metier/PRC-PRISE-COMMANDE', target_name: 'Prise de commande',
    },
  },
  'COL-VENTE-EN-LIGNE': {
    nom: 'Vente en ligne', type: 'collaboration', genre: 'collaboration',
    membres: [
      { cle: 'ACT-CLIENT', nom: 'Client', type: 'acteur', genre: 'participant' },
      { cle: 'ORG-BOUTIQUE', nom: 'Boutique', type: 'acteur', genre: 'participant' },
    ],
  },
}

type Call = { method: string; path: string; body?: string }

function setup(
  options: {
    noneLinked?: boolean
    capabilities?: string[]
    detail?: boolean
    saveRefused?: boolean
    /** La liste des clichés du processus (ticket 59ac0d8d). */
    snapshots?: Record<string, unknown>
    /** La liste des objets déjà en cache, comme à l'arrivée depuis la page Cartographie (G9). */
    cachedObjects?: boolean
  } = {},
) {
  const calls: Call[] = []
  const capabilities = options.capabilities ?? ['cartographie:read', 'cartographie:write']
  let detail = options.detail ?? true
  FakeBpmn.last = null
  vi.stubGlobal(
    'fetch',
    vi.fn((path: string, init?: RequestInit) => {
      const method = init?.method ?? 'GET'
      calls.push({ method, path, body: init?.body as string | undefined })
      let status = 200
      let body: unknown = {}
      const p = path.split('?')[0]
      if (path === '/api/session') body = { authenticated: true, capabilities }
      else if (p === `${BASE}/catalogue`) body = CATALOG
      else if (p === `${BASE}/objets` && method === 'GET') body = { readonly: false, objects: OBJECTS }
      else if (p === `${BASE}/objets/acteur/ACT-CLIENT/relations-permises`) {
        body = {
          archimate: ['Assignment', 'Association'],
          types: [
            { slug: 'association', title: 'Association', archimate: 'Association', object_schema: { type: 'object' }, type_schema: {} },
            { slug: 'affectation', title: 'Affectation', archimate: 'Assignment', object_schema: { type: 'object' }, type_schema: {} },
          ],
        }
      } else if (p === `${BASE}/processus/PRC-VENTE` && method === 'PUT') {
        if (options.saveRefused) {
          status = 400
          body = {
            error: 'carto_process_invalid',
            error_args: { key: 'PRC-VENTE', problems: [{ code: 'process_reference_unknown', detail: 'ACT-ABSENT', field: 'Lane_1' }] },
          }
        } else body = { ...summary(detail), revision: 'draft:2' }
      } else if (p === `${BASE}/processus/PRC-VENTE/rattacher`) {
        detail = true
        body = { ...summary(true), revision: 'draft:2' }
      } else if (p === `${BASE}/processus/PRC-VENTE`) body = summary(detail)
      else if (p === `${BASE}/processus/PRC-VENTE/contenu`) body = { key: 'PRC-VENTE', content: XML, references }
      else if (p === `${BASE}/processus/PRC-VENTE/outils`) {
        body = {
          detail_of: 'PRC-PRISE-COMMANDE',
          groupes: [
            ...(options.noneLinked ? [] : [{ id: 'lies', libelle: '', outils: [{ cle: 'ROL-VENDEUR', libelle: 'Vendeur', icone: ICON }] }]),
            { id: 'autres', libelle: '', outils: [{ cle: 'ACT-CLIENT', libelle: 'Client', icone: ICON }] },
          ],
        }
      } else if (p.startsWith(`${BASE}/processus/PRC-VENTE/pose/`)) body = DROPS[decodeURIComponent(p.split('/').at(-1)!)]
      else if (p === `${BASE}/processus/PRC-VENTE/rattachables`) {
        body = { element: 'bpmn:Lane', objets: attachable }
      } else if (p === `${BASE}/objets` && method === 'POST') body = { key: 'REL-CLIENT-PRISE-COMMANDE' }
      else if (p === '/api/spaces/s1/branches/b1/cliches') body = options.snapshots ?? {}
      return Promise.resolve({ ok: status < 400, status, text: () => Promise.resolve(JSON.stringify(body)) })
    }),
  )
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  if (options.cachedObjects) client.setQueryData(['carto-objects', 's1', 'b1'], { readonly: false, objects: OBJECTS })
  render(
    <QueryClientProvider client={client}>
      <MemoryRouter initialEntries={['/cartographie/processus/PRC-VENTE']}>
        <Routes>
          <Route path="/cartographie/processus/:key" element={<CartoProcessPage />} />
        </Routes>
      </MemoryRouter>
    </QueryClientProvider>,
  )
  return calls
}

afterEach(() => {
  vi.unstubAllGlobals()
  references = REFERENCES
  attachable = ATTACHABLE
  FakeBpmn.placed = []
})

async function editor(): Promise<FakeBpmn> {
  await waitFor(() => expect(FakeBpmn.last?.loaded ?? null).not.toBeNull())
  return FakeBpmn.last!
}

describe('Cartographie — ouvrir et enregistrer un processus (ticket 48335b93)', () => {
  it('le composant reçoit le XML tel quel et les objets référencés avec leur nom à jour (critère 7)', async () => {
    setup()
    const element = await editor()
    expect(element.loaded).toEqual({ xml: XML, references: REFERENCES })
    expect(element.readOnly).toBe(false)
    expect(screen.getByRole('heading', { name: 'Vente — détail' })).toBeInTheDocument()
    expect(screen.getByRole('link', { name: 'Prise de commande' })).toHaveAttribute('href', '/cartographie/objets/processus-metier/PRC-PRISE-COMMANDE')
  })

  it('« Changer… » à côté de « détail de » ouvre le choix du processus métier (Gael, 19/12/2026)', async () => {
    setup()
    await editor()
    const user = userEvent.setup()
    await user.click(screen.getByRole('button', { name: 'Changer…' }))
    expect(await screen.findByRole('dialog')).toBeInTheDocument()
  })

  it('boîte à outils : « Liés au processus » puis « Autres objets de l’espace » (critère 1)', async () => {
    setup()
    const element = await editor()
    const groups = await element.delegates.toolbox!({})
    expect(groups.map((g) => [g.id, g.libelle])).toEqual([
      ['lies', 'Liés au processus'],
      ['autres', 'Autres objets de l’espace'],
    ])
    expect(groups[0].outils[0]).toEqual({ cle: 'ROL-VENDEUR', libelle: 'Vendeur', icone: ICON })
  })

  it('rien n’est relié au processus métier : le titre des autres objets le dit (Gael, 19/12/2026)', async () => {
    setup({ noneLinked: true })
    const element = await editor()
    await screen.findByRole('link', { name: 'Prise de commande' })
    const groups = await element.delegates.toolbox!({})
    expect(groups.map((g) => g.libelle)).toEqual([
      'Rien n’est relié à « Prise de commande » dans la cartographie (affecté, accédé, qui le sert) — objets de l’espace',
    ])
  })

  // Ticket G9 (epic 0dcc66bc) : la liste des objets déjà en cache (arrivée depuis la page
  // Cartographie) ne fige plus la boîte à outils avant la lecture du processus.
  it('arrivée depuis la page Cartographie, rien n’est relié : le titre des autres objets le dit (ticket G9)', async () => {
    setup({ noneLinked: true, cachedObjects: true })
    const element = await editor()
    await screen.findByRole('link', { name: 'Prise de commande' })
    const groups = await element.delegates.toolbox!({})
    expect(groups.map((g) => g.libelle)).toEqual([
      'Rien n’est relié à « Prise de commande » dans la cartographie (affecté, accédé, qui le sert) — objets de l’espace',
    ])
    // L'arrivée du processus n'a pas rechargé le dessin.
    expect(element.loads).toBe(1)
  })

  it('arrivée depuis la page Cartographie, processus sans « détail de » : « Autres objets de l’espace » (ticket G9)', async () => {
    setup({ noneLinked: true, cachedObjects: true, detail: false })
    await screen.findByRole('heading', { name: 'Vente — détail' })
    // Non rattaché : Ossie propose de le rattacher ; « Continuer sans » ouvre l'éditeur.
    await userEvent.setup().click(await screen.findByRole('button', { name: 'Continuer sans' }))
    const element = await editor()
    const groups = await element.delegates.toolbox!({})
    expect(groups.map((g) => g.libelle)).toEqual(['Autres objets de l’espace'])
  })

  it('arrivée depuis la page Cartographie, objets liés : les deux titres habituels (ticket G9)', async () => {
    setup({ cachedObjects: true })
    const element = await editor()
    await screen.findByRole('link', { name: 'Prise de commande' })
    const groups = await element.delegates.toolbox!({})
    expect(groups.map((g) => g.libelle)).toEqual(['Liés au processus', 'Autres objets de l’espace'])
  })

  it('poser un rôle affecté : un couloir, sans avertissement (critère 1)', async () => {
    setup()
    const element = await editor()
    expect(await element.delegates.drop!('ROL-VENDEUR')).toEqual({ nom: 'Vendeur', type: 'role', genre: 'couloir' })
  })

  it('poser un acteur non affecté : avertissement et « Créer la relation » pré-remplie (critère 2)', async () => {
    const calls = setup()
    const element = await editor()
    const dropped = await element.delegates.drop!('ACT-CLIENT')
    expect(dropped.genre).toBe('participant')
    expect(dropped.avertissement?.message).toBe('Client n’est pas affecté à Prise de commande')
    expect(dropped.avertissement?.action?.libelle).toBe('Créer la relation')
    await act(async () => {
      await element.delegates.action!('ACT-CLIENT', dropped.avertissement!.action!.id)
    })
    const dialog = await screen.findByRole('dialog', { name: 'Nouvelle relation' })
    // Les deux extrémités et l'Affectation, choisies d'office.
    expect(within(dialog).getByText('ACT-CLIENT')).toBeInTheDocument()
    expect(within(dialog).getAllByText('PRC-PRISE-COMMANDE').length).toBeGreaterThan(0)
    await waitFor(() => expect(within(dialog).getByText(/^Affectation/, { selector: '.carto-arrow span' })).toBeInTheDocument())
    expect(calls.some((c) => c.path.includes('/objets/acteur/ACT-CLIENT/relations-permises?cible=processus-metier%2FPRC-PRISE-COMMANDE'))).toBe(true)
  })

  it('poser une collaboration : ses membres passent au composant ; elle compte ensuite pour la pose (critère 3)', async () => {
    const calls = setup()
    const element = await editor()
    const dropped = await element.delegates.drop!('COL-VENTE-EN-LIGNE')
    expect(dropped.genre).toBe('collaboration')
    expect(dropped.membres?.map((m) => [m.cle, m.genre])).toEqual([
      ['ACT-CLIENT', 'participant'],
      ['ORG-BOUTIQUE', 'participant'],
    ])
    await element.delegates.drop!('ACT-CLIENT')
    expect(calls.some((c) => c.path.endsWith('/pose/ACT-CLIENT?collaboration=COL-VENTE-EN-LIGNE'))).toBe(true)
  })

  it('rattacher un élément du dessin : Ossie propose les objets du bon genre', async () => {
    const calls = setup()
    const element = await editor()
    let chosen: unknown = undefined
    act(() => {
      void Promise.resolve(element.delegates.attach!({ elementId: 'Lane_1', type: 'bpmn:Lane' })).then((value) => {
        chosen = value
      })
    })
    const dialog = await screen.findByRole('dialog', { name: 'Rattacher l’élément à un objet' })
    expect(calls.some((c) => c.path.endsWith('/rattachables?element=bpmn%3ALane'))).toBe(true)
    const user = userEvent.setup()
    await user.click(within(dialog).getByRole('option', { name: /Vendeur/ }))
    await user.click(within(dialog).getByRole('button', { name: 'Rattacher' }))
    await waitFor(() => expect(chosen).toEqual({ cle: 'ROL-VENDEUR', nom: 'Vendeur', type: 'role' }))
  })

  it('enregistrer : le XML rendu par le composant est écrit', async () => {
    const calls = setup()
    const element = await editor()
    const user = userEvent.setup()
    expect(screen.getByRole('button', { name: 'Enregistrer' })).toBeDisabled()
    act(() => {
      element.dispatchEvent(new CustomEvent('changed', { detail: { scope: 'model' } }))
    })
    expect(screen.getByText('modifié, non enregistré')).toBeInTheDocument()
    await user.click(screen.getByRole('button', { name: 'Enregistrer' }))
    await waitFor(() => expect(calls.some((c) => c.method === 'PUT')).toBe(true))
    expect(JSON.parse(calls.find((c) => c.method === 'PUT')!.body!)).toEqual({ content: SAVED_XML })
    await waitFor(() => expect(screen.getByRole('button', { name: 'Enregistrer' })).toBeDisabled())
  })

  it('enregistrement refusé : la référence en cause est nommée', async () => {
    setup({ saveRefused: true })
    const element = await editor()
    act(() => {
      element.dispatchEvent(new CustomEvent('changed', { detail: { scope: 'model' } }))
    })
    await userEvent.setup().click(screen.getByRole('button', { name: 'Enregistrer' }))
    expect(await screen.findByText(/ACT-ABSENT/)).toBeInTheDocument()
  })

  it('processus non rattaché : Ossie propose de le rattacher ; « Continuer sans » ouvre l’éditeur (critère 6)', async () => {
    setup({ detail: false })
    const prompt = await screen.findByRole('region', { name: 'Rattacher ce processus à un processus métier' })
    expect(FakeBpmn.last).toBeNull()
    // Seuls les processus métier sont proposés.
    const user = userEvent.setup()
    await waitFor(() => expect(within(prompt).getByLabelText('Détail du processus métier')).toBeEnabled())
    const list = await openDetail(user, prompt, 'Détail du processus métier')
    expect(within(list).getAllByRole('option').length).toBeGreaterThan(0)
    expect(within(list).queryByRole('option', { name: /Client/ })).not.toBeInTheDocument()
    await user.keyboard('{Escape}')
    await user.click(within(prompt).getByRole('button', { name: 'Continuer sans' }))
    await editor()
  })

  it('processus non rattaché : « Rattacher et ouvrir » écrit le rattachement puis ouvre', async () => {
    const calls = setup({ detail: false })
    const prompt = await screen.findByRole('region', { name: 'Rattacher ce processus à un processus métier' })
    const user = userEvent.setup()
    await waitFor(() => expect(within(prompt).getByLabelText('Détail du processus métier')).toBeEnabled())
    await chooseDetail(user, prompt, 'Détail du processus métier', 'processus-metier/PRC-PRISE-COMMANDE')
    await user.click(within(prompt).getByRole('button', { name: 'Rattacher et ouvrir' }))
    await editor()
    const attach = calls.find((c) => c.path.endsWith('/rattacher'))
    expect(JSON.parse(attach!.body!)).toEqual({ detail_of: 'processus-metier/PRC-PRISE-COMMANDE' })
  })

  it('sans le droit de modifier : lecture seule, sans demande de rattachement (critère 8)', async () => {
    setup({ capabilities: ['cartographie:read'], detail: false })
    const element = await editor()
    expect(element.readOnly).toBe(true)
    expect(screen.queryByRole('button', { name: 'Enregistrer' })).not.toBeInTheDocument()
    expect(screen.queryByRole('region', { name: 'Rattacher ce processus à un processus métier' })).not.toBeInTheDocument()
  })
})

describe('Cartographie — exposer un processus sur un site tiers (ticket 59ac0d8d)', () => {
  const LIST = { genre: 'processus', key: 'PRC-VENTE', published: true, fingerprint: 'a'.repeat(64), draft_changed: false }

  it('avec le droit d’exposer : le bouton et la liste des clichés du processus', async () => {
    const calls = setup({ snapshots: { ...LIST, can_expose: true, items: [] } })
    await editor()
    expect(await screen.findByRole('button', { name: 'Exposer sur un site tiers' })).toBeEnabled()
    expect(screen.getByRole('button', { name: 'Clichés exposés (0)' })).toBeInTheDocument()
    const query = new URLSearchParams(calls.find((c) => c.path.includes('/cliches?'))!.path.split('?')[1])
    expect([query.get('genre'), query.get('cle')]).toEqual(['processus', 'PRC-VENTE'])
  })

  it('sans le droit, sans cliché : ni bouton ni liste', async () => {
    const calls = setup({ snapshots: { ...LIST, can_expose: false, items: [] } })
    await editor()
    await waitFor(() => expect(calls.some((c) => c.path.includes('/cliches?'))).toBe(true))
    expect(screen.queryByRole('button', { name: 'Exposer sur un site tiers' })).not.toBeInTheDocument()
    expect(screen.queryByRole('button', { name: /Clichés exposés/ })).not.toBeInTheDocument()
  })
})

// Ticket 933068ae, comme cfd71bdf pour les décisions : une clé n'est unique que dans son
// type ; la table des noms de la recherche était indexée par la clé seule, et deux éléments
// rattachés à `application/CRM` et `objet-metier/CRM` prenaient le même nom.
describe('Cartographie — noms des objets rattachés de même clé (ticket 933068ae)', () => {
  const CRM = [
    { cle: 'CRM', nom: 'CRM', type: 'application' },
    { cle: 'CRM', nom: 'Fiche client CRM', type: 'objet-metier' },
  ]
  type Search = (text: string, candidates: unknown[]) => Promise<string[]>
  // Depuis urban-bpmn 0.5.0 (ticket 0ca0822e), un élément rattaché est proposé sous
  // l'identifiant `type/CLÉ` de son objet, et `objet.type` porte le type de cet objet.
  const placed = (cle: string, type: string, libelle = 'Forme') =>
    ({ cle: `${type}/${cle}`, libelle, trouve: false, objet: { cle: `${type}/${cle}`, type } })
  const attachedTo = (type: string) => placed('CRM', type, 'Donnée client')

  it('chaque élément est trouvé par le nom de l’objet de son type, pas de l’autre (critère 1)', async () => {
    references = CRM
    setup()
    const search = (await editor()).delegates.search as Search
    expect(await search('fiche', [attachedTo('objet-metier')])).toEqual(['objet-metier/CRM'])
    expect(await search('fiche', [attachedTo('application')])).toEqual([])
  })

  it('clé unique : trouvé par sa clé seule, même sous un type que la liste ne porte pas (critère 2)', async () => {
    setup()
    const search = (await editor()).delegates.search as Search
    expect(await search('commande client', [placed('OBJ-COMMANDE', 'autre-espace', 'Tâche')])).toEqual(['autre-espace/OBJ-COMMANDE'])
  })

  it('référence sans type (fichier ancien) : proposée sous sa clé seule, trouvée par le nom de son objet (ticket 0ca0822e, critère 6)', async () => {
    setup()
    const search = (await editor()).delegates.search as Search
    // Sans type, le composant garde la clé seule et donne le type BPMN de l'élément.
    const candidate = { cle: 'OBJ-COMMANDE', libelle: 'Tâche', trouve: false, objet: { cle: 'OBJ-COMMANDE', type: 'bpmn:DataObjectReference' } }
    expect(await search('commande client', [candidate])).toEqual(['OBJ-COMMANDE'])
  })

  it('un objet rattaché depuis l’ouverture est retenu sous son type', async () => {
    references = [{ cle: 'ROL-VENDEUR', nom: 'Vendeur (ancien)', type: 'acteur' }]
    setup()
    const element = await editor()
    act(() => {
      void element.delegates.attach!({ elementId: 'Lane_1', type: 'bpmn:Lane' })
    })
    const dialog = await screen.findByRole('dialog', { name: 'Rattacher l’élément à un objet' })
    const user = userEvent.setup()
    await user.click(within(dialog).getByRole('option', { name: /Vendeur/ }))
    await user.click(within(dialog).getByRole('button', { name: 'Rattacher' }))
    await waitFor(() => expect(screen.queryByRole('dialog')).not.toBeInTheDocument())
    const search = element.delegates.search as Search
    // `role/ROL-VENDEUR` (rattaché) et `acteur/ROL-VENDEUR` (référencé) gardent chacun leur nom.
    expect(await search('ancien', [placed('ROL-VENDEUR', 'role')])).toEqual([])
    expect(await search('ancien', [placed('ROL-VENDEUR', 'acteur')])).toEqual(['acteur/ROL-VENDEUR'])
  })

  it('un objet posé, et les membres d’une collaboration posée, sont retenus sous leur type', async () => {
    references = [{ cle: 'ROL-VENDEUR', nom: 'Vendeur (ancien)', type: 'acteur' }]
    setup()
    const element = await editor()
    await element.delegates.drop!('ROL-VENDEUR')
    await element.delegates.drop!('COL-VENTE-EN-LIGNE')
    const search = element.delegates.search as Search
    expect(await search('ancien', [placed('ROL-VENDEUR', 'role')])).toEqual([])
    expect(await search('ancien', [placed('ROL-VENDEUR', 'acteur')])).toEqual(['acteur/ROL-VENDEUR'])
    expect(await search('boutique', [placed('ORG-BOUTIQUE', 'acteur')])).toEqual(['acteur/ORG-BOUTIQUE'])
  })
})

// Ticket 0ca0822e : urban-bpmn 0.5.0 désigne un objet rattaché par `type/CLÉ` dans la
// recherche, la sélection et le rattachement. Deux objets de même clé et de types différents
// restent deux objets dans l'éditeur de processus (fin du critère 1 du ticket 933068ae).
describe('Cartographie — objets rattachés désignés par « type/CLÉ » (urban-bpmn 0.5.0, ticket 0ca0822e)', () => {
  it('recherche : application/CRM et acteur/CRM proposés chacun sous le nom de son objet ; choisir l’un sélectionne lui seul (critère 2)', async () => {
    references = [
      { cle: 'CRM', nom: 'CRM', type: 'application' },
      { cle: 'CRM', nom: 'Client CRM', type: 'acteur' },
    ]
    // Le stockage a été renommé dans le dessin : il n'est trouvé que par le nom de son objet.
    FakeBpmn.placed = [
      { cle: 'application/CRM', libelle: 'Stockage des commandes', trouve: false, objet: { cle: 'application/CRM', type: 'application', nom: 'Stockage des commandes' } },
      { cle: 'acteur/CRM', libelle: 'Client CRM', trouve: false, objet: { cle: 'acteur/CRM', type: 'acteur', nom: 'Client CRM' } },
      { cle: 'Task_1', libelle: 'Préparer la commande', trouve: false, objet: { cle: 'Task_1', type: 'bpmn:Task', nom: 'Préparer la commande' } },
    ]
    // La fenêtre de recherche garde la ligne active visible ; jsdom n'a pas `scrollIntoView`.
    Element.prototype.scrollIntoView ??= () => undefined
    setup()
    const element = await editor()
    const user = userEvent.setup()
    const frame = screen.getByRole('region', { name: 'Éditeur du processus' })
    await waitFor(() => expect(within(frame).getByRole('button', { name: /Rechercher/ })).toBeEnabled())
    await user.click(within(frame).getByRole('button', { name: /Rechercher/ }))
    await user.type(screen.getByRole('combobox', { name: /Nom d’un objet du diagramme/ }), 'crm')
    const results = screen.getByRole('listbox', { name: 'Objets trouvés' })
    await waitFor(() => expect(within(results).getAllByRole('option')).toHaveLength(2))
    const [own, linked] = within(results).getAllByRole('option')
    expect(own).toHaveTextContent('Client CRM')
    expect(own).toHaveTextContent('acteur/CRM')
    expect(linked).toHaveTextContent('Stockage des commandes')
    expect(linked).toHaveTextContent('lié à CRM')
    expect(linked).toHaveTextContent('application/CRM')
    await user.click(linked)
    await waitFor(() => expect(element.selected).toEqual(['application/CRM']))
  })

  it('rattacher : l’objet déjà rattaché (role-externe/DUPONT) est seul présélectionné ; la clé et le type reviennent séparés (critère 4)', async () => {
    attachable = [
      { cle: 'DUPONT', nom: 'Dupont (rôle)', type: 'role' },
      { cle: 'DUPONT', nom: 'Dupont (rôle externe)', type: 'role-externe' },
    ]
    setup()
    const element = await editor()
    let chosen: unknown = undefined
    act(() => {
      void Promise.resolve(
        element.delegates.attach!({ elementId: 'Lane_1', type: 'bpmn:Lane', cle: 'role-externe/DUPONT' }),
      ).then((value) => {
        chosen = value
      })
    })
    const dialog = await screen.findByRole('dialog', { name: 'Rattacher l’élément à un objet' })
    const selected = within(dialog).getAllByRole('option').filter((o) => o.getAttribute('aria-selected') === 'true')
    expect(selected).toHaveLength(1)
    expect(selected[0]).toHaveTextContent('Dupont (rôle externe)')
    await userEvent.setup().click(within(dialog).getByRole('button', { name: 'Rattacher' }))
    await waitFor(() => expect(chosen).toEqual({ cle: 'DUPONT', nom: 'Dupont (rôle externe)', type: 'role-externe' }))
  })

  it('poser un objet dont la clé est ambiguë : outil `type/CLÉ`, nom retenu sous ce type (critère 5)', async () => {
    references = [{ cle: 'ROL-VENDEUR', nom: 'Vendeur (ancien)', type: 'acteur' }]
    setup()
    const element = await editor()
    // L'outil porte `role/ROL-VENDEUR` (`process_tools.tool_key`) : le composant le découpe
    // lui-même en `cle="ROL-VENDEUR" type="role"` ; Ossie demande la pose sous cet identifiant.
    await element.delegates.drop!('role/ROL-VENDEUR')
    const search = element.delegates.search as (text: string, candidates: unknown[]) => Promise<string[]>
    const lane = { cle: 'role/ROL-VENDEUR', libelle: 'Couloir', trouve: false, objet: { cle: 'role/ROL-VENDEUR', type: 'role' } }
    expect(await search('vendeur', [lane])).toEqual(['role/ROL-VENDEUR'])
    expect(await search('ancien', [lane])).toEqual([])
  })
})

describeWorkStretch('la page d’un processus', 'Actions du processus', '← Processus', () => setup({ detail: true }), editor)
