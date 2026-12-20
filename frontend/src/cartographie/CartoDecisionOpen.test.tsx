import { act, render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { MemoryRouter, Route, Routes } from 'react-router-dom'
import { afterEach, beforeAll, describe, expect, it, vi } from 'vitest'
import { CartoDecisionPage } from './CartoDecisionPage'
import { describeWorkStretch } from './workStretchTesting'
import type { DmnAddOptions, DmnSelectedElement } from './urbanDmn'

vi.mock('../workspace', () => ({ useWorkspace: () => ({ spaceId: 's1', branchId: 'b1' }) }))
// Le vrai composant est servi par le backend : ici, un élément de remplacement qui garde
// ce qu'Ossie lui passe.
vi.mock('./urbanDmn', async (importOriginal) => ({
  ...(await importOriginal<typeof import('./urbanDmn')>()),
  loadUrbanDmn: () => Promise.resolve(),
}))

const XML = '<definitions id="DMN-REMISE"/>'
// Le style des formes par type de l'espace, rendu avec le contenu (ticket 78636c31).
let STYLES: Record<string, unknown> = {}
// Les objets référencés rendus par `…/contenu` (ticket cfd71bdf : deux objets de même clé).
let references: { cle: string; nom: string; type: string }[] = []
// Ce que rend le composant : une décision dessinée.
const SAVED_XML =
  '<definitions xmlns="https://www.omg.org/spec/DMN/20240513/MODEL/" ' +
  'xmlns:dmndi="https://www.omg.org/spec/DMN/20230324/DMNDI/" xmlns:dc="http://www.omg.org/spec/DMN/20180521/DC/" id="DMN-REMISE">' +
  '<dmndi:DMNDI><dmndi:DMNDiagram><dmndi:DMNShape dmnElementRef="Decision_1"><dc:Bounds x="160" y="100" width="180" height="80"/>' +
  '</dmndi:DMNShape></dmndi:DMNDiagram></dmndi:DMNDI></definitions>'

class FakeDmn extends HTMLElement {
  static last: FakeDmn | null = null
  delegates: Record<string, unknown> = {}
  opened: { xml: string; referencedObjects: unknown } | null = null
  added: DmnAddOptions[] = []
  openedDecisionId: string | undefined = undefined
  lastError: string | undefined = undefined
  originalVersion = '1.5'
  readOnly = false
  /** Le mode lu à l'ajout à la page (le vrai composant le lit à sa création). */
  readOnlyAtConnect: boolean | null = null
  connectedCallback() {
    FakeDmn.last = this
    this.readOnlyAtConnect = this.readOnly
  }
  setXml(xml: string, options: { referencedObjects?: unknown } = {}) {
    this.opened = { xml, referencedObjects: options.referencedObjects }
  }
  getXml() {
    return SAVED_XML
  }
  /** Chaque appel à l'API, dans l'ordre (la table refermée avant la pose). */
  calls: string[] = []
  addReferencedNode(options: DmnAddOptions) {
    this.calls.push('addReferencedNode')
    this.added.push(options)
    this.dispatchEvent(new Event('urban-dmn-change'))
    return `_${this.added.length}`
  }
  /** Les références que rend `references()` (posées avant l'ouverture). */
  static refs: { elementId: string; cle: string; type: string; nom: string }[] = []
  references() {
    return FakeDmn.refs
  }
  /** Chaque `setNodeStyle` (ticket 78636c31). */
  styled: [string, unknown][] = []
  setNodeStyle(elementId: string, style: unknown) {
    this.styled.push([elementId, style])
  }
  refreshReferencedNames() {
    return 0
  }
  /** Le nombre de décisions du modèle (posé avant l'ouverture de la page). */
  static decisions = 1
  /** `decisions()` lève (modèle illisible, ticket f797b23c critère 6). */
  static decisionsFail = false
  /** L'ouverture d'une table échoue (critère 8 du ticket a82fa90f). */
  static openFails = false
  selection: DmnSelectedElement[] = []
  getSummary() {
    return { decisions: FakeDmn.decisions, donneesEntree: 0, sourcesAutorite: 0, bkm: 0, references: [] }
  }
  // API de propriétés (ticket dd4e4967), juste de quoi montrer la grille de la page.
  getModelProperties() {
    return { nom: 'Remise', description: '', langageExpressionLibelle: 'FEEL', espaceDeNoms: 'urn:remise' }
  }
  getPropertyChoices() {
    return { typesDeDonnee: [], langagesExpression: [] }
  }
  getElementProperties(elementId: string) {
    const found = this.selection.find((e) => e.elementId === elementId)
    if (!found) throw new Error('element_inconnu')
    return { elementId, nature: found.nature, champs: ['nom'], nom: found.nom }
  }
  /** `Decision_1`…`Decision_n`, « Décision 1 »… ; la deuxième n'a pas encore de table. */
  decisions() {
    if (FakeDmn.decisionsFail) throw new Error('aucun_modele')
    return Array.from({ length: FakeDmn.decisions }, (_, i) => ({
      elementId: `Decision_${i + 1}`,
      nom: `Décision ${i + 1}`,
      aTable: i !== 1,
    }))
  }
  openCalls = 0
  /** L'id passé à chaque `openDecisionTable` (`undefined` : la première décision). */
  openedWith: (string | undefined)[] = []
  openDecisionTable(nodeId?: string) {
    this.openCalls += 1
    this.openedWith.push(nodeId)
    if (FakeDmn.openFails) return Promise.reject(new Error('table introuvable'))
    // Sans id, le vrai composant ouvre la première décision du modèle.
    const opened = nodeId ?? 'Decision_1'
    this.showTable(opened)
    return Promise.resolve(opened)
  }
  /** Ce qu'émet le vrai composant quand l'utilisateur change la sélection du schéma. */
  userSelects(selection: DmnSelectedElement[]) {
    this.selection = selection
    this.dispatchEvent(new CustomEvent('urban-dmn-selection', { detail: { selection } }))
  }
  /** Les clés passées à `select` (sélection demandée par l'hôte). */
  selected: string[] = []
  select(cle: string) {
    this.calls.push(`select ${cle}`)
    this.selected.push(cle)
    return true
  }
  closeDecisionTable() {
    this.calls.push('closeDecisionTable')
    this.showSchema()
  }
  // Ce que fait le vrai composant à chaque changement de vue (urban-dmn 0.1.1, `VIEW_EVENT`),
  // y compris pour un geste dans l'éditeur (« Back to Diagram »…).
  showTable(decisionId: string) {
    this.openedDecisionId = decisionId
    this.dispatchEvent(new CustomEvent('urban-dmn-view', { detail: { vue: 'table', decisionId } }))
  }
  showSchema() {
    this.openedDecisionId = undefined
    this.dispatchEvent(new CustomEvent('urban-dmn-view', { detail: { vue: 'schema' } }))
  }
  // Le standard d'export urban-* (urban-dmn 0.3.0, ticket 13c856d1) : ce que le composant
  // annonce, et ce que chaque élément a produit.
  static exports: { element: FakeDmn; format: string }[] = []
  getExportCapabilities() {
    const one = (id: string, genre: string, version: string, output = 'text') => ({
      id, label: id, mediaType: '', extension: id, output, scope: 'document', options: [],
      genres: [{ id: genre, label: genre }], versions: [{ id: version, label: version }],
    })
    return Promise.resolve({
      standard: '1',
      component: { name: 'urban-dmn', version: '0.3.0' },
      formats: [one('svg', 'drd', '1.1'), one('png', 'drd', '1.2', 'binary'), one('dmn', 'decision', '1.6')],
    })
  }
  exportDiagram(request: { format: string }) {
    FakeDmn.exports.push({ element: this, format: request.format })
    return Promise.resolve({
      format: request.format, genre: 'drd', version: '1.1', mediaType: 'image/svg+xml', filename: `remise.${request.format}`,
      content: '<svg xmlns="http://www.w3.org/2000/svg"/>', counts: { exported: { element: 1 }, skipped: {} }, warnings: [],
    })
  }
}

beforeAll(() => {
  customElements.define('urban-dmn', FakeDmn)
})

const BASE = '/api/spaces/s1/branches/b1/cartographie'
const ICON = '<svg viewBox="0 0 16 16"></svg>'
const REFERENCES = [
  { cle: 'DEC-REMISE', nom: 'Remise accordée', type: 'decision' },
  { cle: 'OBJ-CLIENT', nom: 'Client final', type: 'document-metier' },
]
references = REFERENCES

function summary(detail: boolean) {
  return {
    key: 'DMN-REMISE', name: 'Remise', path: 'cartographie/decisions/dmn-remise.dmn', errors: 0, readable: true, version: '1.5',
    detail_of: detail ? { key: 'DEC-REMISE', ref: 'decision/DEC-REMISE', name: 'Remise accordée', exists: true } : null,
    decisions: 1, inputs: 0, sources: 0, knowledge_models: 0, tables: 0, unattached_inputs: 0,
    preview: { boxes: [], links: [] }, dates: null, state: null, problems: [], content: XML,
  }
}
const OBJECTS = [
  ['DEC-REMISE', 'Remise accordée', 'BusinessProcess', 'decision', 'Décision', ['dmn']],
  ['OBJ-CLIENT', 'Client', 'BusinessObject', 'document-metier', 'Document métier', null],
  ['OBJ-PANIER', 'Panier', 'BusinessObject', 'document-metier', 'Document métier', null],
].map(([key, name, archimate, type, type_title, details]) => ({
  key, name, archimate, type, ref: `${type}/${key}`, type_title, details, excerpt: '', properties: [], relations: 0,
  is_relation: false, source: null, target: null, path: 'p', dates: null, state: null,
}))
const CATALOG = {
  archimate: '3.2', layers: [], base: [],
  types: [
    { name: 'BusinessObject', kind: 'element', label: 'Objet métier', layer: 'business', icon: ICON, attributes: [] },
    { name: 'BusinessProcess', kind: 'element', label: 'Processus', layer: 'business', icon: ICON, attributes: [] },
    { name: 'Access', kind: 'relation', label: 'Accès', layer: '', icon: ICON, attributes: [], verbs: { out: 'accède à', in: 'est accédé par' } },
  ],
}
const TOOLS = {
  detail_of: 'DEC-REMISE',
  groupes: [
    {
      id: 'lies',
      outils: [
        { cle: 'OBJ-CLIENT', nom: 'Client', type: 'document-metier', ref: 'document-metier/OBJ-CLIENT', element: 'inputData', icone: ICON, description: 'OBJ-CLIENT · Document métier' },
      ],
    },
    {
      id: 'autres',
      outils: [
        {
          cle: 'OBJ-PANIER', nom: 'Panier', type: 'document-metier', ref: 'document-metier/OBJ-PANIER', element: 'inputData', icone: ICON,
          description: 'OBJ-PANIER · Document métier',
          relation_manquante: {
            relation: 'Access', source: 'decision/DEC-REMISE', source_name: 'Remise accordée',
            target: 'document-metier/OBJ-PANIER', target_name: 'Panier',
          },
        },
      ],
    },
  ],
}

type Call = { method: string; path: string; body?: string }

function setup(
  options: {
    capabilities?: string[]
    detail?: boolean
    saveRefused?: boolean
    /** La liste des clichés de la décision (ticket acbc47fe). */
    snapshots?: Record<string, unknown>
  } = {},
) {
  const calls: Call[] = []
  const capabilities = options.capabilities ?? ['cartographie:read', 'cartographie:write']
  let detail = options.detail ?? true
  FakeDmn.last = null
  FakeDmn.exports = []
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
      else if (p === `${BASE}/objets/decision/DEC-REMISE/relations-permises`) {
        body = {
          archimate: ['Access', 'Association'],
          types: [{ slug: 'acces', title: 'Accès', archimate: 'Access', object_schema: { type: 'object' }, type_schema: {} }],
        }
      } else if (p === `${BASE}/decisions/DMN-REMISE` && method === 'PUT') {
        if (options.saveRefused) {
          status = 400
          body = {
            error: 'carto_decision_invalid',
            error_args: { key: 'DMN-REMISE', problems: [{ code: 'decision_reference_unknown', detail: 'OBJ-ABSENT', field: '_1' }] },
          }
        } else body = { ...summary(detail), version: '1.6', revision: 'draft:2' }
      } else if (p === `${BASE}/decisions/DMN-REMISE/rattacher`) {
        detail = true
        body = { ...summary(true), revision: 'draft:2' }
      } else if (p === `${BASE}/decisions/DMN-REMISE`) body = summary(detail)
      else if (p === `${BASE}/decisions/DMN-REMISE/contenu`) body = { key: 'DMN-REMISE', content: XML, references, styles: STYLES }
      else if (p === `${BASE}/decisions/DMN-REMISE/outils`) body = detail ? TOOLS : { detail_of: null, groupes: [] }
      else if (p === `${BASE}/decisions/DMN-REMISE/rattachables`) {
        // Triés par nom, comme le serveur ; Panier n'est pas relié à l'objet détaillé.
        const tools = [...TOOLS.groupes[0].outils, ...TOOLS.groupes[1].outils]
        body = { element: 'inputData', objets: detail ? tools : tools.map((t) => ({ ...t, relation_manquante: undefined })) }
      } else if (p === '/api/spaces/s1/branches/b1/cliches') body = options.snapshots ?? {}
      return Promise.resolve({ ok: status < 400, status, text: () => Promise.resolve(JSON.stringify(body)) })
    }),
  )
  render(
    <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
      <MemoryRouter initialEntries={['/cartographie/decisions/DMN-REMISE']}>
        <Routes>
          <Route path="/cartographie/decisions/:key" element={<CartoDecisionPage />} />
        </Routes>
      </MemoryRouter>
    </QueryClientProvider>,
  )
  return calls
}

