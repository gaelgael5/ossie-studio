import { act, render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { MemoryRouter, Route, Routes, useLocation } from 'react-router-dom'
import { afterEach, beforeAll, describe, expect, it, vi } from 'vitest'
import { DomainPage } from './DomainsPage'
import type { ClassSchemaResolver, ClassSource } from '../urbanClass'

// Diagramme entité-relation d'un domaine (tickets docflow ca36a0b8, 5d908702 et 947f7416) : l'onglet
// « Diagramme », le texte et l'annexe donnés au composant, la lecture seule, le délégué de
// chargement des boîtes par référence, la sélection et ses propriétés, la détection d'un
// changement du modèle et le rechargement qui garde les places, la référence cassée, le
// domaine vide. Le composant `<urban-class>` est remplacé par un élément qui note ce qu'on
// lui donne : son dessin se vérifie dans un navigateur, pas ici.

vi.mock('../workspace', () => ({ useWorkspace: () => ({ spaceId: 's1', branchId: 'b1' }) }))
vi.mock('../urbanClass', async (importOriginal) => ({
  ...(await importOriginal<typeof import('../urbanClass')>()),
  loadUrbanClass: () => Promise.resolve(),
}))

class FakeClass extends HTMLElement {
  readonly = false
  structure = 'component'
  schemaResolver: ClassSchemaResolver | null = null
  sources: ClassSource[] = []
  places: Record<string, { x: number; y: number }> = {}
  setSource(source: ClassSource) {
    this.sources.push(source)
  }
  getSource() {
    return this.sources[this.sources.length - 1]
  }
  getModel() {
    return { genre: 'er', boxes: Object.entries(this.places).map(([id, position]) => ({ id, label: id, position })) }
  }
}

beforeAll(() => {
  customElements.define('urban-class', FakeClass)
})

const BASE = '/api/spaces/s1/branches/b1/domains'
const DETAIL = {
  name: 'expedition',
  label: 'Expédition',
  description: '',
  consultable: 2,
  virtual: 0,
  assets: [],
  warnings: [],
  datasets: [
    {
      name: 'Colis',
      source: 'logistique.public.colis',
      consultable: true,
      derived: false,
      asset: null,
      description: 'Un colis expédié',
      fields: [
        { name: 'id', expression: 'id', description: '', label: '', datatype: 'Integer', property: '' },
        { name: 'commande_id', expression: 'commande_id', description: '', label: '', datatype: 'Integer', property: '' },
      ],
      primary_key: ['id'],
      unique_keys: [],
    },
    {
      name: 'Commande',
      source: 'logistique.public.commande',
      consultable: true,
      derived: false,
      asset: null,
      description: '',
      fields: [{ name: 'id', expression: 'id', description: '', label: '', datatype: 'Integer', property: '' }],
      primary_key: ['id'],
      unique_keys: [],
    },
  ],
  relationships: [{ name: 'colis_commande', from_dataset: 'Colis', to_dataset: 'Commande', from_columns: ['commande_id'], to_columns: ['id'] }],
  references: [{ name: 'colis_parent', from_dataset: 'Colis', field: 'parent', to_dataset: 'Colis', kind: 'field', cardinality: '' }],
  datatypes: ['String', 'Integer'],
}
const reference = (dataset: string) => ({ contenu: 'reference', reference: { cle: `expedition/${dataset}`, type: 'dataset', nom: dataset } })
const DIAGRAM = {
  mermaid: 'erDiagram\n  Colis\n  Commande\n  %% @r-1\n  Colis }o--|| Commande : "colis_commande"\n',
  extend: { version: 1, items: { Colis: reference('Colis'), Commande: reference('Commande') } },
  entities: [
    { id: 'Colis', domain: 'expedition', dataset: 'Colis', consultable: true, key: 'expedition/Colis', found: true, place: 'Colis' },
    { id: 'Commande', domain: 'expedition', dataset: 'Commande', consultable: true, key: 'expedition/Commande', found: true, place: 'Commande' },
  ],
  relations: [{ id: 'r-1', kind: 'relationship', name: 'colis_commande', domain: 'expedition', from: 'expedition/Colis', to: 'expedition/Commande' }],
  skipped: [],
  revision: 'aaaa',
}
// Le diagramme d'un dataset (ticket 947f7416) : Colis, son voisin Commande, la relation et
// une référence de Colis vers lui-même (pointillé).
const DATASET_DIAGRAM = {
  ...DIAGRAM,
  mermaid: `${DIAGRAM.mermaid}  %% @r-2\n  Colis }o..|| Colis : "colis_parent"\n`,
  relations: [...DIAGRAM.relations, { id: 'r-2', kind: 'reference', name: 'colis_parent', domain: 'expedition', from: 'expedition/Colis', to: 'expedition/Colis' }],
  revision: 'dddd',
}
const EMPTY = { mermaid: 'erDiagram\n', extend: { version: 1, items: {} }, entities: [], relations: [], skipped: [], revision: 'vide' }

function Address() {
  const location = useLocation()
  return <output data-testid="address">{location.pathname + location.search}</output>
}

/** Ouvre la page d'un domaine ; `served.diagram` est ce que le serveur rend au moment de
 * l'appel, les tests le changent pour simuler une modification faite ailleurs. */
function setup(url: string, diagram: unknown = DIAGRAM, capabilities = ['curation:read', 'curation:write']) {
  const served = { diagram, detail: DETAIL as unknown, refuse: false, snapshots: null as unknown }
  const calls: string[] = []
  const writes: { method: string; path: string; body: unknown }[] = []
  vi.stubGlobal(
    'fetch',
    vi.fn((path: string, init?: RequestInit) => {
      const method = init?.method ?? 'GET'
      if (method === 'GET') calls.push(path)
      else writes.push({ method, path, body: init?.body ? JSON.parse(String(init.body)) : undefined })
      let body: unknown = {}
      let status = 200
      if (method !== 'GET' && served.refuse) {
        status = 403
        body = { error: 'forbidden', error_args: {} }
      } else if (path === '/api/session') body = { authenticated: true, capabilities }
      else if (path === `${BASE}/expedition/diagram`) body = served.diagram
      else if (path === `${BASE}/expedition/datasets/Colis/diagram`) body = DATASET_DIAGRAM
      else if (path.startsWith(`${BASE}/expedition/datasets/`) && path.endsWith('/diagram')) {
        status = 404
        body = { error: 'dataset_not_found', error_args: { detail: 'Fantôme' } }
      } else if (path === `${BASE}/expedition/class-diagrams`) body = { diagrams: [], datasets: [] }
      else if (path === `${BASE}/expedition/diagram/schema?cle=expedition%2FColis`) body = { title: 'Colis', type: 'object', properties: { id: { type: 'integer' } } }
      else if (path.startsWith(`${BASE}/expedition/diagram/schema`)) {
        status = 404
        body = { error: 'domain_dataset_not_found', error_args: {} }
      } else if (path === `${BASE}/expedition`) body = served.detail
      else if (path.startsWith('/api/spaces/s1/branches/b1/definitions?')) body = { definitions: [], problems: [], domains: [], total: 0 }
      // Ticket 91a40b5e : les clichés d'un diagramme ; `served.snapshots` absent, la liste
      // ne répond rien d'utile et le bouton n'apparaît pas.
      else if (path.startsWith('/api/spaces/s1/branches/b1/cliches?') && served.snapshots) body = served.snapshots
      return Promise.resolve({ ok: status < 400, status, text: () => Promise.resolve(JSON.stringify(body)) })
    }),
  )
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  render(
    <QueryClientProvider client={client}>
      <MemoryRouter initialEntries={[url]}>
        <Routes>
          <Route
            path="/domaines/:name"
            element={
              <>
                <DomainPage />
                <Address />
              </>
            }
          />
        </Routes>
      </MemoryRouter>
    </QueryClientProvider>,
  )
  return { served, calls, writes, client }
}

/** L'élément `<urban-class>` une fois qu'il a reçu son premier diagramme. */
async function drawn(): Promise<FakeClass> {
  let element: FakeClass | null = null
  await waitFor(() => {
    element = document.querySelector<FakeClass>('urban-class')
    expect(element?.sources.length).toBeGreaterThan(0)
  })
  return element as unknown as FakeClass
}

function emit(element: FakeClass, type: string, detail: unknown): CustomEvent {
  const event = new CustomEvent(type, { detail, cancelable: true })
  act(() => {
    element.dispatchEvent(event)
  })
  return event
}

afterEach(() => {
  vi.unstubAllGlobals()
})

describe('Diagramme d’un domaine', () => {
  it('la page du domaine a deux onglets ; « Diagramme » se lit dans l’adresse', async () => {
    setup('/domaines/expedition')
    const tabs = await screen.findByRole('tablist')
    expect(within(tabs).getByRole('tab', { name: 'Datasets' })).toHaveAttribute('aria-selected', 'true')
    expect(document.querySelector('urban-class')).toBeNull()
    await userEvent.click(within(tabs).getByRole('tab', { name: 'Diagramme' }))
    expect(screen.getByTestId('address')).toHaveTextContent('/domaines/expedition?vue=diagramme')
    expect(within(tabs).getByRole('tab', { name: 'Diagramme' })).toHaveAttribute('aria-selected', 'true')
    await drawn()
    await userEvent.click(within(tabs).getByRole('tab', { name: 'Datasets' }))
    expect(screen.getByTestId('address')).toHaveTextContent('/domaines/expedition')
    expect(screen.getByTestId('address')).not.toHaveTextContent('vue=')
    expect(document.querySelector('urban-class')).toBeNull()
  })

  it('le composant reçoit le texte et l’annexe du serveur ; avec le droit, les boîtes se déplacent (2edcc93e)', async () => {
    setup('/domaines/expedition?vue=diagramme')
    const element = await drawn()
    expect(element.sources).toEqual([{ mermaid: DIAGRAM.mermaid, extend: DIAGRAM.extend }])
    // Le droit de modifier les diagrammes de classes : hors lecture seule, en mode « host »
    // (seule la place des boîtes change dans le dessin).
    expect(element.readonly).toBe(false)
    expect(element.structure).toBe('host')
    expect(screen.getByRole('region', { name: 'Diagramme entité-relation du domaine' })).toContainElement(element)
    // Rien de déplacé : rien à enregistrer.
    expect(screen.getByRole('button', { name: 'Enregistrer la mise en page' })).toBeDisabled()
  })

  it('le délégué de chargement demande au serveur le schéma du dataset référencé', async () => {
    const { calls } = setup('/domaines/expedition?vue=diagramme')
    const element = await drawn()
    const schema = await element.schemaResolver?.({ cle: 'expedition/Colis', type: 'dataset', nom: 'Colis' })
    expect(schema).toEqual({ title: 'Colis', type: 'object', properties: { id: { type: 'integer' } } })
    expect(calls).toContain(`${BASE}/expedition/diagram/schema?cle=expedition%2FColis`)
    // Un dataset qui n'existe plus : le délégué échoue, le composant le dira.
    await expect(element.schemaResolver?.({ cle: 'expedition/Tarif', type: 'dataset', nom: 'Tarif' })).rejects.toBeTruthy()
  })

  it('la sélection est interceptée et montre les propriétés du dataset ou de la relationship', async () => {
    setup('/domaines/expedition?vue=diagramme')
    const element = await drawn()
    const panel = screen.getByRole('complementary', { name: 'Propriétés' })
    expect(within(panel).getByText('Cliquez une entité ou une relation pour voir ses propriétés.')).toBeInTheDocument()

    const selected = emit(element, 'urban-class-select', { items: [{ id: 'Colis', kind: 'box' }] })
    expect(selected.defaultPrevented).toBe(true)
    expect(within(panel).getByRole('heading', { name: 'Colis' })).toBeInTheDocument()
    expect(within(panel).getByText('Un colis expédié')).toBeInTheDocument()
    const rows = within(within(panel).getByRole('table')).getAllByRole('row')
    expect(rows.map((row) => row.textContent)).toEqual(['ChampTypeClés', 'idIntegerPK', 'commande_idIntegerFK'])

    // Un attribut montre son dataset.
    emit(element, 'urban-class-select', { items: [{ id: 'Commande#1', kind: 'attribute' }] })
    expect(within(panel).getByRole('heading', { name: 'Commande' })).toBeInTheDocument()

    emit(element, 'urban-class-select', { items: [{ id: 'r-1', kind: 'relation' }] })
    expect(within(panel).getByRole('heading', { name: 'colis_commande' })).toBeInTheDocument()
    expect(panel).toHaveTextContent('De Colis (commande_id)')
    expect(panel).toHaveTextContent('Vers Commande (id)')

    emit(element, 'urban-class-select', { items: [] })
    expect(within(panel).getByText('Cliquez une entité ou une relation pour voir ses propriétés.')).toBeInTheDocument()
  })

  it('un lien tracé dans le dessin n’ajoute rien : l’événement est annulé', async () => {
    setup('/domaines/expedition?vue=diagramme')
    const element = await drawn()
    const traced = emit(element, 'urban-class-connect', { from: 'Colis', to: 'Commande' })
    expect(traced.defaultPrevented).toBe(true)
    expect(element.sources).toHaveLength(1)
  })

  it('le modèle change ailleurs : un bandeau le dit, « Recharger » redessine en gardant les places', async () => {
    const { served, client } = setup('/domaines/expedition?vue=diagramme')
    const element = await drawn()
    element.places = { Colis: { x: 208, y: 106 }, Commande: { x: 16, y: 16 } }
    expect(screen.queryByText('Le modèle a changé depuis l’ouverture du diagramme.')).toBeNull()

    // Une colonne ajoutée ailleurs : même texte, autre empreinte ; et un dataset de plus.
    served.diagram = {
      ...DIAGRAM,
      mermaid: DIAGRAM.mermaid.replace('  Commande\n', '  Commande\n  Tarif\n'),
      extend: { version: 1, items: { ...DIAGRAM.extend.items, Tarif: reference('Tarif') } },
      entities: [...DIAGRAM.entities, { id: 'Tarif', domain: 'expedition', dataset: 'Tarif', consultable: true, key: 'expedition/Tarif', found: true }],
      revision: 'bbbb',
    }
    await act(() => client.refetchQueries({ queryKey: ['domainDiagram'] }))
    expect(await screen.findByText('Le modèle a changé depuis l’ouverture du diagramme.')).toBeInTheDocument()
    // Rien n'est redessiné tant que l'utilisateur ne le demande pas.
    expect(element.sources).toHaveLength(1)

    await userEvent.click(screen.getByRole('button', { name: 'Recharger' }))
    await waitFor(() => expect(element.sources).toHaveLength(2))
    const reloaded = element.sources[1]
    expect(reloaded.mermaid).toContain('Tarif')
    expect(reloaded.extend?.items).toEqual({
      Colis: { ...reference('Colis'), position: { x: 208, y: 106 } },
      Commande: { ...reference('Commande'), position: { x: 16, y: 16 } },
      // Le nouveau dataset n'a pas de place : le composant le range sous les autres.
      Tarif: reference('Tarif'),
    })
    expect(screen.queryByText('Le modèle a changé depuis l’ouverture du diagramme.')).toBeNull()
  })

  it('une référence qui ne se résout pas est dite au-dessus du dessin, par le nom du dataset', async () => {
    setup('/domaines/expedition?vue=diagramme')
    const element = await drawn()
    expect(screen.queryByRole('alert')).toBeNull()
    emit(element, 'urban-class-error', { code: 'REFERENCE_UNRESOLVED', message: '404', id: 'Commande' })
    expect(screen.getByRole('alert')).toHaveTextContent('Le contenu d’une boîte n’a pas pu être chargé : Commande. Le reste du diagramme est intact.')
    // Une autre erreur du composant n'est pas une référence cassée.
    emit(element, 'urban-class-error', { code: 'PARSE_ERROR', message: 'ligne 3' })
    expect(screen.getAllByRole('alert')).toHaveLength(1)
  })

  it('un domaine sans dataset : un état vide, pas de composant', async () => {
    setup('/domaines/expedition?vue=diagramme', EMPTY)
    expect(await screen.findByText(/Ce domaine n’a pas encore de dataset : il n’y a rien à dessiner/)).toBeInTheDocument()
    expect(document.querySelector('urban-class')).toBeNull()
  })

  it('ticket 947f7416 : l’action « Diagramme » d’un dataset ouvre le diagramme du dataset et de ses voisins', async () => {
    const { calls } = setup('/domaines/expedition')
    await userEvent.click(await screen.findByRole('link', { name: 'Diagramme de Colis' }))
    expect(screen.getByTestId('address')).toHaveTextContent('/domaines/expedition?vue=diagramme&dataset=Colis')
    const element = await drawn()
    expect(calls).toContain(`${BASE}/expedition/datasets/Colis/diagram`)
    expect(element.sources[0].mermaid).toBe(DATASET_DIAGRAM.mermaid)
    expect(element.readonly).toBe(false)
    expect(screen.getByRole('region', { name: 'Diagramme de Colis' })).toContainElement(element)
    // Critère 2 : une référence se reconnaît dans le panneau Propriétés.
    emit(element, 'urban-class-select', { items: [{ id: 'r-2', kind: 'relation' }] })
    const panel = screen.getByRole('complementary', { name: 'Propriétés' })
    expect(within(panel).getByRole('heading', { name: 'colis_parent' })).toBeInTheDocument()
    expect(panel).toHaveTextContent('référence')
    expect(panel).toHaveTextContent('De Colis par le champ parent')
    // Critère 10 : un clic sur une boîte voisine montre ce dataset.
    emit(element, 'urban-class-select', { items: [{ id: 'Commande', kind: 'box' }] })
    expect(within(panel).getByRole('heading', { name: 'Commande' })).toBeInTheDocument()
    // Retour au domaine entier par la liste des diagrammes.
    await userEvent.click(screen.getByRole('button', { name: 'Domaine entier' }))
    expect(screen.getByTestId('address')).toHaveTextContent('/domaines/expedition?vue=diagramme')
    expect(screen.getByTestId('address')).not.toHaveTextContent('dataset=')
  })

  it('ticket 947f7416, critère 12 : un dataset introuvable est dit, l’écran n’est pas vide', async () => {
    setup('/domaines/expedition?vue=diagramme&dataset=Fant%C3%B4me')
    expect(await screen.findByText('Dataset introuvable : Fantôme.')).toBeInTheDocument()
    expect(document.querySelector('urban-class')).toBeNull()
  })

  it('une lectrice sans droit d’écriture voit le même diagramme, en lecture seule, sans rien à enregistrer', async () => {
    const { writes } = setup('/domaines/expedition?vue=diagramme', DIAGRAM, ['curation:read'])
    const element = await drawn()
    expect(element.readonly).toBe(true)
    expect(element.sources[0].mermaid).toBe(DIAGRAM.mermaid)
    expect(screen.queryByRole('button', { name: 'Enregistrer la mise en page' })).toBeNull()
    // Même si le composant annonçait un déplacement, rien ne part.
    emit(element, 'urban-class-change', { mermaid: DIAGRAM.mermaid, extend: DIAGRAM.extend })
    expect(screen.queryByText('Mise en page modifiée')).toBeNull()
    await userEvent.keyboard('{Control>}s{/Control}')
    expect(writes).toEqual([])
  })

  // Ticket 2edcc93e : déplacer les boîtes et garder leur position.
  it('2edcc93e, critère 1 : déplacer puis « Enregistrer la mise en page » range la place de chaque boîte sous sa clé', async () => {
    const { writes } = setup('/domaines/expedition?vue=diagramme')
    const element = await drawn()
    const button = screen.getByRole('button', { name: 'Enregistrer la mise en page' })
    expect(button).toBeDisabled()
    element.places = { Colis: { x: 208.4, y: 106 }, Commande: { x: 16, y: 15.6 } }
    emit(element, 'urban-class-change', { mermaid: DIAGRAM.mermaid, extend: DIAGRAM.extend })
    expect(screen.getByText('Mise en page modifiée')).toBeInTheDocument()
    expect(button).toBeEnabled()
    await userEvent.click(button)
    await waitFor(() =>
      expect(writes).toEqual([
        // Toutes les boîtes, par nom de dataset (la clé `place` du serveur), en entiers.
        { method: 'PUT', path: `${BASE}/expedition/diagram/layout`, body: { positions: { Colis: { x: 208, y: 106 }, Commande: { x: 16, y: 16 } } } },
      ]),
    )
    await waitFor(() => expect(screen.queryByText('Mise en page modifiée')).toBeNull())
    expect(button).toBeDisabled()
    // Le dessin n'est pas refait : les boîtes sont déjà où il faut.
    expect(element.sources).toHaveLength(1)
  })

  it('2edcc93e, critère 2 : le diagramme d’un dataset range sa mise en page à part, aussi par Ctrl+S', async () => {
    const { writes } = setup('/domaines/expedition?vue=diagramme&dataset=Colis')
    const element = await drawn()
    element.places = { Colis: { x: 40, y: 50 }, Commande: { x: 300, y: 50 } }
    emit(element, 'urban-class-change', { mermaid: DATASET_DIAGRAM.mermaid, extend: DATASET_DIAGRAM.extend })
    await userEvent.keyboard('{Control>}s{/Control}')
    await waitFor(() =>
      expect(writes).toEqual([
        { method: 'PUT', path: `${BASE}/expedition/datasets/Colis/diagram/layout`, body: { positions: { Colis: { x: 40, y: 50 }, Commande: { x: 300, y: 50 } } } },
      ]),
    )
  })

  it('2edcc93e, critère 4 : une demande de changer la structure ne change rien et n’écrit rien', async () => {
    const { writes } = setup('/domaines/expedition?vue=diagramme')
    const element = await drawn()
    const apply = vi.fn()
    expect(emit(element, 'urban-class-request', { action: 'remove', args: { id: 'Colis' }, apply }).defaultPrevented).toBe(true)
    expect(apply).not.toHaveBeenCalled()
    expect(screen.getByText('Ce diagramme est une vue : seule la place des boîtes se modifie ici.')).toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Enregistrer la mise en page' })).toBeDisabled()
    expect(element.sources).toHaveLength(1)
    expect(writes).toEqual([])
  })

  it('2edcc93e : un refus du serveur est dit, la mise en page reste à enregistrer', async () => {
    const { served, writes } = setup('/domaines/expedition?vue=diagramme')
    const element = await drawn()
    served.refuse = true
    element.places = { Colis: { x: 1, y: 2 }, Commande: { x: 3, y: 4 } }
    emit(element, 'urban-class-change', { mermaid: DIAGRAM.mermaid, extend: DIAGRAM.extend })
    await userEvent.click(screen.getByRole('button', { name: 'Enregistrer la mise en page' }))
    await waitFor(() => expect(writes).toHaveLength(1))
    expect(await screen.findByRole('alert')).toBeInTheDocument()
    expect(screen.getByText('Mise en page modifiée')).toBeInTheDocument()
  })

  it('2edcc93e : « Recharger » garde aussi une place déplacée et pas encore enregistrée', async () => {
    const { served, client } = setup('/domaines/expedition?vue=diagramme')
    const element = await drawn()
    element.places = { Colis: { x: 500, y: 9 }, Commande: { x: 16, y: 16 } }
    emit(element, 'urban-class-change', { mermaid: DIAGRAM.mermaid, extend: DIAGRAM.extend })
    served.diagram = { ...DIAGRAM, revision: 'cccc' }
    await act(() => client.refetchQueries({ queryKey: ['domainDiagram'] }))
    await userEvent.click(await screen.findByRole('button', { name: 'Recharger' }))
    await waitFor(() => expect(element.sources).toHaveLength(2))
    expect(element.sources[1].extend?.items.Colis.position).toEqual({ x: 500, y: 9 })
    expect(screen.getByText('Mise en page modifiée')).toBeInTheDocument()
  })

  // Ticket 91a40b5e : un diagramme de datasets s'expose comme les autres diagrammes, chacun
  // sous sa clé (le domaine entier, un dataset et ses voisins).
  it.each([
    ['du domaine', '/domaines/expedition?vue=diagramme', 'expedition'],
    ['d’un dataset et de ses voisins', '/domaines/expedition?vue=diagramme&dataset=Colis', 'expedition%2FColis'],
  ])('91a40b5e : « Exposer sur un site tiers » sur le diagramme %s', async (_label, url, key) => {
    const { served, calls } = setup(url)
    served.snapshots = { items: [], can_expose: true, published: true }
    await drawn()
    expect(await screen.findByRole('button', { name: 'Exposer sur un site tiers' })).toBeEnabled()
    expect(calls).toContain(`/api/spaces/s1/branches/b1/cliches?genre=classes&cle=${key}`)
    expect(screen.getByRole('button', { name: 'Clichés exposés (0)' })).toBeInTheDocument()
  })

  // Ticket d3278ec4 : exposer un diagramme de datasets demande de pouvoir modifier les
  // domaines ; le serveur le dit (`can_expose`). Une lectrice des domaines voit la liste
  // des clichés exposés, en lecture, sans « Exposer », « Recadrer » ni « Supprimer ».
  const SNAPSHOT = {
    id: '11111111-1111-4111-8111-111111111111',
    state: 'ok',
    path: '/public/cliches/11111111-1111-4111-8111-111111111111.png',
    format: 'png',
    view: null,
    view_name: null,
    frame: { cx: 0, cy: 0, width: 800, height: 600, zoom: 1 },
    created_at: '2026-12-10T10:00:00+00:00',
    computed_at: '2026-12-10T10:00:00+00:00',
    last_loaded_at: null,
    pointed: true,
  }
  it.each([
    ['du domaine', '/domaines/expedition?vue=diagramme'],
    ['d’un dataset et de ses voisins', '/domaines/expedition?vue=diagramme&dataset=Colis'],
  ])('d3278ec4 : lectrice des domaines, diagramme %s : liste en lecture, ni Exposer, ni Recadrer, ni Supprimer', async (_label, url) => {
    const { served } = setup(url, DIAGRAM, ['curation:read'])
    served.snapshots = { items: [SNAPSHOT], can_expose: false, published: true, frame: {}, formats: ['png', 'svg'] }
    await drawn()
    await userEvent.click(await screen.findByRole('button', { name: 'Clichés exposés (1)' }))
    const dialog = await screen.findByRole('dialog')
    expect(within(dialog).getByRole('button', { name: 'Copier le lien' })).toBeInTheDocument()
    expect(within(dialog).queryByRole('button', { name: 'Recadrer' })).toBeNull()
    expect(within(dialog).queryByRole('button', { name: 'Supprimer' })).toBeNull()
    expect(screen.queryByRole('button', { name: 'Exposer sur un site tiers' })).toBeNull()
  })

  it('d3278ec4 : qui peut modifier les domaines expose, recadre et supprime', async () => {
    const { served } = setup('/domaines/expedition?vue=diagramme')
    served.snapshots = { items: [SNAPSHOT], can_expose: true, published: true, frame: {}, formats: ['png', 'svg'] }
    await drawn()
    expect(await screen.findByRole('button', { name: 'Exposer sur un site tiers' })).toBeEnabled()
    await userEvent.click(screen.getByRole('button', { name: 'Clichés exposés (1)' }))
    const dialog = await screen.findByRole('dialog')
    expect(within(dialog).getByRole('button', { name: 'Recadrer' })).toBeInTheDocument()
    expect(within(dialog).getByRole('button', { name: 'Supprimer' })).toBeInTheDocument()
  })

  it('91a40b5e : sans le droit d’exposer ni cliché, pas de bouton', async () => {
    const { served, calls } = setup('/domaines/expedition?vue=diagramme', DIAGRAM, ['curation:read'])
    served.snapshots = { items: [], can_expose: false, published: true }
    await drawn()
    await waitFor(() => expect(calls).toContain('/api/spaces/s1/branches/b1/cliches?genre=classes&cle=expedition'))
    expect(screen.queryByRole('button', { name: 'Exposer sur un site tiers' })).toBeNull()
  })
})
