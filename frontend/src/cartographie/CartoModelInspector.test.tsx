import { act, render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { MemoryRouter, Route, Routes } from 'react-router-dom'
import { afterEach, beforeAll, describe, expect, it, vi } from 'vitest'
import { CartoModelPage } from './CartoModelPage'
import type { ArchimateDelegates } from './urbanArchimate'

// Inspecteur du diagramme d'un modèle (epic « Property grid », ticket 5468fbed).
vi.mock('../workspace', () => ({ useWorkspace: () => ({ spaceId: 's1', branchId: 'b1' }) }))
vi.mock('./urbanArchimate', async (importOriginal) => ({
  ...(await importOriginal<typeof import('./urbanArchimate')>()),
  loadUrbanArchimate: () => Promise.resolve(),
}))

// Le composant urban-archimate remplacé : il signale la sélection par l'événement
// `selection`, comme le vrai (contrat 0.1.3).
class FakeDiagram extends HTMLElement {
  static last: FakeDiagram | null = null
  delegates: ArchimateDelegates = {}
  readOnly = false
  noProperties = false
  toolboxAccordeon = false
  loaded: Record<string, unknown> | null = null
  connectedCallback() {
    FakeDiagram.last = this
  }
  loadModel(model: Record<string, unknown>) {
    this.loaded = model
    return Promise.resolve({ warnings: [] })
  }
  save() {
    return SAVED
  }
  select(detail: Record<string, unknown>) {
    this.dispatchEvent(new CustomEvent('selection', { detail }))
  }
}

beforeAll(() => {
  customElements.define('urban-archimate', FakeDiagram)
})

const BASE = '/api/spaces/s1/branches/b1/cartographie'
const SAVED = {
  modele: { id: 'MOD-BOUTIQUE', regles: 'r', graphique: 'g', elements: ['APP-BOUTIQUE', 'OBJ-COMMANDE', 'OBJ-FACTURE'], relationships: ['REL-ECRIT'] },
  graphique: { vues: {} },
  nouvellesRelations: [],
}
const HYDRATED = {
  id: 'MOD-BOUTIQUE',
  regles: { chemin: 'r', data: {} },
  graphique: { chemin: 'g', data: {} },
  elements: ['APP-BOUTIQUE', 'OBJ-COMMANDE'],
  relationships: ['REL-ECRIT'],
  documents: [
    { chemin: 'a', data: { cle: 'APP-BOUTIQUE', type: 'application', nom: 'Boutique en ligne' } },
    { chemin: 'b', data: { cle: 'OBJ-COMMANDE', type: 'document-metier', nom: 'Commande' } },
    { chemin: 'c', data: { cle: 'REL-ECRIT', type: 'acces', nom: 'Écrit', source: 'APP-BOUTIQUE', cible: 'OBJ-COMMANDE' } },
  ],
}
const SUMMARY = {
  slug: 'boutique', id: 'MOD-BOUTIQUE', name: 'Boutique', description: '', path: 'p', graphic: 'g', rules: 'r',
  rules_name: 'standard', views: [], elements: 2, relationships: 1, keys: [], refs: [], unused_documents: 0, errors: 0,
  preview: { boxes: [], links: [] }, dates: null, state: null, problems: [],
}
const APP = {
  key: 'APP-BOUTIQUE', type: 'application', ref: 'application/APP-BOUTIQUE', type_title: 'Application', archimate: 'ApplicationComponent',
  name: 'Boutique en ligne', documentation: '', properties: { criticite: 3, pays: 'FR', statut: 'obsolete' }, source: null, target: null, path: 'a',
  schema: {
    type: 'object',
    properties: {
      criticite: { type: 'integer', minimum: 1, maximum: 5 },
      editeur: { type: 'string' },
      pays: { type: 'string' },
      statut: { type: 'string', enum: ['actif', 'obsolete'] },
    },
  },
  categories: { categories: [{ slug: 'classification', label: 'Classification' }], properties: { criticite: 'classification' } },
  // L'affichage par valeur de `pays` et ses icônes, rendus avec l'objet (tickets 1341837e, 4af73d7e).
  proprietes: {
    pays: { affichage: { valeurs: { FR: { icone: 'valide', couleur: '#2e7d32' } } } },
    statut: { affichage: { rendu: 'badge', valeurs: { obsolete: { couleur: '#c62828' } } } },
  },
  icones: { valide: { label: 'Validé', svg: 'M5 12l5 5 9-10' } },
  relations: { outgoing: [], incoming: [] }, dates: null, state: null, problems: [], models: [],
}
const REL = {
  key: 'REL-ECRIT', type: 'acces', ref: 'acces/REL-ECRIT', type_title: 'Accès', archimate: 'Access', name: 'Écrit',
  documentation: '', properties: { acces: 'Write' }, source: 'application/APP-BOUTIQUE', target: 'document-metier/OBJ-COMMANDE', path: 'c',
  ends: {
    source: { key: 'APP-BOUTIQUE', ref: 'application/APP-BOUTIQUE', name: 'Boutique en ligne', type_title: 'Application', archimate: 'ApplicationComponent', is_relation: false, exists: true },
    target: { key: 'OBJ-COMMANDE', ref: 'document-metier/OBJ-COMMANDE', name: 'Commande', type_title: 'Document', archimate: 'BusinessObject', is_relation: false, exists: true },
  },
  schema: {
    type: 'object',
    properties: {
      acces: { type: 'string', enum: ['Read', 'Write'], 'x-archimate': true },
      // Relation Flux → contrats (ticket 38b57b11) : sa propriété de base.
      contrats: { type: 'array', 'x-archimate': true, 'x-flow-contracts': true, items: { type: 'object', properties: { contrat: { type: 'string' }, operation: { type: 'string' } }, required: ['contrat'] } },
    },
  },
  categories: { categories: [], properties: {} },
  relations: { outgoing: [], incoming: [] }, dates: null, state: null, problems: [], models: [],
}

function setup(
  options: {
    capabilities?: string[]
    refuse?: boolean
    /** Ce que la fiche de l'application ou de la relation rend en plus (verrou…). */
    app?: Record<string, unknown>
    rel?: Record<string, unknown>
  } = {},
) {
  const puts: Record<string, unknown>[] = []
  const capabilities = options.capabilities ?? ['cartographie:read', 'cartographie:write']
  vi.stubGlobal(
    'fetch',
    vi.fn((path: string, init?: RequestInit) => {
      let status = 200
      let body: unknown = {}
      if (init?.method === 'PUT') {
        puts.push(JSON.parse(String(init.body)) as Record<string, unknown>)
        if (options.refuse) {
          status = 400
          body = {
            error: 'carto_model_object_refused',
            error_args: { key: 'application/APP-BOUTIQUE', reason: 'object_invalid', problems: [{ path: 'a', code: 'property_invalid', field: 'editeur', detail: 'trop long' }] },
          }
        } else body = { ...SUMMARY, revision: 'draft:3', created_relations: [] }
      } else if (path === '/api/session') body = { authenticated: true, capabilities }
      else if (path === `${BASE}/modeles/boutique`) body = SUMMARY
      else if (path === `${BASE}/modeles/boutique/hydrate`) body = HYDRATED
      else if (path === `${BASE}/objets/application/APP-BOUTIQUE`) body = { ...APP, ...options.app }
      else if (path === `${BASE}/objets/acces/REL-ECRIT`) body = { ...REL, ...options.rel }
      else if (path === `${BASE}/types/application/referentiels/valeurs`)
        body = {
          slug: 'application',
          links: [
            {
              referentiel: 'pays',
              proprietes: { pays: 'code' },
              properties: ['pays'],
              readable: true,
              choices: [
                { value: { pays: 'DE' }, label: 'DE', hint: 'Allemagne' },
                { value: { pays: 'FR' }, label: 'FR', hint: 'France' },
              ],
              truncated: false,
            },
          ],
        }
      else if (path === '/api/spaces/s1/branches/b1/contrats') body = { contracts: [{ key: 'CTR-PUSH', name: 'Push' }], problems: [], formats: [] }
      else if (path === '/api/spaces/s1/branches/b1/contrats/CTR-PUSH') body = { key: 'CTR-PUSH', operations: ['POST /events'], versions: [] }
      else if (path.includes('/referentiels/valeurs')) body = { slug: 'x', links: [] }
      return Promise.resolve({ ok: status < 400, status, text: () => Promise.resolve(JSON.stringify(body)) })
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
  return puts
}

afterEach(() => {
  vi.unstubAllGlobals()
  FakeDiagram.last = null
})

async function diagram(): Promise<FakeDiagram> {
  await waitFor(() => expect(FakeDiagram.last?.loaded).toBeTruthy())
  return FakeDiagram.last as FakeDiagram
}
const inspector = () => screen.getByRole('complementary', { name: 'Inspecteur du diagramme' })
const row = (key: string) => within(inspector()).getByTestId(`pg-row-${key}`)

async function pick(cle: string, kind = 'node') {
  const d = await diagram()
  act(() => d.select({ cle, kind, viewElementId: 'N1' }))
  await within(inspector()).findByRole('heading', { name: new RegExp(cle) })
}

describe('Diagramme d’un modèle — inspecteur (ticket 5468fbed)', () => {
  it('le panneau du composant est masqué ; rien de sélectionné : le modèle et ses comptes (critère 5)', async () => {
    setup()
    const d = await diagram()
    expect(d.noProperties).toBe(true)
    // Boîte à outils en accordéon (ticket 8a216933).
    expect(d.toolboxAccordeon).toBe(true)
    expect(within(inspector()).getByRole('region', { name: 'Modèle' })).toBeInTheDocument()
    expect(row('nom')).toHaveTextContent('Boutique')
    expect(row('elements')).toHaveTextContent('2')
    expect(row('relationships')).toHaveTextContent('1')
    // Clic dans le vide après un dessin : le modèle tel qu'il est dessiné.
    await pick('APP-BOUTIQUE')
    act(() => d.select({ cle: undefined, viewElementId: undefined, kind: null }))
    expect(await within(inspector()).findByRole('region', { name: 'Modèle' })).toBeInTheDocument()
    expect(row('elements')).toHaveTextContent('3')
  })

  it('un élément : son objet, Identité puis une section par catégorie, puis « Sans catégorie » (critère 1)', async () => {
    setup()
    await pick('APP-BOUTIQUE')
    const sections = within(inspector()).getAllByRole('region').map((r) => r.getAttribute('aria-label'))
    expect(sections).toEqual(expect.arrayContaining(['Identité', 'Classification', 'Sans catégorie']))
    expect(sections.indexOf('Identité')).toBeLessThan(sections.indexOf('Classification'))
    expect(sections.indexOf('Classification')).toBeLessThan(sections.indexOf('Sans catégorie'))
    expect(row('cle')).toHaveTextContent('APP-BOUTIQUE')
    expect(row('type')).toHaveTextContent('Application')
    expect(row('criticite')).toHaveTextContent('3 / 5')
    expect(within(inspector()).getByRole('link', { name: 'Ouvrir la fiche' })).toHaveAttribute('href', '/cartographie/objets/application/APP-BOUTIQUE')
    // Clé et type figés.
    expect(within(inspector()).queryByRole('button', { name: 'Modifier cle' })).not.toBeInTheDocument()
    expect(within(inspector()).queryByRole('button', { name: 'Modifier type' })).not.toBeInTheDocument()
  })

  it('modifier une propriété puis enregistrer le modèle : l’objet part avec le dessin (critère 2)', async () => {
    const puts = setup()
    await pick('APP-BOUTIQUE')
    const user = userEvent.setup()
    await user.click(within(inspector()).getByRole('button', { name: 'Modifier criticite' }))
    await user.click(within(inspector()).getByRole('radio', { name: '4' }))
    expect(row('criticite').className).toContain('modified')
    expect(screen.getByText('modifié, non enregistré')).toBeInTheDocument()
    await user.click(screen.getByRole('button', { name: 'Enregistrer' }))
    await waitFor(() => expect(puts).toHaveLength(1))
    expect(puts[0].objets).toEqual([
      { ref: 'application/APP-BOUTIQUE', name: 'Boutique en ligne', documentation: '', properties: { criticite: 4, pays: 'FR', statut: 'obsolete' } },
    ])
    expect(puts[0].modele).toEqual(SAVED.modele)
  })

  it('une propriété contrainte se choisit dans les valeurs du référentiel, avec son icône (ticket 10283112)', async () => {
    setup()
    await pick('APP-BOUTIQUE')
    await waitFor(() => expect(row('pays')).toHaveTextContent('référentiel'))
    // Gael : « je devrais pouvoir sélectionner dans une liste et voir l'icône choisie ».
    expect(row('pays')).toHaveTextContent('FR — France')
    expect(within(row('pays')).getByRole('img', { name: 'Validé' })).toHaveAttribute('fill', '#2e7d32')
    await userEvent.setup().click(within(inspector()).getByRole('button', { name: 'Modifier pays' }))
    // Les valeurs dans le rendu réglé (ticket 4af73d7e), l'icône dans le bouton de sa valeur.
    expect(within(row('pays')).getByRole('radio', { name: /FR — France/ })).toContainElement(within(row('pays')).getByRole('img', { name: 'Validé' }))
    await userEvent.setup().click(within(row('pays')).getByRole('radio', { name: /DE — Allemagne/ }))
    expect(row('pays')).toHaveTextContent('DE — Allemagne')
    expect(row('pays')).toHaveClass('modified')
    expect(within(row('pays')).queryByRole('img')).toBeNull()
  })

  it('un affichage par valeur réglé : le badge rouge « obsolete », comme sur la fiche (ticket 4af73d7e)', async () => {
    setup()
    await pick('APP-BOUTIQUE')
    await waitFor(() => expect(row('statut')).toHaveTextContent('obsolete'))
    const badge = row('statut').querySelector('.pv-badge') as HTMLElement
    expect(badge).toHaveClass('text-light')
    expect(badge.style.background).toBe('rgb(198, 40, 40)')
    // Sans affichage réglé : inchangée.
    expect(row('editeur').querySelector('.pv-badge')).toBeNull()
  })

  it('une relation : source et cible en lecture seule, ses propriétés éditables (critère 4)', async () => {
    setup()
    await pick('REL-ECRIT', 'connection')
    expect(row('source')).toHaveTextContent('APP-BOUTIQUE · Boutique en ligne')
    expect(row('cible')).toHaveTextContent('OBJ-COMMANDE · Commande')
    expect(within(inspector()).queryByRole('button', { name: 'Modifier source' })).not.toBeInTheDocument()
    expect(within(inspector()).queryByRole('button', { name: 'Modifier cible' })).not.toBeInTheDocument()
    expect(within(inspector()).getByRole('button', { name: 'Modifier acces' })).toBeInTheDocument()
  })

  it('choisir un contrat sur un flux active « Enregistrer » et part avec le modèle (Gael, 02/12)', async () => {
    const puts = setup({ capabilities: ['cartographie:read', 'cartographie:write', 'contrats:read'] })
    await pick('REL-ECRIT', 'connection')
    const user = userEvent.setup()
    await user.click(await within(inspector()).findByRole('button', { name: '+ Ajouter un contrat' }))
    // La fenêtre de recherche des contrats (ticket fef44da4) : rendue au-dessus de la page.
    const dialog = screen.getByRole('dialog', { name: 'Ajouter un contrat au flux' })
    await user.click(await within(dialog).findByRole('option', { name: /CTR-PUSH/ }))
    expect(screen.getByText('modifié, non enregistré')).toBeInTheDocument()
    await user.click(screen.getByRole('button', { name: 'Enregistrer' }))
    await waitFor(() => expect(puts).toHaveLength(1))
    expect(puts[0].objets).toEqual([
      { ref: 'acces/REL-ECRIT', name: 'Écrit', documentation: '', properties: { acces: 'Write', contrats: [{ contrat: 'CTR-PUSH' }] } },
    ])
  })

  it('plusieurs objets sélectionnés (« Tout sélectionner », Ctrl + A) : leur nombre par genre, pas la fiche du premier (ticket 85ad9e27)', async () => {
    setup()
    const d = await diagram()
    const nodes = ['APP-BOUTIQUE', 'OBJ-COMMANDE', 'OBJ-FACTURE'].map((cle) => ({ cle, kind: 'node' }))
    const all = [...nodes, { cle: 'REL-ECRIT', kind: 'connection' }, { cle: 'REL-LIT', kind: 'connection' }]
    // Le composant signale le premier objet en `cle` / `kind`, et tous en `elements`.
    act(() => d.select({ cle: 'APP-BOUTIQUE', kind: 'node', viewElementId: 'N1', elements: all, count: 5 }))
    expect(await within(inspector()).findByRole('status')).toHaveTextContent('Sélectionnés : 3 éléments, 2 relations')
    expect(within(inspector()).getByRole('region', { name: 'Sélection' })).toBeInTheDocument()
    expect(within(inspector()).queryByRole('heading', { name: /APP-BOUTIQUE/ })).not.toBeInTheDocument()
    // Notes et cadres comptés à part, au singulier quand il n'y en a qu'un.
    const more = [...all, { kind: 'note' }, { kind: 'cadre' }, { kind: 'cadre' }]
    act(() => d.select({ cle: 'APP-BOUTIQUE', kind: 'node', elements: more, count: 8 }))
    expect(await within(inspector()).findByRole('status')).toHaveTextContent(
      'Sélectionnés : 3 éléments, 2 relations, 1 note, 2 cadres',
    )
    // Un seul objet ensuite : sa fiche, comme avant (critère 3).
    act(() => d.select({ cle: 'APP-BOUTIQUE', kind: 'node', viewElementId: 'N1', elements: [nodes[0]], count: 1 }))
    await within(inspector()).findByRole('heading', { name: /APP-BOUTIQUE/ })
    // Plus rien : le modèle.
    act(() => d.select({ cle: undefined, kind: null, elements: [], count: 0 }))
    expect(await within(inspector()).findByRole('region', { name: 'Modèle' })).toBeInTheDocument()
  })

  it('une relation tracée et pas encore enregistrée : un message', async () => {
    setup()
    const d = await diagram()
    act(() => d.select({ cle: 'REL-NOUVELLE', kind: 'connection' }))
    expect(await within(inspector()).findByText(/REL-NOUVELLE/)).toHaveTextContent('créée à l’enregistrement du modèle')
  })

  it('nom vidé : message sous le champ, Enregistrer refusé ; refus du serveur sous la propriété en cause (critère 6)', async () => {
    setup({ refuse: true })
    await pick('APP-BOUTIQUE')
    const user = userEvent.setup()
    await user.click(within(inspector()).getByRole('button', { name: 'Modifier nom' }))
    await user.clear(within(inspector()).getByRole('textbox', { name: 'nom' }))
    await user.keyboard('{Enter}')
    await waitFor(() => expect(row('nom')).toHaveTextContent('requis'))
    // La page apprend l'invalidité un rendu après le message (JSON Forms, puis l'inspecteur) :
    // on attend l'état final (bug 6c2485bd).
    await waitFor(() => expect(screen.getByRole('button', { name: 'Enregistrer' })).toBeDisabled())
    // Le nom rétabli, une autre valeur est refusée par le serveur.
    await user.click(within(inspector()).getByRole('button', { name: 'Modifier nom' }))
    await user.type(within(inspector()).getByRole('textbox', { name: 'nom' }), 'Boutique{Enter}')
    await user.click(within(inspector()).getByRole('button', { name: 'Modifier editeur' }))
    await user.type(within(inspector()).getByRole('textbox', { name: 'editeur' }), 'Acme{Enter}')
    await waitFor(() => expect(screen.getByRole('button', { name: 'Enregistrer' })).toBeEnabled())
    await user.click(screen.getByRole('button', { name: 'Enregistrer' }))
    expect(await within(inspector()).findByRole('alert')).toHaveTextContent('Enregistrement refusé')
    expect(row('editeur')).toHaveTextContent('invalide')
    expect(screen.getByText(/L’objet « application\/APP-BOUTIQUE » modifié dans l’inspecteur est refusé/)).toBeInTheDocument()
  })

  it('sans le droit « Cartographie : modifier » : inspecteur en lecture (critère 7)', async () => {
    setup({ capabilities: ['cartographie:read'] })
    await pick('APP-BOUTIQUE')
    expect(row('criticite')).toHaveTextContent('3 / 5')
    expect(within(inspector()).queryByRole('button', { name: /^Modifier / })).not.toBeInTheDocument()
  })

  it('un objet verrouillé sur sa fiche : inspecteur en lecture seule, avec le message de la fiche (bug 8e3d90ce)', async () => {
    setup({ app: { locked: true, lock: { object: true, type: false, ends: [], by: 'object' } } })
    await pick('APP-BOUTIQUE')
    expect(within(inspector()).getByRole('status')).toHaveTextContent('Objet verrouillé sur sa fiche : levez le verrou pour le modifier.')
    expect(row('criticite')).toHaveTextContent('3 / 5')
    expect(within(inspector()).queryByRole('button', { name: /^Modifier / })).not.toBeInTheDocument()
    expect(screen.queryByText('modifié, non enregistré')).not.toBeInTheDocument()
  })

  it('une relation dont une extrémité est verrouillée : en lecture seule, l’extrémité nommée (bug 8e3d90ce)', async () => {
    const ends = ['document-metier/OBJ-COMMANDE']
    setup({ rel: { locked: true, lock: { object: false, type: false, ends, by: 'end' } } })
    await pick('REL-ECRIT', 'connection')
    expect(within(inspector()).getByRole('status')).toHaveTextContent('Relation verrouillée : elle touche un objet verrouillé (document-metier/OBJ-COMMANDE).')
    expect(within(inspector()).queryByRole('button', { name: /^Modifier / })).not.toBeInTheDocument()
    expect(within(inspector()).queryByRole('button', { name: '+ Ajouter un contrat' })).not.toBeInTheDocument()
  })

  it('un objet non verrouillé : aucun message de verrou, il reste modifiable (bug 8e3d90ce)', async () => {
    setup({ app: { locked: false, lock: { object: false, type: false, ends: [], by: null } } })
    await pick('APP-BOUTIQUE')
    expect(within(inspector()).queryByRole('status')).not.toBeInTheDocument()
    expect(within(inspector()).getByRole('button', { name: 'Modifier criticite' })).toBeInTheDocument()
  })
})