afterEach(() => {
  vi.unstubAllGlobals()
  FakeDmn.decisions = 1
  FakeDmn.decisionsFail = false
  FakeDmn.refs = []
  STYLES = {}
  references = REFERENCES
  FakeDmn.openFails = false
})

async function editor(): Promise<FakeDmn> {
  await waitFor(() => expect(FakeDmn.last?.opened ?? null).not.toBeNull())
  return FakeDmn.last!
}

/** L'éditeur ouvert et la page à jour (la boîte à outils devient utilisable) : un geste
 * dans l'éditeur ne peut pas arriver avant. */
async function readyEditor(): Promise<FakeDmn> {
  const element = await editor()
  await waitFor(() => expect(screen.getByRole('button', { name: 'Poser Client (Donnée d’entrée)' })).toBeEnabled())
  return element
}

describe('Cartographie — ouvrir et enregistrer une décision (ticket 370d1409)', () => {
  it('le composant reçoit le XML tel quel et les objets référencés avec leur nom à jour (critère 3)', async () => {
    setup()
    const element = await editor()
    expect(element.opened).toEqual({ xml: XML, referencedObjects: REFERENCES })
    expect(screen.getByRole('link', { name: 'Remise accordée' })).toHaveAttribute('href', '/cartographie/objets/decision/DEC-REMISE')
    expect(screen.getByText('Fichier en DMN 1.5 : l’éditeur l’enregistre en DMN 1.6.')).toBeInTheDocument()
  })

  it('boîte à outils : poser « Client », lié à la décision, crée une donnée d’entrée rattachée, sans avertissement (critère 1)', async () => {
    setup()
    const element = await editor()
    const linked = await screen.findByRole('region', { name: 'Liés à la décision' })
    expect(within(screen.getByRole('complementary', { name: 'Boîte à outils' })).getByText('Autres objets de l’espace')).toBeInTheDocument()
    const user = userEvent.setup()
    await user.click(within(linked).getByRole('button', { name: 'Poser Client (Donnée d’entrée)' }))
    // Sans position : le composant pose au centre de la vue ; l'élément rendu est
    // sélectionné (ticket b1b519cc).
    expect(element.added).toEqual([{ cle: 'OBJ-CLIENT', type: 'document-metier', kind: 'inputData', nom: 'Client' }])
    expect(element.calls).toEqual(['addReferencedNode', 'select _1'])
    expect(screen.queryByRole('status')).not.toBeInTheDocument()
    expect(screen.getByText('modifié, non enregistré')).toBeInTheDocument()
  })

  it('poser un objet non relié : avertissement et « Créer la relation » pré-remplie en Accès (critère 2)', async () => {
    const calls = setup()
    const element = await editor()
    const user = userEvent.setup()
    await user.click(await screen.findByRole('button', { name: 'Poser Panier (Donnée d’entrée)' }))
    expect(element.added.map((a) => a.cle)).toEqual(['OBJ-PANIER'])
    const warning = await screen.findByRole('status')
    expect(warning).toHaveTextContent('Panier n’est pas accédé par Remise accordée')
    await user.click(within(warning).getByRole('button', { name: 'Créer la relation' }))
    const dialog = await screen.findByRole('dialog', { name: 'Nouvelle relation' })
    expect(within(dialog).getAllByText('DEC-REMISE').length).toBeGreaterThan(0)
    expect(within(dialog).getAllByText('OBJ-PANIER').length).toBeGreaterThan(0)
    await waitFor(() =>
      expect(calls.some((c) => c.path.includes('/objets/decision/DEC-REMISE/relations-permises?cible=document-metier%2FOBJ-PANIER'))).toBe(true),
    )
  })

  it('enregistrer : le XML rendu par le composant part au serveur (critère 4)', async () => {
    const calls = setup()
    await editor()
    const user = userEvent.setup()
    await user.click(await screen.findByRole('button', { name: 'Poser Client (Donnée d’entrée)' }))
    await user.click(screen.getByRole('button', { name: 'Enregistrer' }))
    await waitFor(() => expect(calls.some((c) => c.method === 'PUT')).toBe(true))
    const put = calls.find((c) => c.method === 'PUT')!
    expect(put.path).toBe(`${BASE}/decisions/DMN-REMISE`)
    expect(JSON.parse(put.body!)).toEqual({ content: SAVED_XML })
    await waitFor(() => expect(screen.queryByText('modifié, non enregistré')).not.toBeInTheDocument())
  })

  it('enregistrer refusé : les problèmes sont nommés, rien n’est perdu (critère 4)', async () => {
    setup({ saveRefused: true })
    await editor()
    const user = userEvent.setup()
    await user.click(await screen.findByRole('button', { name: 'Poser Client (Donnée d’entrée)' }))
    await user.click(screen.getByRole('button', { name: 'Enregistrer' }))
    expect(await screen.findByText(/OBJ-ABSENT/)).toBeInTheDocument()
    expect(screen.getByText('modifié, non enregistré')).toBeInTheDocument()
  })

  it('le sélecteur passe du schéma à la table de la décision', async () => {
    setup()
    const element = await editor()
    const user = userEvent.setup()
    await user.click(screen.getByRole('button', { name: 'Table' }))
    await waitFor(() => expect(element.openedDecisionId).toBe('Decision_1'))
    await user.click(screen.getByRole('button', { name: 'Schéma' }))
    expect(element.openedDecisionId).toBeUndefined()
  })

  it('décision non rattachée : proposer d’abord l’objet détaillé, « Continuer sans » ouvre l’éditeur', async () => {
    setup({ detail: false })
    const prompt = await screen.findByRole('region', { name: 'Rattacher cette décision à un objet de la cartographie' })
    expect(FakeDmn.last).toBeNull()
    const user = userEvent.setup()
    await user.click(within(prompt).getByRole('button', { name: 'Continuer sans' }))
    await editor()
  })

  it('qui peut modifier : l’éditeur n’est pas en lecture seule (ticket 9bdd5298, critère 6)', async () => {
    setup()
    const element = await editor()
    expect(element.readOnlyAtConnect).toBe(false)
    expect(await screen.findByRole('button', { name: 'Poser Client (Donnée d’entrée)' })).toBeInTheDocument()
  })
})

