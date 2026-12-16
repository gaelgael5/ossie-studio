import { render, screen } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { MemoryRouter } from 'react-router-dom'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import type { CartoCatalog, CartoObjectSummary, CartoTypeSummary } from '../apiClient'
import { ObjectsTab } from './ObjectsTab'

// Ticket be0a1e4b : les colonnes se choisissent et se gardent pour chaque pastille, et le menu
// « Colonnes » ne propose que les propriétés que porte la sélection.

function obj(key: string, type: string, archimate: string, isRelation = false): CartoObjectSummary {
  return {
    key, type, ref: `${type}/${key}`, type_title: type, archimate, name: key, excerpt: '',
    properties: [], relations: 0, is_relation: isRelation, source: null, target: null, path: '', dates: null, state: null,
  }
}

const OBJECTS = [
  obj('Caisse', 'application', 'ApplicationComponent'),
  obj('Stock', 'application', 'ApplicationComponent'),
  obj('Roman', 'livre', 'BusinessObject'),
  obj('Atlas', 'livre', 'BusinessObject'),
  obj('Stock vers caisse', 'flux', 'Flow', true),
]
const column = (name: string, title: string, types: string[]) => ({
  name, title, kind: 'text', array: false, enum: null, types, schema: { type: 'string' }, display: null,
})
const PROPERTIES = [
  column('version', 'Version', ['application']),
  column('isbn', 'ISBN', ['livre']),
  column('nom', 'Responsable', ['application', 'livre']),
  column('debit', 'Débit', ['flux']),
]
const VALUES = {
  'application/Caisse': { version: '2.1', nom: 'Alice' },
  'livre/Roman': { isbn: '978-1', nom: 'Bob' },
  'flux/Stock vers caisse': { debit: '10' },
}
const TYPES: CartoTypeSummary[] = [
  { slug: 'application', title: 'Application', archimate: 'ApplicationComponent', path: '', properties: 2, objects: 2, state: null },
  { slug: 'livre', title: 'Livre', archimate: 'BusinessObject', path: '', properties: 2, objects: 2, state: null },
  { slug: 'flux', title: 'Flux', archimate: 'Flow', path: '', properties: 1, objects: 1, state: null },
]
const CATALOG = {
  archimate: '',
  layers: [],
  base: [],
  types: [
    { name: 'ApplicationComponent', kind: 'element' },
    { name: 'BusinessObject', kind: 'element' },
    { name: 'Flow', kind: 'relation' },
  ],
} as unknown as CartoCatalog

function setup(properties: unknown[] = PROPERTIES) {
  vi.stubGlobal(
    'fetch',
    vi.fn((path: string) => {
      const body = path.endsWith('/objets-colonnes') ? { properties, values: VALUES, icons: {} } : {}
      return Promise.resolve({ ok: true, status: 200, text: () => Promise.resolve(JSON.stringify(body)) })
    }),
  )
  return render(
    <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
      <MemoryRouter>
        <ObjectsTab spaceId="s1" branchId="b1" catalog={CATALOG} types={TYPES} objects={OBJECTS} editable={false} />
      </MemoryRouter>
    </QueryClientProvider>,
  )
}

const VIEW_KEY = 'ossie.carto.objects.view'
const stored = () => JSON.parse(window.localStorage.getItem(VIEW_KEY) ?? '{}')

async function openColumns(user: ReturnType<typeof userEvent.setup>) {
  // Le menu reste ouvert d'une pastille à l'autre : le bouton le referme.
  if (!screen.queryByRole('group', { name: 'Colonnes' })) await user.click(screen.getByRole('button', { name: /^Colonnes/ }))
  return screen.findByRole('group', { name: 'Colonnes' })
}

beforeEach(() => window.localStorage.clear())
afterEach(() => {
  vi.unstubAllGlobals()
  vi.restoreAllMocks()
  window.localStorage.clear()
})

const pill = (name: string) => screen.getByRole('button', { name: new RegExp(`^${name} \\d+$`) })
const header = (name: RegExp) => screen.queryByRole('columnheader', { name })

