import { render, screen, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { MemoryRouter, Route, Routes } from 'react-router-dom'
import { afterEach, describe, expect, it, vi } from 'vitest'
import type { CartoLiaisonRelation, CartoLiaisons } from '../apiClient'
import { CartoLiaisonsPage } from './CartoLiaisonsPage'

// Page « Liaisons » de la cartographie (ticket 12fd37ad) : onglet « Permises par
// ArchiMate » (lettres de la table d'Archi, calculées par le serveur), onglet « Réellement
// reliées » (nombre de relations par type, relation plus permise mise en évidence), filtres
// communs, détail d'une case, page vide, lecture seule.

vi.mock('../workspace', () => ({ useWorkspace: () => ({ spaceId: 's1', branchId: 'b1' }) }))

const BASE = '/api/spaces/s1/branches/b1/cartographie'
const SVG = '<svg viewBox="0 0 24 24"></svg>'

const archimate = (name: string, kind: 'element' | 'relation', label: string, layer = '') => ({
  name,
  kind,
  layer,
  label,
  definition: '',
  icon: SVG,
  attributes: [],
  relations: [],
  verbs: { out: label.toLowerCase(), in: label.toLowerCase() },
})

const CATALOG = {
  archimate: '3.2',
  layers: [
    { key: 'strategy', label: 'Stratégie' },
    { key: 'business', label: 'Métier' },
    { key: 'application', label: 'Application' },
    { key: 'technology', label: 'Technologie' },
  ],
  base: [],
  types: [
    archimate('BusinessActor', 'element', 'Acteur métier', 'business'),
    archimate('BusinessProcess', 'element', 'Processus métier', 'business'),
    archimate('ApplicationComponent', 'element', 'Composant applicatif', 'application'),
    archimate('Composition', 'relation', 'Composition'),
    archimate('Aggregation', 'relation', 'Agrégation'),
    archimate('Assignment', 'relation', 'Affectation'),
    archimate('Realization', 'relation', 'Réalisation'),
    archimate('Serving', 'relation', 'Sert'),
    archimate('Access', 'relation', 'Accès'),
    archimate('Influence', 'relation', 'Influence'),
    archimate('Triggering', 'relation', 'Déclenchement'),
    archimate('Flow', 'relation', 'Flux'),
    archimate('Specialization', 'relation', 'Spécialisation'),
    archimate('Association', 'relation', 'Association'),
  ],
}

const LETTERS: [string, string][] = [
  ['Composition', 'c'],
  ['Aggregation', 'g'],
  ['Assignment', 'i'],
  ['Realization', 'r'],
  ['Serving', 'v'],
  ['Access', 'a'],
  ['Influence', 'n'],
  ['Triggering', 't'],
  ['Flow', 'f'],
  ['Specialization', 's'],
  ['Association', 'o'],
]
const SPACE_RELATIONS: Record<string, string[]> = { Flow: ['flux'], Serving: ['sert'], Composition: ['composition'] }

function end(type: string, key: string, name: string) {
  return { ref: `${type}/${key}`, key, name, type }
}

function relation(type: string, key: string, source: ReturnType<typeof end>, cible: ReturnType<typeof end>, permise = true): CartoLiaisonRelation {
  return { ref: `${type}/${key}`, key, name: '', type, source, cible, permise }
}

const CRM = end('application', 'APP-CRM', 'CRM')
const ERP = end('application', 'APP-ERP', 'ERP')

const LIAISONS: CartoLiaisons = {
  types: [
    { slug: 'acteur', title: 'Acteur', archimate: 'BusinessActor', layer: 'business' },
    { slug: 'application', title: 'Application', archimate: 'ApplicationComponent', layer: 'application' },
    { slug: 'processus-metier', title: 'Processus métier', archimate: 'BusinessProcess', layer: 'business' },
  ],
  relations: LETTERS.map(([name, lettre]) => ({ name, lettre, types: SPACE_RELATIONS[name] ?? [] })),
  relation_types: [
    { slug: 'composition', title: 'Composition', archimate: 'Composition' },
    { slug: 'flux', title: 'Flux', archimate: 'Flow' },
    { slug: 'sert', title: 'Sert', archimate: 'Serving' },
  ],
  permises: [
    {
      source: 'application',
      cible: 'processus-metier',
      // Ce que la table d'Archi permet d'ApplicationComponent vers BusinessProcess.
      archimate: ['Realization', 'Serving', 'Triggering', 'Flow', 'Association'],
      // Sert y est désactivé par le type source.
      desactives: ['sert'],
      ajoutes: [],
    },
    {
      source: 'application',
      cible: 'application',
      archimate: ['Composition', 'Aggregation', 'Flow', 'Association'],
      desactives: [],
      ajoutes: [],
    },
    {
      source: 'acteur',
      cible: 'processus-metier',
      archimate: ['Assignment', 'Association'],
      desactives: [],
      // Un couple ajouté hors ArchiMate par le type source.
      ajoutes: ['composition'],
    },
  ],
  reliees: [
    {
      source: 'application',
      cible: 'application',
      types: [{ slug: 'flux', relations: [1, 2, 3, 4, 5].map((i) => relation('flux', `FLX-${i}`, CRM, ERP)) }],
      non_permises: 0,
    },
    {
      source: 'acteur',
      cible: 'processus-metier',
      types: [
        {
          slug: 'composition',
          relations: [relation('composition', 'CMP-X', end('acteur', 'ACT-CLIENT', 'Client'), end('processus-metier', 'PRC-VENTE', 'Vente'), false)],
        },
      ],
      non_permises: 1,
    },
  ],
  hors_matrice: [],
}

const OBJECTS = [
  { key: 'APP-CRM', type: 'application', name: 'CRM', archimate: 'ApplicationComponent' },
  { key: 'PRC-VENTE', type: 'processus-metier', name: 'Vente', archimate: 'BusinessProcess' },
].map((o) => ({ ...o, ref: `${o.type}/${o.key}`, type_title: o.type, excerpt: '', properties: [], relations: 0, is_relation: false, source: null, target: null, path: 'p', dates: null, state: null }))

function setup(options: { capabilities?: string[]; liaisons?: CartoLiaisons; at?: string } = {}) {
  const capabilities = options.capabilities ?? ['cartographie:read', 'cartographie:write']
  const calls: string[] = []
  vi.stubGlobal(
    'fetch',
    vi.fn((path: string) => {
      calls.push(path)
      let body: unknown = {}
      if (path === '/api/session') body = { authenticated: true, capabilities }
      else if (path === `${BASE}/catalogue`) body = CATALOG
      else if (path === `${BASE}/liaisons`) body = options.liaisons ?? LIAISONS
      else if (path === `${BASE}/objets`) body = { readonly: false, objects: OBJECTS }
      else if (path.endsWith('/cibles-permises')) body = { types: ['processus-metier'] }
      else if (path.includes('/relations-permises')) body = { archimate: ['Flow'], types: [] }
      return Promise.resolve({ ok: true, status: 200, text: () => Promise.resolve(JSON.stringify(body)) })
    }),
  )
  render(
    <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
      <MemoryRouter initialEntries={[options.at ?? '/cartographie/liaisons']}>
        <Routes>
          <Route path="/cartographie/liaisons" element={<CartoLiaisonsPage />} />
          <Route path="/cartographie/objets/:type/:key" element={<p>fiche de l’objet</p>} />
        </Routes>
      </MemoryRouter>
    </QueryClientProvider>,
  )
  return calls
}

afterEach(() => vi.unstubAllGlobals())

const rowHeads = (table: HTMLElement) => within(table).getAllByRole('rowheader').map((th) => th.textContent)
const colHeads = (table: HTMLElement) => within(table).getAllByRole('columnheader').slice(1).map((th) => th.textContent)

describe('Page « Liaisons » — onglet « Permises par ArchiMate »', () => {
  it('lit les liaisons calculées par le serveur ; la matrice des types, lignes source, colonnes cible', async () => {
    const calls = setup()
    const table = await screen.findByRole('table', { name: 'Permises par ArchiMate' })
    expect(calls).toContain(`${BASE}/liaisons`)
    expect(screen.getByRole('heading', { level: 1, name: 'Liaisons' })).toBeInTheDocument()
    // Plus d'entrée de menu : un retour vers la liste des types, d'où l'on vient.
    expect(screen.getByRole('link', { name: '← Retour aux types' })).toHaveAttribute('href', '/cartographie/types')
    expect(screen.getByRole('tab', { name: 'Permises par ArchiMate' })).toHaveAttribute('aria-selected', 'true')
    expect(rowHeads(table)).toEqual(['Acteur', 'Application', 'Processus métier'])
    expect(colHeads(table)).toEqual(['Acteur', 'Application', 'Processus métier'])
  })

  it('Application → Processus métier : les relations de la table ArchiMate, et rien d’autre (critère 1)', async () => {
    setup()
    const cell = await screen.findByRole('button', {
      name: 'Application → Processus métier : Réalisation, Sert, Déclenchement, Flux, Association',
    })
    const letters = [...cell.querySelectorAll('.carto-liaison-letter')].map((l) => l.textContent)
    expect(letters).toEqual(['r', 'v', 't', 'f', 'o'])
    // En gras : un type de l'espace la porte (Flux) ; en clair : aucun (Sert y est désactivé).
    const off = [...cell.querySelectorAll('.carto-liaison-letter-off')].map((l) => l.textContent)
    expect(off).toEqual(['r', 'v', 't', 'o'])
    // Légende : chaque relation, et sous elle les types de l'espace qui la spécialisent.
    const legend = screen.getByRole('group', { name: 'Légende' })
    expect(within(legend).getByText('Flux', { selector: '.carto-liaison-legend-types' })).toBeInTheDocument()
  })

  it('clic sur une case : relations permises, types de l’espace qui les portent, créer une relation du couple', async () => {
    setup()
    const user = userEvent.setup()
    await user.click(await screen.findByRole('button', { name: /^Application → Processus métier :/ }))
    const detail = screen.getByRole('region', { name: 'Détail de la case' })
    expect(within(detail).getByText('Application → Processus métier')).toBeInTheDocument()
    expect(within(detail).getByText('Réalisation')).toBeInTheDocument()
    const serving = within(detail).getByText('Sert', { selector: 'strong' }).closest('li') as HTMLElement
    expect(serving).toHaveTextContent('désactivée')
    const flow = within(detail).getByText('Flux', { selector: 'strong' }).closest('li') as HTMLElement
    expect(within(flow).getByText('Flux', { selector: 'li' })).toBeInTheDocument()
    // Créer une relation de ce couple : objets des deux types, puis « Nouvelle relation ».
    expect(await within(detail).findByRole('combobox', { name: 'Objet source (Application)' })).toHaveValue('application/APP-CRM')
    expect(within(detail).getByRole('combobox', { name: 'Objet cible (Processus métier)' })).toHaveValue('processus-metier/PRC-VENTE')
    await user.click(within(detail).getByRole('button', { name: 'Nouvelle relation…' }))
    expect(await screen.findByRole('dialog', { name: 'Nouvelle relation' })).toBeInTheDocument()
  })

  it('un couple ajouté hors ArchiMate par le type source : « + », expliqué dans le détail', async () => {
    setup()
    const user = userEvent.setup()
    const cell = await screen.findByRole('button', {
      name: 'Acteur → Processus métier : Affectation, Association, hors ArchiMate : Composition',
    })
    expect([...cell.querySelectorAll('.carto-liaison-letter')].map((l) => l.textContent)).toEqual(['i', 'o', '+'])
    await user.click(cell)
    const detail = screen.getByRole('region', { name: 'Détail de la case' })
    expect(within(detail).getByText('hors ArchiMate')).toBeInTheDocument()
    expect(within(detail).getByText('Composition', { selector: 'li' })).toBeInTheDocument()
  })

  it('sans « Cartographie : modifier », la page se lit, sans création de relation', async () => {
    setup({ capabilities: ['cartographie:read'] })
    const user = userEvent.setup()
    await user.click(await screen.findByRole('button', { name: /^Application → Processus métier :/ }))
    const detail = screen.getByRole('region', { name: 'Détail de la case' })
    expect(within(detail).queryByText('Créer une relation de ce couple')).not.toBeInTheDocument()
  })

  it('filtre par type de relation : seules les cases qui la permettent, avec sa seule lettre', async () => {
    setup()
    const user = userEvent.setup()
    await screen.findByRole('table')
    await user.selectOptions(screen.getByRole('combobox', { name: 'Relation' }), 'a:Serving')
    const cell = screen.getByRole('button', { name: 'Application → Processus métier : Sert' })
    expect(cell).toHaveTextContent(/^v$/)
    expect(screen.queryByRole('button', { name: /^Application → Application :/ })).not.toBeInTheDocument()
    // Un type de l'espace vaut la relation ArchiMate qu'il spécialise.
    await user.selectOptions(screen.getByRole('combobox', { name: 'Relation' }), 't:flux')
    expect(screen.getByRole('button', { name: 'Application → Application : Flux' })).toBeInTheDocument()
  })
})

describe('Page « Liaisons » — onglet « Réellement reliées »', () => {
  it('5 flux entre deux applications : la case montre « Flux 5 », un clic liste les 5 relations (critère 2)', async () => {
    setup()
    const user = userEvent.setup()
    await user.click(await screen.findByRole('tab', { name: 'Réellement reliées' }))
    const cell = screen.getByRole('button', { name: 'Application → Application : Flux 5' })
    expect(cell).toHaveTextContent('Flux 5')
    await user.click(cell)
    const detail = screen.getByRole('region', { name: 'Détail de la case' })
    const links = within(detail).getAllByRole('link')
    expect(links).toHaveLength(5)
    expect(links[0]).toHaveTextContent('CRM — Flux → ERP')
    expect(links[0]).toHaveAttribute('href', '/cartographie/objets/application/APP-CRM')
    await user.click(links[0])
    expect(await screen.findByText('fiche de l’objet')).toBeInTheDocument()
  })

  it('une relation non permise : sa case est mise en évidence, la liste la signale (critère 3)', async () => {
    setup({ at: '/cartographie/liaisons?onglet=reliees' })
    const cell = await screen.findByRole('button', { name: 'Acteur → Processus métier : Composition 1 · 1 relation non permise' })
    expect(cell).toHaveClass('carto-liaison-refused')
    expect(screen.getByRole('button', { name: 'Application → Application : Flux 5' })).not.toHaveClass('carto-liaison-refused')
    const user = userEvent.setup()
    await user.click(cell)
    const detail = screen.getByRole('region', { name: 'Détail de la case' })
    expect(within(detail).getByText(/1 relation de cette case n’est plus permise/)).toBeInTheDocument()
    expect(within(detail).getByText('plus permise')).toBeInTheDocument()
  })

  it('« masquer les lignes et colonnes vides » : seules celles qui ont une relation restent', async () => {
    setup({ at: '/cartographie/liaisons?onglet=reliees' })
    const user = userEvent.setup()
    const table = await screen.findByRole('table', { name: 'Réellement reliées' })
    expect(rowHeads(table)).toHaveLength(3)
    await user.click(screen.getByRole('checkbox', { name: 'Masquer les lignes et colonnes vides' }))
    const hidden = screen.getByRole('table', { name: 'Réellement reliées' })
    expect(rowHeads(hidden)).toEqual(['Acteur', 'Application'])
    expect(colHeads(hidden)).toEqual(['Application', 'Processus métier'])
  })
})

describe('Page « Liaisons » — commun aux deux onglets', () => {
  it('filtre « couche applicative » : seules les lignes et colonnes des types applicatifs restent (critère 4)', async () => {
    setup()
    const user = userEvent.setup()
    await screen.findByRole('table')
    const layers = screen.getByRole('group', { name: 'Couche' })
    // Seules les couches des types de l'espace sont proposées.
    expect(within(layers).getAllByRole('button').map((b) => b.textContent)).toEqual(['Métier', 'Application'])
    await user.click(within(layers).getByRole('button', { name: 'Application' }))
    const table = screen.getByRole('table')
    expect(rowHeads(table)).toEqual(['Application'])
    expect(colHeads(table)).toEqual(['Application'])
    await user.click(screen.getByRole('tab', { name: 'Réellement reliées' }))
    expect(rowHeads(screen.getByRole('table'))).toEqual(['Application'])
  })

  it('recherche sur le nom d’un type', async () => {
    setup()
    const user = userEvent.setup()
    await screen.findByRole('table')
    await user.type(screen.getByRole('searchbox', { name: 'Rechercher un type…' }), 'proc')
    expect(rowHeads(screen.getByRole('table'))).toEqual(['Processus métier'])
    await user.clear(screen.getByRole('searchbox', { name: 'Rechercher un type…' }))
    await user.type(screen.getByRole('searchbox', { name: 'Rechercher un type…' }), 'zzz')
    expect(screen.getByText('Aucun type ne correspond aux filtres.')).toBeInTheDocument()
  })

  it('aucun type dans l’espace : la page le dit et renvoie vers la liste des types (critère 5)', async () => {
    setup({ liaisons: { ...LIAISONS, types: [], permises: [], reliees: [] } })
    expect(await screen.findByText(/Aucun type dans l’espace/)).toBeInTheDocument()
    expect(screen.getByRole('link', { name: 'Ouvrir la liste des types' })).toHaveAttribute('href', '/cartographie/types')
    expect(screen.queryByRole('table')).not.toBeInTheDocument()
  })
})