describe('Cartographie — exposer une décision sur un site tiers (ticket acbc47fe)', () => {
  const LIST = { genre: 'decisions', key: 'DMN-REMISE', published: true, fingerprint: 'a'.repeat(64), draft_changed: false }

  it('avec le droit d’exposer : le bouton et la liste des clichés de la décision', async () => {
    const calls = setup({ snapshots: { ...LIST, can_expose: true, items: [] } })
    await editor()
    expect(await screen.findByRole('button', { name: 'Exposer sur un site tiers' })).toBeEnabled()
    expect(screen.getByRole('button', { name: 'Clichés exposés (0)' })).toBeInTheDocument()
    const query = new URLSearchParams(calls.find((c) => c.path.includes('/cliches?'))!.path.split('?')[1])
    expect([query.get('genre'), query.get('cle')]).toEqual(['decisions', 'DMN-REMISE'])
  })

  it('sans le droit, sans cliché : ni bouton ni liste', async () => {
    const calls = setup({ snapshots: { ...LIST, can_expose: false, items: [] } })
    await editor()
    await waitFor(() => expect(calls.some((c) => c.path.includes('/cliches?'))).toBe(true))
    expect(screen.queryByRole('button', { name: 'Exposer sur un site tiers' })).not.toBeInTheDocument()
    expect(screen.queryByRole('button', { name: /Clichés exposés/ })).not.toBeInTheDocument()
  })
})

