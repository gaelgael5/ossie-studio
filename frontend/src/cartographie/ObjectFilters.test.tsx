import { render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { MemoryRouter } from 'react-router-dom'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import type { CartoCatalog, CartoObjectSummary, CartoTypeSummary } from '../apiClient'
import { ObjectsTab } from './ObjectsTab'
import { type Condition, compareColumn, filterObjects, matches } from './objectFilters'

// Ticket 7cbf87be : colonnes et filtres avancés de la vue Objets.

function obj(key: string, type: string, typeTitle: string): CartoObjectSummary {
  return {
    key, type, ref: `${type}/${key}`, type_title: typeTitle, archimate: 'ApplicationComponent', name: key, excerpt: '',
    properties: [], relations: 0, is_relation: false, source: null, target: null, path: '', dates: null, state: null,
  }
}

const OBJECTS = [
  obj('APP-A', 'application', 'Application'),
  obj('APP-B', 'application', 'Application'),
  obj('APP-C', 'application', 'Application'),
  obj('PRC-A', 'processus', 'Processus'),
  obj('PRC-B', 'processus', 'Processus'),
]
const VALUES: Record<string, Record<string, unknown>> = {
  'application/APP-A': { referent: 'Alice LEBLANC' },
  'application/APP-B': { referent: 'Alice Leblanc' },
  'application/APP-C': { referent: 'LE BLANC alice', tags: ['Java', 'Go'] },
}
const REFERENT = {
  name: 'referent', title: 'Référent architecture', kind: 'text', array: false, enum: null,
  types: ['application'], schema: { type: 'string' }, display: null,
}
const TAGS = { ...REFERENT, name: 'tags', title: 'Tags', array: true, schema: { type: 'array', items: { type: 'string' } } }

const keysOf = (conditions: Condition[]) => filterObjects(OBJECTS, conditions, VALUES).map((o) => o.key)

describe('filtres avancés : la logique', () => {
  it('contient « blanc » : les 3 applications, quelle que soit la casse', () => {
    expect(keysOf([{ prop: 'referent', op: 'contains', value: 'blanc' }])).toEqual(['APP-A', 'APP-B', 'APP-C'])
  })

  it('est vide : les 2 processus ; est égal à « alice leblanc » : deux graphies', () => {
    expect(keysOf([{ prop: 'referent', op: 'empty' }])).toEqual(['PRC-A', 'PRC-B'])
    expect(keysOf([{ prop: 'referent', op: 'eq', value: 'alice leblanc' }])).toEqual(['APP-A', 'APP-B'])
  })

  it('deux conditions : intersection (Type est parmi Application ET Référent contient)', () => {
    expect(
      keysOf([
        { prop: '@type', op: 'in', values: ['application'] },
        { prop: 'referent', op: 'contains', value: 'le blanc' },
      ]),
    ).toEqual(['APP-C'])
  })

  it('propriété tableau : vraie si au moins un élément la remplit', () => {
    expect(keysOf([{ prop: 'tags', op: 'eq', value: 'go' }])).toEqual(['APP-C'])
  })

  it('nombres, dates, booléens', () => {
    expect(matches(5, { prop: 'x', op: 'between', value: '1', to: '9' })).toBe(true)
    expect(matches('2026-12-03', { prop: 'x', op: 'before', value: '2027-01-01' })).toBe(true)
    expect(matches(true, { prop: 'x', op: 'true' })).toBe(true)
    expect(matches(undefined, { prop: 'x', op: 'neq', value: 'a' })).toBe(true)
  })

  it('tri d’une colonne : les cellules vides à la fin, dans les deux sens', () => {
    expect(['b', undefined, 'a'].sort((x, y) => compareColumn(x, y, 1))).toEqual(['a', 'b', undefined])
    expect(['b', undefined, 'a'].sort((x, y) => compareColumn(x, y, -1))).toEqual(['b', 'a', undefined])
  })
})

const TYPES: CartoTypeSummary[] = [
  { slug: 'application', title: 'Application', archimate: 'ApplicationComponent', path: '', properties: 1, objects: 3, state: null },
  { slug: 'processus', title: 'Processus', archimate: 'BusinessProcess', path: '', properties: 0, objects: 2, state: null },
]
const CATALOG = { archimate: '', layers: [], base: [], types: [] } as unknown as CartoCatalog

function setup(properties: unknown[] = [REFERENT, TAGS], contentRefs: string[] = []) {
  vi.stubGlobal(
    'fetch',
    vi.fn((path: string) => {
      const body = path.endsWith('/objets-colonnes')
        ? { properties, values: VALUES, icons: {} }
        : path.includes('/objets/contenu?')
          ? { refs: contentRefs }
          : {}
      return Promise.resolve({ ok: true, status: 200, text: () => Promise.resolve(JSON.stringify(body)) })
    }),
  )
  render(
    <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
      <MemoryRouter>
        <ObjectsTab spaceId="s1" branchId="b1" catalog={CATALOG} types={TYPES} objects={OBJECTS} editable={false} />
      </MemoryRouter>
    </QueryClientProvider>,
  )
}

beforeEach(() => window.localStorage.clear())
afterEach(() => {
  vi.unstubAllGlobals()
  window.localStorage.clear()
})

const rows = () => screen.getAllByRole('row').slice(1).map((r) => r.textContent ?? '')

describe('colonnes et filtres : l’écran', () => {
  it('colonne « Référent architecture » : les 5 objets restent, les processus ont une cellule vide', async () => {
    setup()
    const user = userEvent.setup()
    await user.click(screen.getByRole('button', { name: 'Liste' }))
    await user.click(screen.getByRole('button', { name: 'Colonnes' }))
    await user.click(await screen.findByRole('checkbox', { name: /Référent architecture/ }))
    expect(screen.getByRole('columnheader', { name: /Référent architecture/ })).toBeInTheDocument()
    expect(rows()).toHaveLength(5)
    expect(rows().filter((r) => r.includes('BLANC') || r.includes('Leblanc'))).toHaveLength(3)
    // Gardée d'une visite à l'autre.
    expect(JSON.parse(window.localStorage.getItem('ossie.carto.objects.view')!).columns).toEqual(['referent'])
  })

  it('filtre « contient blanc » : pastille, retrait par la croix', async () => {
    setup()
    const user = userEvent.setup()
    await user.click(screen.getByRole('button', { name: 'Liste' }))
    await user.click(screen.getByRole('button', { name: 'Filtres' }))
    const editor = await screen.findByRole('group', { name: 'Filtres' })
    await waitFor(() => expect(within(editor).getByRole('combobox', { name: 'Propriété' })).toBeInTheDocument())
    await user.selectOptions(within(editor).getByRole('combobox', { name: 'Propriété' }), 'referent')
    await user.selectOptions(within(editor).getByRole('combobox', { name: 'Opérateur' }), 'contains')
    await user.type(within(editor).getByLabelText('Valeur'), 'blanc')
    await user.click(within(editor).getByRole('button', { name: 'Ajouter le filtre' }))
    expect(screen.getByText(/Référent architecture contient blanc/)).toBeInTheDocument()
    expect(rows()).toHaveLength(3)
    await user.click(screen.getByRole('button', { name: 'Retirer le filtre « Référent architecture contient blanc »' }))
    expect(rows()).toHaveLength(5)
  })

  it('aucun objet ne remplit les filtres : « Retirer les filtres »', async () => {
    window.localStorage.setItem(
      'ossie.carto.objects.view',
      JSON.stringify({ display: 'list', filters: [{ prop: 'referent', op: 'eq', value: 'personne' }] }),
    )
    setup()
    const clear = await screen.findByRole('button', { name: 'Retirer les filtres' })
    await userEvent.setup().click(clear)
    expect(rows()).toHaveLength(5)
  })

  it('propriété retirée d’un type : colonne et filtre gardés sont ignorés, sans erreur', async () => {
    window.localStorage.setItem(
      'ossie.carto.objects.view',
      JSON.stringify({ display: 'list', columns: ['disparue'], filters: [{ prop: 'disparue', op: 'notempty' }] }),
    )
    setup()
    await waitFor(() => expect(rows()).toHaveLength(5))
    expect(screen.queryByRole('columnheader', { name: /disparue/ })).not.toBeInTheDocument()
  })
})

describe('recherche dans le texte intégral (Gael, 18/12/2026)', () => {
  it('un objet trouvé par le serveur dans son contenu s’ajoute à ceux trouvés par leur nom', async () => {
    setup([REFERENT, TAGS], ['processus/PRC-B'])
    const user = userEvent.setup()
    await user.type(screen.getByRole('searchbox'), 'APP-A')
    await waitFor(() => expect(screen.getByRole('link', { name: 'PRC-B' })).toBeInTheDocument())
    expect(screen.getByRole('link', { name: 'APP-A' })).toBeInTheDocument()
    expect(screen.queryByRole('link', { name: 'APP-B' })).not.toBeInTheDocument()
    const calls = (fetch as unknown as { mock: { calls: string[][] } }).mock.calls.map((c) => c[0])
    expect(calls).toContain('/api/spaces/s1/branches/b1/cartographie/objets/contenu?q=APP-A')
  })
})