describe('colonnes par type d’objet (ticket be0a1e4b)', () => {
  it('une colonne cochée sur « Application » n’est pas sur « Tous » et revient avec « Application »', async () => {
    setup()
    const user = userEvent.setup()
    await user.click(screen.getByRole('button', { name: 'Liste' }))
    await user.click(pill('Application'))
    await openColumns(user)
    await user.click(await screen.findByRole('checkbox', { name: /Version/ }))
    expect(header(/Version/)).toBeInTheDocument()
    await user.click(pill('Tous'))
    expect(header(/Version/)).not.toBeInTheDocument()
    await user.click(pill('Application'))
    expect(header(/Version/)).toBeInTheDocument()
    expect(stored().columnsByType).toEqual({ application: ['version'] })
    expect(stored().columns ?? []).toEqual([])
  })

  it('retrouvée après un rechargement de la page', async () => {
    const first = setup()
    const user = userEvent.setup()
    await user.click(screen.getByRole('button', { name: 'Liste' }))
    await user.click(pill('Application'))
    await openColumns(user)
    await user.click(await screen.findByRole('checkbox', { name: /Version/ }))
    first.unmount()
    vi.unstubAllGlobals()
    setup()
    await user.click(pill('Application'))
    expect(await screen.findByRole('columnheader', { name: /Version/ })).toBeInTheDocument()
  })

  it('le menu se limite aux propriétés du type ; « Tous » les liste toutes ; « Relations » celles des relations', async () => {
    setup()
    const user = userEvent.setup()
    await user.click(screen.getByRole('button', { name: 'Liste' }))
    await user.click(pill('Application'))
    let menu = await openColumns(user)
    await screen.findByRole('checkbox', { name: /Version/ })
    expect(screen.getAllByRole('checkbox')).toHaveLength(2)
    expect(menu).not.toHaveTextContent('ISBN')
    expect(menu).not.toHaveTextContent('Débit')
    await user.click(pill('Tous'))
    menu = await openColumns(user)
    expect(screen.getAllByRole('checkbox')).toHaveLength(4)
    await user.click(pill('Relations'))
    menu = await openColumns(user)
    expect(menu).toHaveTextContent('Débit')
    expect(screen.getAllByRole('checkbox')).toHaveLength(1)
  })

  it('une colonne gardée pour un type qui ne porte plus la propriété est écartée sans erreur', async () => {
    window.localStorage.setItem(VIEW_KEY, JSON.stringify({ display: 'list', columnsByType: { application: ['isbn', 'version'] } }))
    setup()
    const user = userEvent.setup()
    await user.click(pill('Application'))
    expect(await screen.findByRole('columnheader', { name: /Version/ })).toBeInTheDocument()
    expect(header(/ISBN/)).not.toBeInTheDocument()
  })

  it('l’ancienne valeur `columns` devient la liste de « Tous »', async () => {
    window.localStorage.setItem(VIEW_KEY, JSON.stringify({ display: 'list', columns: ['nom'] }))
    setup()
    const user = userEvent.setup()
    expect(await screen.findByRole('columnheader', { name: /Responsable/ })).toBeInTheDocument()
    await user.click(pill('Livre'))
    expect(header(/Responsable/)).not.toBeInTheDocument()
  })

  it('stockage indisponible : l’écran fonctionne, les choix valent pour la visite', async () => {
    vi.spyOn(Storage.prototype, 'getItem').mockImplementation(() => {
      throw new Error('denied')
    })
    vi.spyOn(Storage.prototype, 'setItem').mockImplementation(() => {
      throw new Error('denied')
    })
    setup()
    const user = userEvent.setup()
    await user.click(screen.getByRole('button', { name: 'Liste' }))
    await user.click(pill('Livre'))
    await openColumns(user)
    await user.click(await screen.findByRole('checkbox', { name: /ISBN/ }))
    expect(header(/ISBN/)).toBeInTheDocument()
    await user.click(pill('Tous'))
    await user.click(pill('Livre'))
    expect(header(/ISBN/)).toBeInTheDocument()
  })

  it('le compteur du bouton compte les colonnes de la sélection en cours', async () => {
    setup()
    const user = userEvent.setup()
    await user.click(screen.getByRole('button', { name: 'Liste' }))
    await user.click(pill('Application'))
    await user.click(await screen.findByRole('button', { name: 'Colonnes' }))
    await openColumns(user)
    await user.click(await screen.findByRole('checkbox', { name: /Version/ }))
    await user.click(screen.getByRole('checkbox', { name: /Responsable/ }))
    expect(screen.getByRole('button', { name: 'Colonnes (2)' })).toBeInTheDocument()
    await user.click(pill('Livre'))
    expect(screen.getByRole('button', { name: 'Colonnes' })).toBeInTheDocument()
    await user.click(pill('Application'))
    expect(screen.getByRole('button', { name: 'Colonnes (2)' })).toBeInTheDocument()
  })
})