describe('Cartographie — sélecteur « Schéma / Table » d’accord avec l’éditeur (ticket 4087580f)', () => {
  const pressed = (name: string) => screen.getByRole('button', { name }).getAttribute('aria-pressed')

  it('« Back to Diagram » dans l’éditeur : le sélecteur passe sur « Schéma » (critère 1)', async () => {
    setup()
    const element = await readyEditor()
    const user = userEvent.setup()
    await user.click(screen.getByRole('button', { name: 'Table' }))
    await waitFor(() => expect(element.openedDecisionId).toBe('Decision_1'))
    act(() => element.showSchema())
    await waitFor(() => expect(pressed('Schéma')).toBe('true'))
    expect(pressed('Table')).toBe('false')
  })

  it('table ouverte par un geste dans l’éditeur : le sélecteur passe sur « Table », sans rouvrir la première décision (critères 2 et 3)', async () => {
    setup()
    const element = await readyEditor()
    act(() => element.showTable('Decision_2'))
    await waitFor(() => expect(pressed('Table')).toBe('true'))
    expect(element.openCalls).toBe(0)
    expect(element.openedDecisionId).toBe('Decision_2')
  })

  it('cliquer sur le sélecteur : une seule ouverture, pas de retour parasite (critère 3)', async () => {
    setup()
    const element = await readyEditor()
    const user = userEvent.setup()
    await user.click(screen.getByRole('button', { name: 'Table' }))
    await waitFor(() => expect(pressed('Table')).toBe('true'))
    expect(element.openCalls).toBe(1)
    await user.click(screen.getByRole('button', { name: 'Schéma' }))
    await waitFor(() => expect(pressed('Schéma')).toBe('true'))
    expect(element.openedDecisionId).toBeUndefined()
    expect(element.openCalls).toBe(1)
  })

  it('un changement de vue ne marque jamais « modifié » (critère 4)', async () => {
    setup()
    const element = await readyEditor()
    act(() => element.showTable('Decision_2'))
    act(() => element.showSchema())
    await waitFor(() => expect(pressed('Schéma')).toBe('true'))
    expect(screen.queryByText('modifié, non enregistré')).not.toBeInTheDocument()
  })

  it('poser un objet ramène au schéma, et le sélecteur l’indique (critère 5)', async () => {
    setup()
    const element = await readyEditor()
    act(() => element.showTable('Decision_2'))
    await waitFor(() => expect(pressed('Table')).toBe('true'))
    const user = userEvent.setup()
    await user.click(await screen.findByRole('button', { name: 'Poser Client (Donnée d’entrée)' }))
    await waitFor(() => expect(pressed('Schéma')).toBe('true'))
    expect(element.openedDecisionId).toBeUndefined()
    // Refermée AVANT la pose : table ouverte, le composant n'a pas de centre de vue
    // (ticket b1b519cc, critère 3).
    expect(element.calls.slice(-3)).toEqual(['closeDecisionTable', 'addReferencedNode', 'select _1'])
  })
})

