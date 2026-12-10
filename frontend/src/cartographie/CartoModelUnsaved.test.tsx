import { act, render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { MemoryRouter, Route, Routes } from 'react-router-dom'
import { afterEach, beforeAll, describe, expect, it, vi } from 'vitest'
import { CartoModelPage } from './CartoModelPage'

// Modèle : ce qui est saisi dans l'inspecteur pendant l'aller-retour d'un enregistrement
// (ticket 8ec42b4f, critère 3) ; et le dessin, rechargé après l'enregistrement, inerte
// pendant l'enregistrement et la relecture (décision de Gael du 9 décembre 2026, critère 2).

vi.mock('../workspace', () => ({ useWorkspace: () => ({ spaceId: 's1', branchId: 'b1' }) }))
vi.mock('./urbanArchimate', async (importOriginal) => ({
  ...(await importOriginal<typeof import('./urbanArchimate')>()),
  loadUrbanArchimate: () => Promise.resolve(),
}))

class FakeDiagram extends HTMLElement {
  static instances: FakeDiagram[] = []
  delegates = {}
  readOnly = false
  noProperties = false
  toolboxAccordeon = false
  loaded: Record<string, unknown> | null = null
  // `holdLoad` retient le chargement du prochain élément jusqu'à `releaseLoad()` (ou
  // `failLoad()`) : la fenêtre entre sa création et son `onReady`.
  static holdLoad = false
  static releaseLoad: () => void = () => undefined
  static failLoad: () => void = () => undefined
  connectedCallback() {
    FakeDiagram.instances.push(this)
  }
  loadModel(model: Record<string, unknown>) {
    if (!FakeDiagram.holdLoad) {
      this.loaded = model
      return Promise.resolve({ warnings: [] })
    }
    return new Promise((resolve, reject) => {
      FakeDiagram.releaseLoad = () => {
        this.loaded = model
        resolve({ warnings: [] })
      }
      FakeDiagram.failLoad = () => reject(new Error('modèle illisible'))
    })
  }
  save() {
    return { modele: { id: 'MOD-BOUTIQUE' }, graphique: { vues: {} }, nouvellesRelations: [] }
  }
  // La vue affichée : la première à l'ouverture, comme le vrai composant.
  shownView = 'VUE-PRINCIPALE'
  get editor() {
    return { getDiagram: () => ({ get: () => undefined }), currentVue: { id: this.shownView } }
  }
  setCurrentVue(vueId: string) {
    this.shownView = vueId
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
  // `sameHydrate` la rend identique à celle de l'ouverture (élément non recréé).
  const server = {
    puts: [] as { objets: unknown[] }[], hold: false, refuse: false, release: () => undefined as void,
    holdHydrate: false, releaseHydrate: () => undefined as void, sameHydrate: false,
  }
  const answer = (body: unknown, status = 200) => ({
    ok: status < 400, status, text: () => Promise.resolve(JSON.stringify(body)),
  })
  FakeDiagram.instances = []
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
      // Comme le serveur après un enregistrement : le modèle relu n'est plus le même objet
      // pour le composant, qui est recréé.
      else if (path === `${BASE}/modeles/boutique/hydrate`) {
        const read = answer({ ...HYDRATED, revision: server.sameHydrate ? 0 : server.puts.length })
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

/** Le modèle relu après l'enregistrement : le composant suivant est chargé. */
async function reloaded(count: number) {
  await waitFor(() => expect(FakeDiagram.instances).toHaveLength(count))
  await diagram()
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

// Décision de Gael (9 décembre 2026, ticket 8ec42b4f) : le dessin est inerte pendant
// l'enregistrement et la relecture du modèle, et la lecture seule se voit. jsdom n'applique
// pas `inert` aux événements : on lit l'attribut posé sur la zone de l'élément et l'avis.
const host = () => document.querySelector('.diagram-frame-host')!
const frozenNote = () => screen.queryByText(/lecture seule jusqu/)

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
    // Le serveur a répondu, le modèle est en relecture : toujours inerte.
    FakeDiagram.holdLoad = true
    await act(async () => server.release())
    await act(async () => {
      await new Promise((r) => setTimeout(r, 20))
    })
    expect(FakeDiagram.instances).toHaveLength(1)
    expect(host()).toHaveAttribute('inert')
    // Le modèle relu est arrivé : l'élément suivant est créé, son chargement retenu.
    await act(async () => server.releaseHydrate())
    await waitFor(() => expect(FakeDiagram.instances).toHaveLength(2))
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
    expect(screen.getByText('modifié, non enregistré')).toBeInTheDocument()
    expect(saveButton()).toBeEnabled()
  })

  it('le modèle relu ne se charge pas : l’erreur est montrée, le dessin ne reste pas « en enregistrement »', async () => {
    const server = setup()
    const user = userEvent.setup()
    await changeDrawing()
    FakeDiagram.holdLoad = true
    await user.click(saveButton())
    await waitFor(() => expect(FakeDiagram.instances).toHaveLength(2))
    expect(host()).toHaveAttribute('inert')
    await act(async () => FakeDiagram.failLoad())
    expect(await screen.findByText(/modèle illisible/)).toBeInTheDocument()
    expect(host()).not.toHaveAttribute('inert')
    expect(frozenNote()).toBeNull()
    expect(server.puts).toHaveLength(1)
  })

  it('après l’enregistrement, le dessin rouvert reste sur la vue en cours (Gael, 10/12/2026)', async () => {
    setup()
    const user = userEvent.setup()
    await changeDrawing()
    const first = await diagram()
    await act(() => first.setCurrentVue('VUE-APPLICATIONS'))
    await user.click(saveButton())
    await reloaded(2)
    await waitFor(() => expect(FakeDiagram.instances[1].shownView).toBe('VUE-APPLICATIONS'))
  })

  it('sans changement de vue, le dessin rouvert reste sur la première', async () => {
    setup()
    const user = userEvent.setup()
    await changeDrawing()
    await user.click(saveButton())
    await reloaded(2)
    expect(FakeDiagram.instances[1].shownView).toBe('VUE-PRINCIPALE')
  })

  it('le modèle relu est identique : l’élément n’est pas recréé et le dessin redevient utilisable', async () => {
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
    expect(saveButton()).toBeDisabled()
  })

  it('élément recréé pendant l’envoi (relecture du compagnon) : le dessin reste inerte jusqu’à la fin de l’enregistrement', async () => {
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
    await waitFor(() => expect(FakeDiagram.instances).toHaveLength(2))
    await diagram()
    expect(host()).toHaveAttribute('inert')
    expect(frozenNote()).toBeInTheDocument()
    await act(async () => server.release())
    await waitFor(() => expect(host()).not.toHaveAttribute('inert'))
  })
})
