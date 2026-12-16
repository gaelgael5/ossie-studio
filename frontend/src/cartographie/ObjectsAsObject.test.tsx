import { render, screen } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { MemoryRouter } from 'react-router-dom'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import type { CartoCatalog, CartoObjectSummary, CartoTypeSummary } from '../apiClient'
import { ObjectsTab } from './ObjectsTab'

// Ticket 09a64d56 : les objets d'un type de relation coché « vu comme un objet » se rangent
// avec les éléments dans l'onglet Objets, tout en restant des relations.

function obj(key: string, type: string, archimate: string, isRelation: boolean): CartoObjectSummary {
  return {
    key, type, ref: `${type}/${key}`, type_title: type, archimate, name: key, excerpt: '',
    properties: [], relations: 0, is_relation: isRelation, source: null, target: null, path: '', dates: null, state: null,
  }
}

const OBJECTS = [
  ...['Caisse', 'Stock', 'Livraison', 'Boutique', 'Compta'].map((k) => obj(k, 'application', 'ApplicationComponent', false)),
  ...['Commande vers stock', 'Stock vers caisse', 'Facture vers compta'].map((k) => obj(k, 'flux', 'Flow', true)),
  ...['Caisse sert boutique', 'Stock sert livraison'].map((k) => obj(k, 'service', 'Serving', true)),
]

function type(slug: string, title: string, archimate: string, asObject?: boolean): CartoTypeSummary {
  return { slug, title, archimate, path: '', properties: 0, objects: 0, state: null, as_object: asObject }
}

const CATALOG = {
  archimate: '',
  layers: [],
  base: [],
  types: [
    { name: 'ApplicationComponent', kind: 'element' },
    { name: 'Flow', kind: 'relation' },
    { name: 'Serving', kind: 'relation' },
  ],
} as unknown as CartoCatalog

function setup(types: CartoTypeSummary[], path = '/') {
  vi.stubGlobal(
    'fetch',
    vi.fn(() =>
      Promise.resolve({ ok: true, status: 200, text: () => Promise.resolve(JSON.stringify({ properties: [], values: {}, icons: {} })) }),
    ),
  )
  render(
    <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
      <MemoryRouter initialEntries={[path]}>
        <ObjectsTab spaceId="s1" branchId="b1" catalog={CATALOG} types={types} objects={OBJECTS} editable={false} />
      </MemoryRouter>
    </QueryClientProvider>,
  )
}

const CHECKED = [
  type('application', 'Application', 'ApplicationComponent'),
  type('flux', 'Flux', 'Flow', true),
  type('service', 'Service', 'Serving', false),
]

beforeEach(() => window.localStorage.clear())
afterEach(() => {
  vi.unstubAllGlobals()
  window.localStorage.clear()
})

describe('type de relation vu comme un objet (ticket 09a64d56)', () => {
  it('« Tous » et le compteur comptent les éléments et les objets du type coché ; « Relations » garde toutes les relations', () => {
    setup(CHECKED)
    expect(screen.getByRole('button', { name: /^Tous 8$/ })).toBeInTheDocument()
    expect(screen.getByText('8 objets · 5 relations')).toBeInTheDocument()
    expect(screen.getByRole('button', { name: /^Relations 5$/ })).toBeInTheDocument()
  })

  it('le type coché a sa pastille et son entrée dans « Type d’objet » ; le type non coché n’en a pas', () => {
    setup(CHECKED)
    expect(screen.getByRole('button', { name: /^Flux 3$/ })).toBeInTheDocument()
    expect(screen.queryByRole('button', { name: /^Service/ })).not.toBeInTheDocument()
    expect(screen.getByRole('option', { name: 'Flux' })).toBeInTheDocument()
    expect(screen.queryByRole('option', { name: 'Service' })).not.toBeInTheDocument()
  })

  it('la pastille du type coché ne filtre que ses objets', async () => {
    setup(CHECKED)
    const user = userEvent.setup()
    await user.click(screen.getByRole('button', { name: /^Flux 3$/ }))
    expect(screen.getByRole('link', { name: 'Commande vers stock' })).toBeInTheDocument()
    expect(screen.queryByRole('link', { name: 'Caisse' })).not.toBeInTheDocument()
    expect(screen.queryByRole('link', { name: 'Caisse sert boutique' })).not.toBeInTheDocument()
  })

  it('« Relations » montre les 5 relations, coché ou non', async () => {
    setup(CHECKED)
    const user = userEvent.setup()
    await user.click(screen.getByRole('button', { name: /^Relations 5$/ }))
    expect(screen.getByRole('link', { name: 'Commande vers stock' })).toBeInTheDocument()
    expect(screen.getByRole('link', { name: 'Caisse sert boutique' })).toBeInTheDocument()
    expect(screen.queryByRole('link', { name: 'Caisse' })).not.toBeInTheDocument()
  })

  it('la recherche par le nom d’un objet du type coché le trouve depuis « Tous » ; pas celui d’un type non coché', async () => {
    setup(CHECKED)
    const user = userEvent.setup()
    await user.type(screen.getByRole('searchbox'), 'facture')
    expect(screen.getByRole('link', { name: 'Facture vers compta' })).toBeInTheDocument()
    await user.clear(screen.getByRole('searchbox'))
    await user.type(screen.getByRole('searchbox'), 'sert')
    expect(screen.queryByRole('link', { name: 'Caisse sert boutique' })).not.toBeInTheDocument()
  })

  it('aucun type coché : comme avant, les relations restent à part', () => {
    setup([type('application', 'Application', 'ApplicationComponent'), type('flux', 'Flux', 'Flow'), type('service', 'Service', 'Serving')])
    expect(screen.getByRole('button', { name: /^Tous 5$/ })).toBeInTheDocument()
    expect(screen.queryByRole('button', { name: /^Flux/ })).not.toBeInTheDocument()
    expect(screen.getByText('5 objets · 5 relations')).toBeInTheDocument()
  })
})
