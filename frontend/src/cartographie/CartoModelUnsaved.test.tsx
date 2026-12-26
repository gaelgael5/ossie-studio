import { act, render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { MemoryRouter, Route, Routes } from 'react-router'
import { afterEach, beforeAll, describe, expect, it, vi } from 'vitest'
import { CartoModelPage } from './CartoModelPage'

// Modèle : ce qui est saisi dans l'inspecteur pendant l'aller-retour d'un enregistrement
// (ticket 8ec42b4f, critère 3) ; et le dessin, rechargé après l'enregistrement, inerte
// pendant l'enregistrement et la relecture (décision de Gael du 9 décembre 2026, critère 2).
// Le modèle relu est rechargé dans le MÊME élément, sur la vue affichée (Gael, 12/12/2026 :
// « il faut vraiment que pendant l'enregistrement rien ne bouge »).

vi.mock('../workspace', () => ({ useWorkspace: () => ({ spaceId: 's1', branchId: 'b1' }) }))
vi.mock('./urbanArchimate', async (importOriginal) => ({
  ...(await importOriginal<typeof import('./urbanArchimate')>()),
  loadUrbanArchimate: () => Promise.resolve(),
}))

const FIRST_VIEW = 'VUE-PRINCIPALE'
type Load = { element: FakeDiagram; model: Record<string, unknown>; options?: { vue?: string } }

class FakeDiagram extends HTMLElement {
  static instances: FakeDiagram[] = []
  // Journaux communs à tous les éléments, et non par élément : si un second élément était
  // créé (l'ancien comportement), les attentes aboutissent quand même et c'est l'affirmation
  // « un seul élément » ou « { vue } » qui échoue, pas un délai dépassé.
  /** Chaque `loadModel` demandé, avec ses options (la vue demandée). */
  static loads: Load[] = []
  /** Les chargements terminés (le dessin montre le modèle). */
  static done = 0
  /** Les vues montrées l'une après l'autre : un passage par la première s'y voit. */
  static shownViews: string[] = []
  /** Les appels à `setCurrentVue` faits par Ossie. */
  static vueCalls: string[] = []
  delegates = {}
  readOnly = false
  noProperties = false
  toolboxAccordeon = false
  loaded: Record<string, unknown> | null = null
  // `holdLoad` retient le prochain chargement jusqu'à `releaseLoad()` (ou `failLoad()`) :
  // la fenêtre entre l'appel de `loadModel` et l'`onReady` qui suit.
  static holdLoad = false
  static releaseLoad: () => void = () => undefined
  static failLoad: () => void = () => undefined
  connectedCallback() {
    FakeDiagram.instances.push(this)
  }
  // Comme le vrai composant (0.10.0) : `{ vue }` ouvre cette vue, sans option la première.
  loadModel(model: Record<string, unknown>, options?: { vue?: string }) {
    FakeDiagram.loads.push({ element: this, model, options })
    const finish = () => {
      this.loaded = model
      this.show(options?.vue ?? FIRST_VIEW)
      FakeDiagram.done += 1
    }
    if (!FakeDiagram.holdLoad) {
      finish()
      return Promise.resolve({ warnings: [] })
    }
    FakeDiagram.holdLoad = false
    return new Promise((resolve, reject) => {
      FakeDiagram.releaseLoad = () => {
        finish()
        resolve({ warnings: [] })
      }
      FakeDiagram.failLoad = () => reject(new Error('modèle illisible'))
    })
  }
  save() {
    return { modele: { id: 'MOD-BOUTIQUE' }, graphique: { vues: {} }, nouvellesRelations: [] }
  }
  // La vue affichée : la première à l'ouverture, comme le vrai composant.
  shownView = FIRST_VIEW
  private show(vueId: string) {
    this.shownView = vueId
    FakeDiagram.shownViews.push(vueId)
  }
  get editor() {
    return { getDiagram: () => ({ get: () => undefined }), currentVue: { id: this.shownView } }
  }
  setCurrentVue(vueId: string) {
    FakeDiagram.vueCalls.push(vueId)
    this.show(vueId)
    return Promise.resolve()
  }
  select(detail: Record<string, unknown>) {
    this.dispatchEvent(new CustomEvent('selection', { detail }))
  }
}
beforeAll(() => customElements.define('urban-archimate', FakeDiagram))
afterEach(() => vi.unstubAllGlobals())

const BASE = '/api/spaces/s1/branches/b1/cartographie'
const HYDRATED = {
  id: 'MOD-BOUTIQUE',
  regles: { chemin: 'r', data: {} },
  graphique: { chemin: 'g', data: {} },
  elements: ['APP-BOUTIQUE', 'OBJ-COMMANDE'],
  relationships: [],
  documents: [
    { chemin: 'a', data: { cle: 'APP-BOUTIQUE', type: 'application', nom: 'Boutique en ligne' } },
    { chemin: 'b', data: { cle: 'OBJ-COMMANDE', type: 'document-metier', nom: 'Commande' } },
  ],
}
const SUMMARY = {
  slug: 'boutique', id: 'MOD-BOUTIQUE', name: 'Boutique', description: '', path: 'p', graphic: 'g', rules: 'r',
  rules_name: 'standard', views: [], elements: 2, relationships: 0, keys: [], unused_documents: 0, errors: 0,
  preview: { boxes: [], links: [] }, dates: null, state: null, problems: [],
}
const object = (key: string, type: string, name: string) => ({
  key, type, ref: `${type}/${key}`, type_title: type, archimate: 'ApplicationComponent', name, documentation: '',
  properties: { criticite: 3 }, source: null, target: null, path: key,
  schema: { type: 'object', properties: { criticite: { type: 'integer', minimum: 1, maximum: 5 } } },
  categories: { categories: [], properties: {} },
  relations: { outgoing: [], incoming: [] }, dates: null, state: null, problems: [], models: [],
})
const APP = object('APP-BOUTIQUE', 'application', 'Boutique en ligne')
const ORDER = object('OBJ-COMMANDE', 'document-metier', 'Commande')
const sentObject = (source: typeof APP, criticite: number) => ({
  ref: source.ref, name: source.name, documentation: '', properties: { criticite },
})

function setup() {
  // `hold` retient la réponse du `PUT` jusqu'à `release()` ; `refuse` la rend en erreur ;
  // `holdHydrate` retient la relecture du modèle hydraté jusqu'à `releaseHydrate()` ;
  // `sameHydrate` la rend identique à celle de l'ouverture (rien à recharger).
  const server = {
    puts: [] as { objets: unknown[] }[], hold: false, refuse: false, release: () => undefined as void,
    holdHydrate: false, releaseHydrate: () => undefined as void, sameHydrate: false,
    // Bug C8 : un objet du modèle renommé ailleurs (autre onglet, compagnon).
    renamed: null as string | null,
  }
  const answer = (body: unknown, status = 200) => ({
    ok: status < 400, status, text: () => Promise.resolve(JSON.stringify(body)),
  })
  FakeDiagram.instances = []
  FakeDiagram.loads = []
  FakeDiagram.done = 0
  FakeDiagram.shownViews = []
  FakeDiagram.vueCalls = []
  FakeDiagram.holdLoad = false
  vi.stubGlobal(
    'fetch',
    vi.fn((path: string, init?: RequestInit) => {
      let body: unknown = {}
      if (init?.method === 'PUT') {
        server.puts.push(JSON.parse(String(init.body)) as { objets: unknown[] })
        const written = () =>
          server.refuse
            ? answer({ error: 'carto_model_invalid', error_args: { problems: [] } }, 400)
            : answer({ ...SUMMARY, revision: 'draft:3', created_relations: [] })
        if (!server.hold) return Promise.resolve(written())
        return new Promise((resolve) => {
          server.release = () => resolve(written())
        })
      } else if (path === '/api/session') body = { authenticated: true, capabilities: ['cartographie:read', 'cartographie:write'] }
      else if (path === `${BASE}/modeles/boutique`) body = SUMMARY
      // Comme le serveur après un enregistrement : le modèle relu n'est plus le même objet,
      // il est rechargé dans le composant.
      else if (path === `${BASE}/modeles/boutique/hydrate`) {
        const documents = server.renamed
          ? HYDRATED.documents.map((d) => (d.data.cle === 'APP-BOUTIQUE' ? { ...d, data: { ...d.data, nom: server.renamed } } : d))
          : HYDRATED.documents
        const read = answer({ ...HYDRATED, documents, revision: server.sameHydrate ? 0 : server.puts.length })
        if (!server.holdHydrate) return Promise.resolve(read)
        return new Promise((resolve) => {
          server.releaseHydrate = () => resolve(read)
        })
      }
      else if (path === `${BASE}/objets/application/APP-BOUTIQUE`) body = APP
      else if (path === `${BASE}/objets/document-metier/OBJ-COMMANDE`) body = ORDER
      else if (path.includes('/referentiels/valeurs')) body = { slug: 'x', links: [] }
      return Promise.resolve(answer(body))
    }),
  )
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  render(
    <QueryClientProvider client={client}>
      <MemoryRouter initialEntries={['/cartographie/modeles/boutique']}>
        <Routes>
          <Route path="/cartographie/modeles/:slug" element={<CartoModelPage />} />
        </Routes>
      </MemoryRouter>
    </QueryClientProvider>,
  )
  return Object.assign(server, { client })
}

const saveButton = () => screen.getByRole('button', { name: 'Enregistrer' })
const inspector = () => screen.getByRole('complementary', { name: 'Inspecteur du diagramme' })

async function diagram(): Promise<FakeDiagram> {
  await waitFor(() => expect(FakeDiagram.instances.at(-1)?.loaded).toBeTruthy())
  return FakeDiagram.instances.at(-1)!
}

/** Sélectionne un objet du dessin et règle sa criticité dans l'inspecteur. */
async function setCriticity(user: ReturnType<typeof userEvent.setup>, cle: string, value: string) {
  const d = await diagram()
  act(() => d.select({ cle, kind: 'node', viewElementId: 'N1' }))
  await within(inspector()).findByRole('heading', { name: new RegExp(cle) })
  await user.click(await within(inspector()).findByRole('button', { name: 'Modifier criticite' }))
  await user.click(within(inspector()).getByRole('radio', { name: value }))
}

// Décision de Gael (9 décembre 2026, ticket 8ec42b4f) : le dessin est inerte pendant
// l'enregistrement et la relecture du modèle, et la lecture seule se voit. jsdom n'applique
// pas `inert` aux événements : on lit l'attribut posé sur la zone de l'élément et l'avis.
const host = () => document.querySelector('.diagram-frame-host')!
const frozenNote = () => screen.queryByText(/lecture seule jusqu/)

/** Le modèle relu après l'enregistrement : rechargé dans le même élément, le dessin de
 *  nouveau utilisable. `count` : les chargements terminés depuis l'ouverture (elle comprise). */
async function reloaded(count: number) {
  await waitFor(() => expect(FakeDiagram.done).toBe(count))
  expect(FakeDiagram.instances).toHaveLength(1)
  await waitFor(() => expect(host()).not.toHaveAttribute('inert'))
  await screen.findByRole('button', { name: 'Enregistrer' })
}

describe('modèle : une saisie de l’inspecteur faite pendant l’enregistrement (ticket 8ec42b4f)', () => {
  it('la même propriété modifiée de nouveau pendant l’attente : gardée, elle part à l’enregistrement suivant (critère 3)', async () => {
    const server = setup()
    const user = userEvent.setup()
    await setCriticity(user, 'APP-BOUTIQUE', '4')
    server.hold = true
    await user.click(saveButton())
    await waitFor(() => expect(server.puts).toHaveLength(1))
    expect(server.puts[0].objets).toEqual([sentObject(APP, 4)])
    // L'envoi est parti ; la personne corrige encore la valeur avant la réponse du serveur.
    await setCriticity(user, 'APP-BOUTIQUE', '5')
    await act(async () => server.release())
    await reloaded(2)
    expect(screen.getByText('modifié, non enregistré')).toBeInTheDocument()
    expect(saveButton()).toBeEnabled()
    server.hold = false
    await user.click(saveButton())
    await waitFor(() => expect(server.puts).toHaveLength(2))
    expect(server.puts[1].objets).toEqual([sentObject(APP, 5)])
    await reloaded(3)
    await waitFor(() => expect(saveButton()).toBeDisabled())
    expect(screen.queryByText('modifié, non enregistré')).not.toBeInTheDocument()
  })

  it('un autre objet modifié pendant l’attente : lui seul reste à enregistrer, la saisie partie est effacée', async () => {
    const server = setup()
    const user = userEvent.setup()
    await setCriticity(user, 'APP-BOUTIQUE', '4')
    server.hold = true
    await user.click(saveButton())
    await waitFor(() => expect(server.puts).toHaveLength(1))
    await setCriticity(user, 'OBJ-COMMANDE', '2')
    await act(async () => server.release())
    await reloaded(2)
    expect(saveButton()).toBeEnabled()
    server.hold = false
    await user.click(saveButton())
    await waitFor(() => expect(server.puts).toHaveLength(2))
    expect(server.puts[1].objets).toEqual([sentObject(ORDER, 2)])
  })

  it('sans saisie pendant l’attente : tout ce qui est parti est effacé, « Enregistrer » grisé (critère 4)', async () => {
    const server = setup()
    const user = userEvent.setup()
    await setCriticity(user, 'APP-BOUTIQUE', '4')
    server.hold = true
    await user.click(saveButton())
    await waitFor(() => expect(server.puts).toHaveLength(1))
    await act(async () => server.release())
    await reloaded(2)
    await waitFor(() => expect(saveButton()).toBeDisabled())
    expect(screen.queryByText('modifié, non enregistré')).not.toBeInTheDocument()
  })
})

describe('modèle : Ctrl+S répété pendant un enregistrement (ticket 1d534d68)', () => {
  it('deux Ctrl+S rapprochés n’envoient qu’un PUT (critère 5)', async () => {
    const server = setup()
    const user = userEvent.setup()
    await setCriticity(user, 'APP-BOUTIQUE', '4')
    server.hold = true
    await user.keyboard('{Control>}s{/Control}')
    await waitFor(() => expect(server.puts).toHaveLength(1))
    await user.keyboard('{Control>}s{/Control}')
    await act(async () => {
      await new Promise((r) => setTimeout(r, 50))
    })
    expect(server.puts).toHaveLength(1)
    await act(async () => server.release())
    await reloaded(2)
    await waitFor(() => expect(saveButton()).toBeDisabled())
    expect(server.puts).toHaveLength(1)
  })
})

async function changeDrawing() {
  const d = await diagram()
  act(() => void d.dispatchEvent(new CustomEvent('changed')))
  await waitFor(() => expect(saveButton()).toBeEnabled())
}

describe('modèle : dessin inerte pendant l’enregistrement et la relecture (décision de Gael, ticket 8ec42b4f)', () => {
  it('inerte de « Enregistrer » jusqu’au chargement du modèle relu, puis de nouveau utilisable (critères 2 et 4)', async () => {
    const server = setup()
    const user = userEvent.setup()
    await changeDrawing()
    // À l'ouverture, rien n'est inerte.
    expect(host()).not.toHaveAttribute('inert')
    expect(frozenNote()).toBeNull()
    server.hold = true
    server.holdHydrate = true
    await user.click(saveButton())
    await waitFor(() => expect(server.puts).toHaveLength(1))
    // Enregistrement en cours.
    expect(host()).toHaveAttribute('inert')
    expect(host()).toHaveClass('diagram-frame-host-frozen')
    expect(frozenNote()).toBeInTheDocument()
    // Le serveur a répondu, le modèle est en relecture : toujours inerte, rien rechargé.
    FakeDiagram.holdLoad = true
    await act(async () => server.release())
    await act(async () => {
      await new Promise((r) => setTimeout(r, 20))
    })
    expect(FakeDiagram.loads).toHaveLength(1)
    expect(host()).toHaveAttribute('inert')
    // Le modèle relu est arrivé : rechargé dans le même élément, chargement retenu.
    await act(async () => server.releaseHydrate())
    await waitFor(() => expect(FakeDiagram.loads).toHaveLength(2))
    expect(FakeDiagram.instances).toHaveLength(1)
    expect(host()).toHaveAttribute('inert')
    expect(frozenNote()).toBeInTheDocument()
    // Chargé : le dessin redevient utilisable, l'avis disparaît.
    await act(async () => FakeDiagram.releaseLoad())
    await waitFor(() => expect(host()).not.toHaveAttribute('inert'))
    expect(host()).not.toHaveClass('diagram-frame-host-frozen')
    expect(frozenNote()).toBeNull()
    expect(saveButton()).toBeDisabled()
  })

  it('enregistrement refusé : le dessin redevient utilisable sans rechargement, l’écran reste « modifié » (critère 5)', async () => {
    const server = setup()
    const user = userEvent.setup()
    await changeDrawing()
    server.hold = true
    server.refuse = true
    await user.click(saveButton())
    await waitFor(() => expect(host()).toHaveAttribute('inert'))
    await act(async () => server.release())
    await waitFor(() => expect(host()).not.toHaveAttribute('inert'))
    expect(frozenNote()).toBeNull()
    expect(FakeDiagram.instances).toHaveLength(1)
    expect(FakeDiagram.loads).toHaveLength(1)
    expect(screen.getByText('modifié, non enregistré')).toBeInTheDocument()
    expect(saveButton()).toBeEnabled()
  })

  it('le modèle relu ne se charge pas : l’erreur est montrée, le dessin reste et ne reste pas « en enregistrement »', async () => {
    const server = setup()
    const user = userEvent.setup()
    await changeDrawing()
    const drawing = await diagram()
    const opened = drawing.loaded
    FakeDiagram.holdLoad = true
    await user.click(saveButton())
    await waitFor(() => expect(FakeDiagram.loads).toHaveLength(2))
    expect(host()).toHaveAttribute('inert')
    await act(async () => FakeDiagram.failLoad())
    expect(await screen.findByText(/modèle illisible/)).toBeInTheDocument()
    expect(host()).not.toHaveAttribute('inert')
    expect(frozenNote()).toBeNull()
    expect(server.puts).toHaveLength(1)
    // Repli : l'ancien dessin reste en place, dans le même élément.
    expect(FakeDiagram.instances).toEqual([drawing])
    expect(drawing.isConnected).toBe(true)
    expect(drawing.loaded).toBe(opened)
    // L'échec ne bloque pas l'élément : l'enregistrement suivant recharge de nouveau, l'erreur
    // disparaît et le dessin redevient utilisable.
    await changeDrawing()
    await user.click(saveButton())
    await reloaded(2)
    expect(server.puts).toHaveLength(2)
    expect(FakeDiagram.loads).toHaveLength(3)
    expect(screen.queryByText(/modèle illisible/)).not.toBeInTheDocument()
  })

  it('après l’enregistrement, le dessin reste sur la vue en cours (Gael, 10/12/2026)', async () => {
    setup()
    const user = userEvent.setup()
    await changeDrawing()
    const drawing = await diagram()
    await act(() => drawing.setCurrentVue('VUE-APPLICATIONS'))
    await user.click(saveButton())
    await reloaded(2)
    expect(drawing.shownView).toBe('VUE-APPLICATIONS')
  })

  it('après l’enregistrement, le même dessin est rechargé sur la vue en cours, sans passer par la première (Gael, 12/12/2026)', async () => {
    setup()
    const user = userEvent.setup()
    await changeDrawing()
    const drawing = await diagram()
    const opened = drawing.loaded
    await act(() => drawing.setCurrentVue('VUE-APPLICATIONS'))
    // Seul compte ce qui suit « Enregistrer » : le changement de vue fait par la personne
    // ci-dessus ne doit pas fausser les journaux.
    FakeDiagram.shownViews = []
    FakeDiagram.vueCalls = []
    await user.click(saveButton())
    await reloaded(2)
    // Un seul élément, rechargé avec le modèle relu, sur la vue en cours.
    expect(FakeDiagram.instances).toEqual([drawing])
    const reload = FakeDiagram.loads[1]
    expect(reload.element).toBe(drawing)
    expect(reload.model).not.toBe(opened)
    expect(reload.model).toMatchObject({ id: 'MOD-BOUTIQUE', revision: 1 })
    expect(reload.options).toEqual({ vue: 'VUE-APPLICATIONS' })
    // Rien ne bouge : la première vue n'est jamais montrée, Ossie n'a pas à y revenir.
    expect(FakeDiagram.shownViews).toEqual(['VUE-APPLICATIONS'])
    expect(FakeDiagram.vueCalls).toEqual([])
    expect(drawing.shownView).toBe('VUE-APPLICATIONS')
  })

  it('sans changement de vue, le dessin rechargé reste sur la première', async () => {
    setup()
    const user = userEvent.setup()
    await changeDrawing()
    const drawing = await diagram()
    await user.click(saveButton())
    await reloaded(2)
    expect(FakeDiagram.loads[1].options).toEqual({ vue: FIRST_VIEW })
    expect(drawing.shownView).toBe(FIRST_VIEW)
  })

  it('le modèle relu est identique : rien n’est rechargé et le dessin redevient utilisable', async () => {
    const server = setup()
    const user = userEvent.setup()
    await changeDrawing()
    server.sameHydrate = true
    server.hold = true
    await user.click(saveButton())
    await waitFor(() => expect(host()).toHaveAttribute('inert'))
    await act(async () => server.release())
    await waitFor(() => expect(host()).not.toHaveAttribute('inert'))
    expect(frozenNote()).toBeNull()
    expect(FakeDiagram.instances).toHaveLength(1)
    expect(FakeDiagram.loads).toHaveLength(1)
    expect(saveButton()).toBeDisabled()
  })

  it('modèle rechargé pendant l’envoi (relecture du compagnon) : le dessin reste inerte jusqu’à la fin de l’enregistrement', async () => {
    const server = setup()
    const user = userEvent.setup()
    await changeDrawing()
    server.hold = true
    await user.click(saveButton())
    await waitFor(() => expect(server.puts).toHaveLength(1))
    // Le compagnon fait relire l'écran pendant l'envoi : le modèle relu n'est plus le même.
    await act(async () => {
      await server.client.invalidateQueries({ queryKey: ['carto-model-hydrated'] })
    })
    await waitFor(() => expect(FakeDiagram.done).toBe(2))
    expect(FakeDiagram.instances).toHaveLength(1)
    // Son `onReady` est passé : seul l'envoi en cours garde le dessin inerte.
    await act(async () => {
      await new Promise((r) => setTimeout(r, 20))
    })
    expect(host()).toHaveAttribute('inert')
    expect(frozenNote()).toBeInTheDocument()
    await act(async () => server.release())
    await waitFor(() => expect(host()).not.toHaveAttribute('inert'))
  })
})

// Bug C8 (cause commune n° 4, ticket 83b95514) : une relecture venue d'ailleurs rechargeait le
// dessin par-dessus les modifications non enregistrées. La règle des autres diagrammes
// (ticket 8e1b1bc0) : le dessin est gardé, le changement est signalé.
describe('modèle : relecture venue d’ailleurs pendant une modification (bug C8)', () => {
  const elsewhere = async (server: ReturnType<typeof setup>, name: string) => {
    server.renamed = name
    await act(async () => {
      await server.client.invalidateQueries({ predicate: (q) => q.queryKey[0] !== 'draft' })
    })
  }
  const notice = () => screen.queryByText('Ce diagramme a changé ailleurs.')

  it('dessin modifié : pas rechargé, « Enregistrer » reste actif, l’avis est affiché', async () => {
    const server = setup()
    await changeDrawing()
    await elsewhere(server, 'Boutique en ligne (renommée ailleurs)')
    expect(await screen.findByText('Ce diagramme a changé ailleurs.')).toBeInTheDocument()
    expect(FakeDiagram.loads).toHaveLength(1)
    expect(saveButton()).toBeEnabled()
  })

  it('sans modification en cours : la relecture est chargée, sans avis', async () => {
    const server = setup()
    await diagram()
    await elsewhere(server, 'Boutique en ligne (renommée ailleurs)')
    await waitFor(() => expect(FakeDiagram.loads).toHaveLength(2))
    expect(notice()).toBeNull()
    expect(FakeDiagram.instances).toHaveLength(1)
  })

  it('une saisie en attente dans l’inspecteur compte comme une modification', async () => {
    const server = setup()
    const user = userEvent.setup()
    await setCriticity(user, 'APP-BOUTIQUE', '5')
    await waitFor(() => expect(saveButton()).toBeEnabled())
    await elsewhere(server, 'Boutique en ligne (renommée ailleurs)')
    expect(await screen.findByText('Ce diagramme a changé ailleurs.')).toBeInTheDocument()
    expect(FakeDiagram.loads).toHaveLength(1)
  })

  it('« Recharger », après confirmation, abandonne les modifications et charge la version du serveur', async () => {
    const server = setup()
    const user = userEvent.setup()
    await changeDrawing()
    await elsewhere(server, 'Boutique en ligne (renommée ailleurs)')
    vi.spyOn(window, 'confirm').mockReturnValue(true)
    await user.click(await screen.findByRole('button', { name: 'Recharger la version du serveur' }))
    await waitFor(() => expect(FakeDiagram.loads).toHaveLength(2))
    await waitFor(() => expect(saveButton()).toBeDisabled())
    expect(notice()).toBeNull()
    vi.restoreAllMocks()
  })

  it('après « Enregistrer », le modèle relu est chargé, sans avis', async () => {
    const server = setup()
    const user = userEvent.setup()
    await changeDrawing()
    await user.click(saveButton())
    await reloaded(2)
    expect(notice()).toBeNull()
    expect(server.puts).toHaveLength(1)
  })
})
