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
    { id: 'Colis', domain: 'expedition', dataset: 'Colis', consultable: true, key: 'expedition/Colis', found: true },
    { id: 'Commande', domain: 'expedition', dataset: 'Commande', consultable: true, key: 'expedition/Commande', found: true },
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
  const served = { diagram, detail: DETAIL as unknown }
  const calls: string[] = []
  vi.stubGlobal(
    'fetch',
    vi.fn((path: string, init?: RequestInit) => {
      if ((init?.method ?? 'GET') === 'GET') calls.push(path)
      let body: unknown = {}
      let status = 200
      if (path === '/api/session') body = { authenticated: true, capabilities }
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
  return { served, calls, client }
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

  it('le composant reçoit le texte et l’annexe du serveur, en lecture seule', async () => {
    setup('/domaines/expedition?vue=diagramme')
    const element = await drawn()
    expect(element.sources).toEqual([{ mermaid: DIAGRAM.mermaid, extend: DIAGRAM.extend }])
    // Même avec le droit d'écrire la curation : rien ne se modifie depuis ce dessin.
    expect(element.readonly).toBe(true)
    expect(screen.getByRole('region', { name: 'Diagramme entité-relation du domaine' })).toContainElement(element)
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
    expect(element.readonly).toBe(true)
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

  it('une lectrice sans droit d’écriture voit le même diagramme', async () => {
    setup('/domaines/expedition?vue=diagramme', DIAGRAM, ['curation:read'])
    const element = await drawn()
    expect(element.readonly).toBe(true)
    expect(element.sources[0].mermaid).toBe(DIAGRAM.mermaid)
  })
})