describe('Cartographie — rattacher après coup un élément de la décision (ticket 1112c0c0)', () => {
  type Attach = (context: { elementId: string; kind: string; reference?: { cle: string } }) => Promise<unknown>
  const attachOf = (element: FakeDmn) => element.delegates.attach as Attach | undefined

  it('la commande ouvre la fenêtre de choix des objets proposés, triés par nom (critère 1)', async () => {
    const calls = setup()
    const element = await readyEditor()
    const attach = attachOf(element)
    expect(attach).toBeDefined()
    void attach!({ elementId: 'InputData_1', kind: 'inputData' })
    const dialog = await screen.findByRole('dialog', { name: 'Rattacher l’élément à un objet' })
    expect(within(dialog).getAllByRole('option').map((o) => o.textContent)).toEqual(['ClientOBJ-CLIENT', 'PanierOBJ-PANIER'])
    expect(calls.some((c) => c.path.endsWith('/rattachables?element=inputData'))).toBe(true)
  })

  it.each(['decision', 'bkm'])('« Rattacher » sur une %s : la nature part telle quelle au serveur (ticket 99d61588)', async (kind) => {
    const calls = setup()
    const element = await readyEditor()
    void attachOf(element)!({ elementId: 'Decision_1', kind })
    await screen.findByRole('dialog', { name: 'Rattacher l’élément à un objet' })
    expect(calls.some((c) => c.path.endsWith(`/rattachables?element=${kind}`))).toBe(true)
  })

  it('choisir « Client » : le composant reçoit la référence et le nom ; « modifié », sans avertissement (critères 2 et 5)', async () => {
    setup()
    const element = await readyEditor()
    const answer = attachOf(element)!({ elementId: 'InputData_1', kind: 'inputData' })
    const dialog = await screen.findByRole('dialog', { name: 'Rattacher l’élément à un objet' })
    const user = userEvent.setup()
    await user.click(within(dialog).getByRole('option', { name: /Client/ }))
    await user.click(within(dialog).getByRole('button', { name: 'Rattacher' }))
    await expect(answer).resolves.toEqual({ cle: 'OBJ-CLIENT', type: 'document-metier', nom: 'Client' })
    expect(await screen.findByText('modifié, non enregistré')).toBeInTheDocument()
    expect(screen.queryByRole('button', { name: 'Créer la relation' })).not.toBeInTheDocument()
  })

  it('l’objet actuel est indiqué ; annuler ne change rien (critère 4)', async () => {
    setup()
    const element = await readyEditor()
    const answer = attachOf(element)!({ elementId: 'InputData_1', kind: 'inputData', reference: { cle: 'OBJ-PANIER' } })
    const dialog = await screen.findByRole('dialog', { name: 'Rattacher l’élément à un objet' })
    expect(within(dialog).getByRole('option', { name: /Panier/ })).toHaveAttribute('aria-selected', 'true')
    const user = userEvent.setup()
    await user.click(within(dialog).getByRole('button', { name: 'Annuler' }))
    await expect(answer).resolves.toBeNull()
    expect(screen.queryByText('modifié, non enregistré')).not.toBeInTheDocument()
  })

  it('objet non relié à l’objet détaillé : avertissement et « Créer la relation » pré-remplie (critère 5)', async () => {
    setup()
    const element = await readyEditor()
    void attachOf(element)!({ elementId: 'InputData_1', kind: 'inputData' })
    const dialog = await screen.findByRole('dialog', { name: 'Rattacher l’élément à un objet' })
    const user = userEvent.setup()
    await user.click(within(dialog).getByRole('option', { name: /Panier/ }))
    await user.click(within(dialog).getByRole('button', { name: 'Rattacher' }))
    const warning = await screen.findByRole('status')
    expect(warning).toHaveTextContent('Panier')
    expect(within(warning).getByRole('button', { name: 'Créer la relation' })).toBeInTheDocument()
  })

  it('décision non rattachée (« Continuer sans ») : pas d’avertissement (critère 5)', async () => {
    setup({ detail: false })
    const prompt = await screen.findByRole('region', { name: 'Rattacher cette décision à un objet de la cartographie' })
    const user = userEvent.setup()
    await user.click(within(prompt).getByRole('button', { name: 'Continuer sans' }))
    const element = await editor()
    void attachOf(element)!({ elementId: 'InputData_1', kind: 'inputData' })
    const dialog = await screen.findByRole('dialog', { name: 'Rattacher l’élément à un objet' })
    await user.click(within(dialog).getByRole('option', { name: /Panier/ }))
    await user.click(within(dialog).getByRole('button', { name: 'Rattacher' }))
    await waitFor(() => expect(screen.queryByRole('dialog', { name: 'Rattacher l’élément à un objet' })).not.toBeInTheDocument())
    expect(screen.queryByRole('status')).not.toBeInTheDocument()
  })

  it('sans le droit d’écrire : pas de délégué, donc pas de commande « Rattacher » (critère 6)', async () => {
    setup({ capabilities: ['cartographie:read'] })
    const element = await editor()
    expect(attachOf(element)).toBeUndefined()
  })
})

