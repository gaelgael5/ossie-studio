import { render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { MemoryRouter, Route, Routes, useLocation } from 'react-router-dom'
import { afterEach, beforeAll, beforeEach, describe, expect, it, vi } from 'vitest'
import { BackLink } from '../navigation/origin'
import { DocumentationPage } from './DocumentationPage'

// Ticket 47ee3580 : un diagramme d'un thème (modèle, processus, décision, séquence) se
// montre dans le volet de la Documentation, en lecture seule, avec les éditeurs des écrans
// d'édition ; un crayon y mène pour qui a le droit d'écrire dans la cartographie.

vi.mock('../workspace', () => ({ useWorkspace: () => ({ spaceId: 's1', branchId: 'b1' }) }))
// Les vrais composants sont servis par le backend : des éléments de remplacement gardent ce
// qu'Ossie leur passe (comme les tests des écrans d'édition).
vi.mock('../cartographie/urbanArchimate', async (importOriginal) => ({
  ...(await importOriginal<typeof import('../cartographie/urbanArchimate')>()),
  loadUrbanArchimate: () => Promise.resolve(),
}))
vi.mock('../cartographie/urbanBpmn', async (importOriginal) => ({
  ...(await importOriginal<typeof import('../cartographie/urbanBpmn')>()),
  loadUrbanBpmn: () => Promise.resolve(),
}))
vi.mock('../cartographie/urbanDmn', async (importOriginal) => ({
  ...(await importOriginal<typeof import('../cartographie/urbanDmn')>()),
  loadUrbanDmn: () => Promise.resolve(),
}))
vi.mock('../cartographie/urbanSequence', async (importOriginal) => ({
  ...(await importOriginal<typeof import('../cartographie/urbanSequence')>()),
  loadUrbanSequence: () => Promise.resolve({ fromPlantUml: () => ({ mermaid: '', warnings: [] }) }),
}))

/** Ce que chaque faux composant a reçu : le mode lu à son ajout à la page, et le contenu. */
interface Mounted {
  tag: string
  element: HTMLElement
  readOnly: boolean
  content: unknown
}
let mounted: Mounted[] = []

class FakeArchimate extends HTMLElement {
  readOnly = false
  delegates = {}
  noProperties = false
  toolboxAccordeon = false
  /** Les listes passées à `setObjectsInError` (urban-archimate 0.15.0), dans l'ordre. */
  errorCalls: string[][] = []
  // Comme le composant : la propriété reflète l'attribut `no-untranslated-mark`.
  get noUntranslatedMark() {
    return this.hasAttribute('no-untranslated-mark')
  }
  set noUntranslatedMark(value: boolean) {
    this.toggleAttribute('no-untranslated-mark', value)
  }
  setObjectsInError(cles: string[]) {
    this.errorCalls.push([...cles])
  }
  connectedCallback() {
    mounted.push({ tag: 'archimate', element: this, readOnly: this.readOnly, content: null })
  }
  loadModel(model: Record<string, unknown>) {
    mounted.find((m) => m.element === this)!.content = model
    return Promise.resolve({ warnings: [] })
  }
}
class FakeBpmn extends HTMLElement {
  readOnly = false
  delegates = {}
  connectedCallback() {
    mounted.push({ tag: 'bpmn', element: this, readOnly: this.readOnly, content: null })
  }
  loadXml(xml: string, options: { references?: unknown } = {}) {
    mounted.find((m) => m.element === this)!.content = { xml, references: options.references }
    return Promise.resolve({ warnings: [] })
  }
}
class FakeDmn extends HTMLElement {
  readOnly = false
  delegates = {}
  lastError: string | null = null
  openedDecisionId: string | undefined = undefined
  selection = []
  connectedCallback() {
    mounted.push({ tag: 'dmn', element: this, readOnly: this.readOnly, content: null })
  }
  setXml(xml: string, options: { referencedObjects?: unknown } = {}) {
    mounted.find((m) => m.element === this)!.content = { xml, references: options.referencedObjects }
  }
  getSummary() {
    return { decisions: 1, donneesEntree: 0, sourcesAutorite: 0, bkm: 0, references: [] }
  }
  closeDecisionTable() {}
}
class FakeSequence extends HTMLElement {
  readonly = false
  toolbox = 'default'
  view = 'diagram'
  delegates = {}
  connectedCallback() {
    mounted.push({ tag: 'sequence', element: this, readOnly: this.readonly, content: null })
  }
  setSource(source: unknown) {
    mounted.find((m) => m.element === this)!.content = source
  }
}

beforeAll(() => {
  customElements.define('urban-archimate', FakeArchimate)
  customElements.define('urban-bpmn', FakeBpmn)
  customElements.define('urban-dmn', FakeDmn)
  customElements.define('urban-sequence', FakeSequence)
})

const API = '/api/spaces/s1/branches/b1'
const TREE = `${API}/documentation`
const CARTO = `${API}/cartographie`

const VUE = { type: 'carto_modele', id: 'vue-client', title: 'Vue client', exists: true }
const FACTURER = { type: 'processus', id: 'PRC-FACTURER', title: 'Facturer', exists: true }
const REMISE = { type: 'decision', id: 'DEC-REMISE', title: 'Accorder une remise', exists: true }
const COMMANDE = { type: 'sequence', id: 'SEQ-COMMANDE', title: 'Passer une commande', exists: true }
const CRM = {
  type: 'carto_objet', id: 'application/APP-CRM', title: 'CRM', exists: true,
  object_type: 'application', object_type_title: 'Application', relation: false,
}
const DISPARU = { type: 'carto_modele', id: 'vue-disparue', title: '', exists: false }
const CACHE = { type: 'processus', id: 'PRC-SECRET', title: '', exists: null }

const HYDRATED = { id: 'vue-client', elements: ['APP-CRM'], relationships: [], documents: [], vues: [] }
// Ticket 838c15e1 : un modèle lu avec un élément disparu et une relation aux bouts changés.
const WITH_VANISHED = {
  ...HYDRATED,
  documents: [
    { chemin: 'a', data: { cle: 'APP-CRM', type: 'application', nom: 'CRM' } },
    { chemin: 'b', data: { cle: 'APP-STOCK', type: 'application', nom: 'APP-STOCK' } },
    { chemin: 'c', data: { cle: 'FLX-0101', type: 'flux', nom: 'FLX-0101', source: 'APP-CRM', cible: 'APP-STOCK' } },
  ],
  disparus: [
    { cle: 'APP-STOCK', type: 'application', relation: false, cause: 'absent', dessine: true },
    { cle: 'FLX-0101', type: 'flux', relation: true, cause: 'bouts', source: 'application/APP-CRM', cible: 'application/APP-LIVRE', dessine: true },
  ],
}
const BPMN = { key: 'PRC-FACTURER', content: '<bpmn:definitions id="PRC-FACTURER"/>', references: [{ cle: 'APP-CRM', nom: 'CRM à jour', type: 'application' }] }
const DMN = { key: 'DEC-REMISE', content: '<definitions id="DEC-REMISE"/>', references: [{ cle: 'APP-CRM', nom: 'CRM à jour', type: 'application' }] }
const SEQUENCE = {
  key: 'SEQ-COMMANDE',
  mermaid: 'sequenceDiagram\n  participant client',
  // L'annexe écrit l'ancien nom ; le serveur trouve l'objet et son nom à jour.
  extend: { items: { client: { reference: { cle: 'ACT-CLIENT', type: 'acteur', nom: 'Ancien nom' } } } },
  references: [],
  diagram_references: [],
  item_references: [{ item: 'client', cle: 'ACT-CLIENT', type: 'acteur', nom: 'Client à jour', ref: 'acteur/ACT-CLIENT' }],
}
const CONTENTS: Record<string, unknown> = {
  [`${CARTO}/modeles/vue-client/hydrate`]: HYDRATED,
  [`${CARTO}/processus/PRC-FACTURER/contenu`]: BPMN,
  [`${CARTO}/decisions/DEC-REMISE/contenu`]: DMN,
  [`${CARTO}/sequences/SEQ-COMMANDE/contenu`]: SEQUENCE,
}

interface Options {
  capabilities?: string[]
  elements?: unknown[]
  /** Une lecture qui échoue (500), ou qui reste en attente. */
  failing?: string
  pending?: string
  /** Le modèle hydraté de « Vue client » (par défaut : `HYDRATED`). */
  hydrated?: unknown
}

function Where() {
  const location = useLocation()
  return <output aria-label="adresse">{location.pathname + location.search}</output>
}

function setup(options: Options = {}) {
  const calls: string[] = []
  const capabilities = options.capabilities ?? ['documentation:read', 'themes:read', 'cartographie:read', 'cartographie:write']
  const themes = [
    { slug: 'parcours-client', label: 'Parcours client', elements: options.elements ?? [VUE, FACTURER, REMISE, COMMANDE, CRM], documents: [] },
  ]
  vi.stubGlobal(
    'fetch',
    vi.fn((path: string, init?: RequestInit) => {
      calls.push(`${init?.method ?? 'GET'} ${path}`)
      if (path === options.pending) return new Promise(() => {})
      let status = 200
      let body: unknown = {}
      if (path === '/api/session') body = { authenticated: true, capabilities }
      else if (path === TREE) body = { directories: [], documents: [], problems: [], contracts: [], themes }
      else if (path === options.failing) {
        status = 500
        body = { error: 'internal_error', detail: 'panne' }
      } else if (path === `${CARTO}/modeles/vue-client/hydrate` && options.hydrated) body = options.hydrated
      else if (path in CONTENTS) body = CONTENTS[path]
      return Promise.resolve({ ok: status < 400, status, text: () => Promise.resolve(JSON.stringify(body)) })
    }),
  )
  render(
    <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
      <MemoryRouter initialEntries={['/documentation']}>
        <Routes>
          <Route
            path="/documentation"
            element={
              <>
                <DocumentationPage />
                <Where />
              </>
            }
          />
          <Route
            path="*"
            element={
              <>
                <BackLink to="/cartographie">← Liste</BackLink>
                <Where />
              </>
            }
          />
        </Routes>
      </MemoryRouter>
    </QueryClientProvider>,
  )
  return { calls }
}

const address = () => screen.getByRole('status', { name: 'adresse' }).textContent
const tree = () => screen.findByRole('tree', { name: 'Arborescence de la documentation' })
async function choose(title: string) {
  const row = within(await tree()).getAllByRole('treeitem').find((el) => el.getAttribute('aria-label')?.startsWith(`${title} (`))
  expect(row).toBeDefined()
  await userEvent.click(within(row!).getByText(title))
  return screen.findByRole('region', { name: title })
}
/** Les éléments de remplacement encore dans la page. */
const live = () => mounted.filter((m) => m.element.isConnected)

beforeEach(() => {
  mounted = []
})
afterEach(() => {
  vi.unstubAllGlobals()
})

describe('Documentation — un diagramme d’un thème se lit dans le volet (ticket 47ee3580)', () => {
  it('chaque diagramme s’affiche dans le volet, en lecture seule, avec le contenu de la branche et les noms à jour', async () => {
    setup()
    const model = await choose('Vue client')
    expect(await within(model).findByRole('region', { name: 'Diagramme du modèle' })).toBeInTheDocument()
    await waitFor(() => expect(live()).toHaveLength(1))
    expect(live()[0]).toMatchObject({ tag: 'archimate', readOnly: true, content: HYDRATED })

    const process = await choose('Facturer')
    expect(await within(process).findByRole('region', { name: 'Éditeur du processus' })).toBeInTheDocument()
    await waitFor(() => expect(live()[0]?.content).toEqual({ xml: BPMN.content, references: BPMN.references }))
    expect(live()).toHaveLength(1)
    expect(live()[0]).toMatchObject({ tag: 'bpmn', readOnly: true })

    const decision = await choose('Accorder une remise')
    expect(await within(decision).findByRole('region', { name: 'Éditeur de la décision' })).toBeInTheDocument()
    await waitFor(() => expect(live()[0]?.content).toEqual({ xml: DMN.content, references: DMN.references }))
    expect(live()[0]).toMatchObject({ tag: 'dmn', readOnly: true })

    const sequence = await choose('Passer une commande')
    expect(await within(sequence).findByRole('region', { name: 'Éditeur de la séquence' })).toBeInTheDocument()
    await waitFor(() => expect(live()[0]?.tag).toBe('sequence'))
    expect(live()[0]?.readOnly).toBe(true)
    // L'annexe ouverte porte le nom à jour de l'objet, comme dans l'écran d'édition.
    expect(live()[0]?.content).toMatchObject({
      mermaid: SEQUENCE.mermaid,
      extend: { items: { client: { reference: { nom: 'Client à jour' } } } },
    })
  })

  it('un modèle se lit sans la marque « non traduit » (ticket 378c7cfb) ; sans disparu, aucune erreur désignée', async () => {
    setup()
    await choose('Vue client')
    await waitFor(() => expect(live()[0]?.content).toEqual(HYDRATED))
    const element = live()[0]!.element as FakeArchimate
    expect(element).toHaveAttribute('no-untranslated-mark')
    expect(element.errorCalls.every((cles) => cles.length === 0)).toBe(true)
  })

  it('les disparus et les relations incohérentes sont désignés au composant, en rouge (ticket 838c15e1)', async () => {
    setup({ hydrated: WITH_VANISHED })
    await choose('Vue client')
    await waitFor(() => expect(live()[0]?.content).toBeTruthy())
    const element = live()[0]!.element as FakeArchimate
    expect(element.errorCalls).toEqual([['APP-STOCK', 'FLX-0101']])
    expect(element).toHaveAttribute('no-untranslated-mark')
  })

  it('rien ne se modifie : ni indicateur « modifié », ni demande de quitter sans enregistrer', async () => {
    setup()
    await choose('Vue client')
    await waitFor(() => expect(live()).toHaveLength(1))
    // Même si le composant signale une modification, le volet ne retient rien.
    live()[0]!.element.dispatchEvent(new Event('changed'))
    expect(screen.queryByText('modifié, non enregistré')).not.toBeInTheDocument()
    await choose('Facturer')
    expect(screen.queryByRole('dialog')).not.toBeInTheDocument()
    expect(screen.queryByRole('alertdialog')).not.toBeInTheDocument()
  })

  it('avec le droit d’écrire, le crayon « Modifier » ouvre l’écran d’édition, et le retour ramène ici', async () => {
    setup()
    const pane = await choose('Vue client')
    const origin = address()!
    const pencil = await within(pane).findByRole('link', { name: 'Modifier' })
    expect(pencil).toHaveAttribute('href', `/cartographie/modeles/vue-client?retour=${encodeURIComponent(origin)}`)
    // Une seule façon d'aller à l'édition : plus de « Ouvrir le modèle ».
    expect(within(pane).queryByRole('link', { name: 'Ouvrir le modèle' })).not.toBeInTheDocument()
    expect(within(pane).getByRole('link', { name: 'Ouvrir le thème' })).toBeInTheDocument()
    await userEvent.click(pencil)
    expect(address()).toBe(`/cartographie/modeles/vue-client?retour=${encodeURIComponent(origin)}`)
    await userEvent.click(screen.getByRole('link', { name: '← Documentation' }))
    expect(address()).toBe(origin)
    expect(await screen.findByRole('region', { name: 'Vue client' })).toBeInTheDocument()
  })

  it('sans le droit d’écrire, pas de crayon : un lien « Ouvrir » vers l’écran du diagramme', async () => {
    setup({ capabilities: ['documentation:read', 'themes:read', 'cartographie:read'] })
    const pane = await choose('Facturer')
    await waitFor(() => expect(live()).toHaveLength(1))
    expect(live()[0]?.readOnly).toBe(true)
    expect(within(pane).queryByRole('link', { name: 'Modifier' })).not.toBeInTheDocument()
    expect(within(pane).getByRole('link', { name: 'Ouvrir le processus' })).toHaveAttribute(
      'href',
      `/cartographie/processus/PRC-FACTURER?retour=${encodeURIComponent(address()!)}`,
    )
  })

  it('un élément qui n’est pas un diagramme garde l’affichage actuel', async () => {
    const { calls } = setup()
    const pane = await choose('CRM')
    expect(within(pane).getByText(/Cet élément reste à sa place/)).toBeInTheDocument()
    expect(within(pane).getByRole('link', { name: 'Ouvrir l’objet' })).toBeInTheDocument()
    expect(within(pane).queryByRole('link', { name: 'Modifier' })).not.toBeInTheDocument()
    expect(calls.some((call) => call.includes('/cartographie/'))).toBe(false)
    expect(mounted).toHaveLength(0)
  })

  it('un diagramme supprimé ou caché garde l’affichage des références, sans lecture ni erreur', async () => {
    const { calls } = setup({ elements: [DISPARU, CACHE] })
    await userEvent.click(within(await tree()).getByText('vue-disparue'))
    const broken = await screen.findByRole('region', { name: 'vue-disparue' })
    expect(within(broken).getByText(/L’élément n’existe plus à cet emplacement/)).toBeInTheDocument()
    expect(within(broken).getAllByRole('link').map((link) => link.textContent)).toEqual(['Ouvrir le thème'])
    await userEvent.click(within(await tree()).getByText('PRC-SECRET'))
    const hidden = await screen.findByRole('region', { name: 'PRC-SECRET' })
    expect(within(hidden).getByText(/Vous n’avez pas le droit de lire cet élément/)).toBeInTheDocument()
    expect(within(hidden).getAllByRole('link').map((link) => link.textContent)).toEqual(['Ouvrir le thème'])
    expect(screen.queryByRole('alert')).not.toBeInTheDocument()
    expect(calls.some((call) => call.includes('/cartographie/'))).toBe(false)
    expect(mounted).toHaveLength(0)
  })

  it('pendant la lecture, une attente ; une erreur s’affiche dans le volet et la page reste utilisable', async () => {
    setup({ pending: `${CARTO}/modeles/vue-client/hydrate`, failing: `${CARTO}/processus/PRC-FACTURER/contenu` })
    const waiting = await choose('Vue client')
    expect(within(waiting).getByText('Chargement…')).toBeInTheDocument()
    const failed = await choose('Facturer')
    expect(await within(failed).findByRole('alert')).toBeInTheDocument()
    expect(mounted).toHaveLength(0)
    // L'arborescence répond toujours : un autre diagramme s'ouvre.
    await choose('Accorder une remise')
    await waitFor(() => expect(live().map((m) => m.tag)).toEqual(['dmn']))
  })

  it('passer d’un diagramme à un autre remplace l’affichage : l’éditeur précédent est démonté', async () => {
    setup()
    await choose('Vue client')
    await waitFor(() => expect(live()).toHaveLength(1))
    const first = live()[0]!.element
    await choose('Passer une commande')
    await waitFor(() => expect(live().map((m) => m.tag)).toEqual(['sequence']))
    expect(first.isConnected).toBe(false)
    expect(screen.getAllByRole('region', { name: /^(Diagramme du modèle|Éditeur)/ })).toHaveLength(1)
  })
})
