import { act, render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { MemoryRouter, Route, Routes } from 'react-router-dom'
import { afterEach, beforeAll, describe, expect, it, vi } from 'vitest'
import { CartoModelPage } from './CartoModelPage'

// Modèle : ce qui est saisi dans l'inspecteur pendant l'aller-retour d'un enregistrement
// (ticket 8ec42b4f, critère 3). Le dessin lui-même, rechargé après l'enregistrement, attend
// un choix d'usage (inerte pendant l'attente, ou modifications gardées) : pas de cas ici.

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
  connectedCallback() {
    FakeDiagram.instances.push(this)
  }
  loadModel(model: Record<string, unknown>) {
    this.loaded = model
    return Promise.resolve({ warnings: [] })
  }
  save() {
    return { modele: { id: 'MOD-BOUTIQUE' }, graphique: { vues: {} }, nouvellesRelations: [] }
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
  // `hold` retient la réponse du `PUT` jusqu'à `release()`.
  const server = { puts: [] as { objets: unknown[] }[], hold: false, release: () => undefined as void }
  const answer = (body: unknown) => ({ ok: true, status: 200, text: () => Promise.resolve(JSON.stringify(body)) })
  FakeDiagram.instances = []
  vi.stubGlobal(
    'fetch',
    vi.fn((path: string, init?: RequestInit) => {
      let body: unknown = {}
      if (init?.method === 'PUT') {
        server.puts.push(JSON.parse(String(init.body)) as { objets: unknown[] })
        const written = () => answer({ ...SUMMARY, revision: 'draft:3', created_relations: [] })
        if (!server.hold) return Promise.resolve(written())
        return new Promise((resolve) => {
          server.release = () => resolve(written())
        })
      } else if (path === '/api/session') body = { authenticated: true, capabilities: ['cartographie:read', 'cartographie:write'] }
      else if (path === `${BASE}/modeles/boutique`) body = SUMMARY
      // Comme le serveur après un enregistrement : le modèle relu n'est plus le même objet
      // pour le composant, qui est recréé.
      else if (path === `${BASE}/modeles/boutique/hydrate`) body = { ...HYDRATED, revision: server.puts.length }
      else if (path === `${BASE}/objets/application/APP-BOUTIQUE`) body = APP
      else if (path === `${BASE}/objets/document-metier/OBJ-COMMANDE`) body = ORDER
      else if (path.includes('/referentiels/valeurs')) body = { slug: 'x', links: [] }
      return Promise.resolve(answer(body))
    }),
  )
  render(
    <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
      <MemoryRouter initialEntries={['/cartographie/modeles/boutique']}>
        <Routes>
          <Route path="/cartographie/modeles/:slug" element={<CartoModelPage />} />
        </Routes>
      </MemoryRouter>
    </QueryClientProvider>,
  )
  return server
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