describe('Cartographie — décision en lecture seule (ticket 9bdd5298)', () => {
  const READER = ['cartographie:read']

  it('l’éditeur s’ouvre en lecture seule, posée avant l’ajout à la page, avec les noms à jour (critère 1)', async () => {
    const calls = setup({ capabilities: READER })
    const element = await editor()
    expect(element.readOnlyAtConnect).toBe(true)
    expect(element.opened).toEqual({ xml: XML, referencedObjects: REFERENCES })
    expect(screen.getByText('lecture seule')).toBeInTheDocument()
    // Pas de boîte à outils : ses objets ne sont pas demandés.
    expect(calls.some((c) => c.path.includes('/outils'))).toBe(false)
  })

  it('le motif de trait réglé par type est réappliqué aussi en lecture seule (urban-dmn 3.0.1)', async () => {
    STYLES = { 'document-metier': { fond: '#fff4cc', trait: '#c9a400', motif: 'dotted' } }
    FakeDmn.refs = [{ elementId: 'Input_1', cle: 'OBJ-CLIENT', type: 'document-metier', nom: 'Client' }]
    setup({ capabilities: READER })
    const element = await editor()
    // Le motif seul, jamais les couleurs : le composant les refuse en lecture seule.
    await waitFor(() => expect(element.styled).toEqual([['Input_1', { traitStyle: 'dotted' }]]))
  })

  it('ni boîte à outils, ni « Enregistrer », ni rattachement (critère 2)', async () => {
    setup({ capabilities: READER })
    await editor()
    expect(screen.queryByRole('button', { name: /^Poser / })).not.toBeInTheDocument()
    expect(screen.queryByRole('button', { name: 'Enregistrer' })).not.toBeInTheDocument()
    expect(screen.queryByRole('button', { name: 'Changer l’objet détaillé…' })).not.toBeInTheDocument()
    expect(screen.queryByRole('button', { name: 'Rattacher…' })).not.toBeInTheDocument()
  })

  it('« Exporter… » : ouvert à qui peut lire ; le fichier vient du composant, pas de l’éditeur affiché (ticket 13c856d1)', async () => {
    setup({ capabilities: READER })
    const shown = await editor()
    const user = userEvent.setup()
    await user.click(screen.getByRole('button', { name: 'Exporter…' }))
    const dialog = await screen.findByRole('dialog', { name: 'Exporter la décision « Remise »' })
    // Le fichier porte la clé de la décision, pas le nom que propose le composant (`remise.svg`).
    expect(await within(dialog).findByRole('button', { name: 'Télécharger dmn-remise.svg' })).toBeInTheDocument()
    expect(within(within(dialog).getByLabelText('Format')).getAllByRole('option').map((o) => o.textContent)).toEqual(['SVG', 'PNG', 'DMN (XML)'])
    // Un élément à part, chargé avec le fichier enregistré et jamais mis dans la page :
    // l'éditeur affiché n'est pas touché.
    expect(FakeDmn.exports.map((e) => e.format)).toEqual(['svg'])
    expect(FakeDmn.exports[0].element).not.toBe(shown)
    expect(FakeDmn.exports[0].element.opened).toEqual({ xml: XML, referencedObjects: REFERENCES })
    expect(FakeDmn.exports[0].element.readOnlyAtConnect).toBeNull()
    expect(FakeDmn.last).toBe(shown)
    await user.click(within(dialog).getAllByRole('button', { name: 'Fermer' })[0])
    expect(screen.queryByRole('dialog')).not.toBeInTheDocument()
  })

  it('décision non rattachée : pas de proposition, l’éditeur s’ouvre directement (critère 2)', async () => {
    setup({ capabilities: READER, detail: false })
    const element = await editor()
    expect(element.readOnlyAtConnect).toBe(true)
    expect(screen.queryByRole('region', { name: 'Rattacher cette décision à un objet de la cartographie' })).not.toBeInTheDocument()
  })

  it('le sélecteur « Schéma / Table » fonctionne (critère 3)', async () => {
    setup({ capabilities: READER })
    const element = await editor()
    const user = userEvent.setup()
    await user.click(screen.getByRole('button', { name: 'Table' }))
    await waitFor(() => expect(element.openedDecisionId).toBe('Decision_1'))
    await user.click(screen.getByRole('button', { name: 'Schéma' }))
    expect(element.openedDecisionId).toBeUndefined()
  })

  it('jamais « modifié, non enregistré » (critère 4)', async () => {
    setup({ capabilities: READER })
    const element = await editor()
    act(() => element.dispatchEvent(new Event('urban-dmn-change')))
    await waitFor(() => expect(screen.queryByText('modifié, non enregistré')).not.toBeInTheDocument())
  })
})

// Ticket cfd71bdf : une clé n'est unique que dans son type ; le nom d'un objet rattaché se
// cherchait par la clé seule, et deux éléments rattachés à `application/CRM` et
// `objet-metier/CRM` prenaient le nom du premier.
describe('Cartographie — noms des objets rattachés de même clé (ticket cfd71bdf)', () => {
  const CRM = [
    { cle: 'CRM', nom: 'CRM', type: 'application' },
    { cle: 'CRM', nom: 'Fiche client CRM', type: 'objet-metier' },
  ]
  type ResolveName = (ref: { cle: string; type?: string }) => string | undefined
  type Search = (text: string, candidates: unknown[]) => Promise<string[]>

  it('resolveObjectName rend le nom de l’objet de ce type (critère 1)', async () => {
    references = CRM
    setup()
    const element = await editor()
    const resolve = element.delegates.resolveObjectName as ResolveName
    expect(resolve({ cle: 'CRM', type: 'objet-metier' })).toBe('Fiche client CRM')
    expect(resolve({ cle: 'CRM', type: 'application' })).toBe('CRM')
  })

  it('la recherche trouve un élément rattaché par le nom de l’objet de son type (critère 3)', async () => {
    references = CRM
    setup()
    const element = await editor()
    const search = element.delegates.search as Search
    const candidate = { cle: 'CRM', id: 'objet-metier/CRM', libelle: 'Donnée client', trouve: false, rattache: true, objet: { cle: 'CRM', type: 'objet-metier', nom: 'ancien nom' } }
    expect(await search('fiche', [candidate])).toEqual(['objet-metier/CRM'])
  })

  // urban-dmn 3.1.0 : deux éléments rattachés à des objets de même clé et de types différents
  // sont deux candidats, d'identifiants `type/CLÉ` distincts. La recherche garde celui dont
  // l'objet porte le nom cherché, et pas l'autre : la clé seule les garderait tous les deux.
  it('la recherche distingue deux objets de même clé par leur identifiant type/CLÉ (critère 3)', async () => {
    references = CRM
    setup()
    const element = await editor()
    const search = element.delegates.search as Search
    const candidates = [
      { cle: 'CRM', id: 'application/CRM', libelle: 'Logiciel', trouve: false, rattache: true, objet: { cle: 'CRM', type: 'application' } },
      { cle: 'CRM', id: 'objet-metier/CRM', libelle: 'Donnée', trouve: false, rattache: true, objet: { cle: 'CRM', type: 'objet-metier' } },
    ]
    expect(await search('fiche', candidates)).toEqual(['objet-metier/CRM'])
  })
})

describe('Cartographie — style des formes réglé par type (ticket 78636c31)', () => {
  it('à la pose, le composant reçoit le style du type ; à l’ouverture, le motif de trait est réappliqué', async () => {
    STYLES = { 'document-metier': { fond: '#fff4cc', trait: '#c9a400', motif: 'dashed' } }
    FakeDmn.refs = [
      { elementId: 'Input_1', cle: 'OBJ-CLIENT', type: 'document-metier', nom: 'Client' },
      { elementId: 'Know_1', cle: 'PRI-REGLE', type: 'principe', nom: 'Règle' },
    ]
    setup()
    const element = await readyEditor()
    type Resolve = (ref: { cle: string; type?: string; kind: string }) => unknown
    const resolve = element.delegates.resolveNodeStyle as Resolve
    expect(resolve({ cle: 'OBJ-CLIENT', type: 'document-metier', kind: 'inputData' })).toEqual({
      fond: '#fff4cc',
      trait: '#c9a400',
      traitStyle: 'dashed',
    })
    expect(resolve({ cle: 'PRI-REGLE', type: 'principe', kind: 'knowledgeSource' })).toBeUndefined()
    // Seul le motif (pas les couleurs, déjà dans le fichier) : rien ne devient « modifié ».
    expect(element.styled).toEqual([['Input_1', { traitStyle: 'dashed' }]])
    expect(screen.queryByText('modifié, non enregistré')).not.toBeInTheDocument()
  })
})

describe('Cartographie — grille de propriétés d’une décision (ticket dd4e4967)', () => {
  const grid = () => screen.getByRole('complementary', { name: 'Propriétés' })

  it('à droite de l’éditeur : le modèle, puis l’élément sélectionné, puis le modèle à la désélection', async () => {
    setup()
    const element = await readyEditor()
    expect(within(grid()).getByRole('region', { name: 'Propriétés du modèle' })).toBeInTheDocument()
    act(() => element.userSelects([{ elementId: 'Decision_T', nature: 'decision', nom: 'Tarif' }]))
    expect(within(grid()).getByRole('region', { name: 'Propriétés de Tarif' })).toBeInTheDocument()
    act(() => element.userSelects([]))
    expect(within(grid()).getByRole('region', { name: 'Propriétés du modèle' })).toBeInTheDocument()
  })

  it('lecture seule : la grille est là, sans édition', async () => {
    setup({ capabilities: ['cartographie:read'] })
    await editor()
    const model = await within(grid()).findByRole('region', { name: 'Propriétés du modèle' })
    expect(within(model).queryByRole('button', { name: /^Modifier / })).not.toBeInTheDocument()
  })
})

describe('Cartographie — « Table » ouvre la décision sélectionnée (ticket a82fa90f)', () => {
  const pressed = (name: string) => screen.getByRole('button', { name }).getAttribute('aria-pressed')
  const decision = (elementId: string, nom: string): DmnSelectedElement => ({ elementId, nature: 'decision', nom })
  const ELIGIBILITE = decision('Decision_E', 'Éligibilité')
  const TARIF = decision('Decision_T', 'Tarif')
  const INPUT = { elementId: 'InputData_1', nature: 'inputData', nom: 'Client' }

  it('« Tarif » sélectionnée parmi deux décisions : sa table s’ouvre (critère 1)', async () => {
    FakeDmn.decisions = 2
    setup()
    const element = await readyEditor()
    act(() => element.userSelects([TARIF]))
    await userEvent.setup().click(screen.getByRole('button', { name: 'Table' }))
    await waitFor(() => expect(pressed('Table')).toBe('true'))
    expect(element.openedWith).toEqual(['Decision_T'])
    expect(element.openedDecisionId).toBe('Decision_T')
  })

  it('une seule décision, rien de sélectionné : sa table s’ouvre sans question (critère 2)', async () => {
    setup()
    const element = await readyEditor()
    await userEvent.setup().click(screen.getByRole('button', { name: 'Table' }))
    await waitFor(() => expect(pressed('Table')).toBe('true'))
    expect(element.openedWith).toEqual(['Decision_1'])
    expect(screen.queryByRole('dialog')).not.toBeInTheDocument()
  })

  it('trois décisions, une Input Data sélectionnée : toutes les décisions sont proposées ; choisir ouvre sa table (ticket f797b23c, critère 1)', async () => {
    FakeDmn.decisions = 3
    setup()
    const element = await readyEditor()
    act(() => element.userSelects([INPUT]))
    const user = userEvent.setup()
    await user.click(screen.getByRole('button', { name: 'Table' }))
    const dialog = await screen.findByRole('dialog', { name: 'Quelle décision ouvrir ?' })
    expect(within(dialog).getByText(/Le modèle contient plusieurs décisions/)).toBeInTheDocument()
    expect(pressed('Schéma')).toBe('true')
    expect(element.openCalls).toBe(0)
    const names = within(dialog).getAllByRole('listitem').map((li) => li.textContent)
    // La deuxième n'a pas encore de table : proposée quand même, avec un repère (critère 5).
    expect(names).toEqual(['Décision 1Decision_1', 'Décision 2Decision_2sans table', 'Décision 3Decision_3'])
    await user.click(within(dialog).getByRole('button', { name: /Décision 3/ }))
    await waitFor(() => expect(pressed('Table')).toBe('true'))
    expect(element.openedWith).toEqual(['Decision_3'])
  })

  it('plusieurs décisions, rien de sélectionné : annuler laisse le schéma (ticket f797b23c, critère 3)', async () => {
    FakeDmn.decisions = 2
    setup()
    const element = await readyEditor()
    const user = userEvent.setup()
    await user.click(screen.getByRole('button', { name: 'Table' }))
    const dialog = await screen.findByRole('dialog', { name: 'Quelle décision ouvrir ?' })
    await user.click(within(dialog).getByRole('button', { name: 'Annuler' }))
    expect(screen.queryByRole('dialog')).not.toBeInTheDocument()
    expect(element.openCalls).toBe(0)
    expect(pressed('Schéma')).toBe('true')
  })

  it('décisions illisibles : repli sur l’ouverture sans id, sans erreur (ticket f797b23c, critère 6)', async () => {
    FakeDmn.decisions = 2
    setup()
    const element = await readyEditor()
    FakeDmn.decisionsFail = true
    await userEvent.setup().click(screen.getByRole('button', { name: 'Table' }))
    await waitFor(() => expect(pressed('Table')).toBe('true'))
    expect(element.openedWith).toEqual([undefined])
    expect(screen.queryByRole('dialog')).not.toBeInTheDocument()
  })

  it('une Input Data sélectionnée compte comme aucune décision sélectionnée (critère 4)', async () => {
    setup()
    const element = await readyEditor()
    act(() => element.userSelects([INPUT]))
    await userEvent.setup().click(screen.getByRole('button', { name: 'Table' }))
    await waitFor(() => expect(pressed('Table')).toBe('true'))
    expect(element.openedWith).toEqual(['Decision_1'])
  })

  it('sélection multiple avec une seule décision : sa table (critère 5)', async () => {
    FakeDmn.decisions = 2
    setup()
    const element = await readyEditor()
    act(() => element.userSelects([INPUT, ELIGIBILITE]))
    await userEvent.setup().click(screen.getByRole('button', { name: 'Table' }))
    await waitFor(() => expect(element.openedDecisionId).toBe('Decision_E'))
    expect(element.openedWith).toEqual(['Decision_E'])
  })

  it('plusieurs décisions sélectionnées : la liste ne propose qu’elles ; choisir ouvre sa table (critères 3 et 5)', async () => {
    FakeDmn.decisions = 3
    setup()
    const element = await readyEditor()
    act(() => element.userSelects([ELIGIBILITE, INPUT, TARIF]))
    const user = userEvent.setup()
    await user.click(screen.getByRole('button', { name: 'Table' }))
    const dialog = await screen.findByRole('dialog', { name: 'Quelle décision ouvrir ?' })
    expect(pressed('Schéma')).toBe('true')
    const names = within(dialog).getAllByRole('listitem').map((li) => li.textContent)
    expect(names).toEqual(['ÉligibilitéDecision_E', 'TarifDecision_T'])
    await user.click(within(dialog).getByRole('button', { name: /Éligibilité/ }))
    await waitFor(() => expect(pressed('Table')).toBe('true'))
    expect(element.openedWith).toEqual(['Decision_E'])
    expect(screen.queryByRole('dialog')).not.toBeInTheDocument()
  })

  it('annuler la question laisse le schéma affiché (critère 3)', async () => {
    FakeDmn.decisions = 2
    setup()
    const element = await readyEditor()
    act(() => element.userSelects([ELIGIBILITE, TARIF]))
    const user = userEvent.setup()
    await user.click(screen.getByRole('button', { name: 'Table' }))
    const dialog = await screen.findByRole('dialog', { name: 'Quelle décision ouvrir ?' })
    await user.click(within(dialog).getByRole('button', { name: 'Annuler' }))
    expect(screen.queryByRole('dialog')).not.toBeInTheDocument()
    expect(element.openCalls).toBe(0)
    expect(pressed('Schéma')).toBe('true')
  })

  it('aucune décision dans le modèle : « Table » désactivé, l’infobulle dit pourquoi (critère 6)', async () => {
    FakeDmn.decisions = 0
    setup()
    await readyEditor()
    const table = screen.getByRole('button', { name: 'Table' })
    expect(table).toBeDisabled()
    expect(table).toHaveAttribute('title', 'Le modèle ne contient aucune décision : il n’y a pas de table à ouvrir.')
  })

  it('le nombre de décisions suit les modifications du modèle (critère 6)', async () => {
    FakeDmn.decisions = 0
    setup()
    const element = await readyEditor()
    expect(screen.getByRole('button', { name: 'Table' })).toBeDisabled()
    FakeDmn.decisions = 1
    act(() => element.dispatchEvent(new Event('urban-dmn-change')))
    await waitFor(() => expect(screen.getByRole('button', { name: 'Table' })).toBeEnabled())
  })

  it('deux décisions de même nom : la liste les distingue par leur id (critère 7)', async () => {
    FakeDmn.decisions = 2
    setup()
    const element = await readyEditor()
    act(() => element.userSelects([decision('Decision_A', 'Tarif'), decision('Decision_B', 'Tarif')]))
    await userEvent.setup().click(screen.getByRole('button', { name: 'Table' }))
    const dialog = await screen.findByRole('dialog', { name: 'Quelle décision ouvrir ?' })
    expect(within(dialog).getByText('Decision_A')).toBeInTheDocument()
    expect(within(dialog).getByText('Decision_B')).toBeInTheDocument()
  })

  it('erreur du composant à l’ouverture : message affiché, le schéma reste (critère 8)', async () => {
    FakeDmn.openFails = true
    setup()
    const element = await readyEditor()
    act(() => element.userSelects([TARIF]))
    await userEvent.setup().click(screen.getByRole('button', { name: 'Table' }))
    expect(await screen.findByText(/table introuvable/)).toBeInTheDocument()
    await waitFor(() => expect(pressed('Schéma')).toBe('true'))
    expect(element.openedDecisionId).toBeUndefined()
  })
})

describeWorkStretch('la page d’une décision', 'Actions de la décision', '← Décisions', () => setup({ detail: true }), editor)
