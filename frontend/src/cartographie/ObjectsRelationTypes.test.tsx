import { render, screen, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { MemoryRouter, useLocation } from 'react-router-dom'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import type { CartoCatalog, CartoObjectSummary, CartoTypeSummary } from '../apiClient'
import { ObjectsTab } from './ObjectsTab'

// Sous « Relations », une case par type de relation (Gael, 18/12/2026 : « actuellement on
// affiche toutes les relations »). Une boutique en ligne inventée.

function obj(key: string, type: string, archimate: string, isRelation: boolean): CartoObjectSummary {
  return {
    key, type, ref: `${type}/${key}`, type_title: type, archimate, name: key, excerpt: '',
    properties: [], relations: 0, is_relation: isRelation, source: null, target: null, path: '', dates: null, state: null,
  }
}

const OBJECTS = [
  ...['Caisse', 'Stock'].map((k) => obj(k, 'application', 'ApplicationComponent', false)),
  ...['Commande vers stock', 'Stock vers caisse'].map((k) => obj(k, 'flux', 'Flow', true)),
  obj('Caisse sert boutique', 'service', 'Serving', true),
]

function type(slug: string, title: string, archimate: string): CartoTypeSummary {
  return { slug, title, archimate, path: '', properties: 0, objects: 0, state: null }
}

const TYPES = [
  type('application', 'Application', 'ApplicationComponent'),
  type('flux', 'Flux', 'Flow'),
  type('service', 'Service', 'Serving'),
]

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

function Where() {
  return <p data-testid="where">{useLocation().search}</p>
}

function setup(path = '/?type=%40relations') {
  vi.stubGlobal(
    'fetch',
    vi.fn(() =>
      Promise.resolve({ ok: true, status: 200, text: () => Promise.resolve(JSON.stringify({ properties: [], values: {}, icons: {} })) }),
    ),
  )
  render(
    <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
      <MemoryRouter initialEntries={[path]}>
        <ObjectsTab spaceId="s1" branchId="b1" catalog={CATALOG} types={TYPES} objects={OBJECTS} editable={false} />
        <Where />
      </MemoryRouter>
    </QueryClientProvider>,
  )
}

const box = (name: RegExp) => within(screen.getByRole('group', { name: 'Types de relation' })).getByRole('checkbox', { name })
// Les relations montrées, par le nom accessible de leur lien.
const RELATION_NAMES = ['Caisse sert boutique', 'Commande vers stock', 'Stock vers caisse']
const links = () => RELATION_NAMES.filter((name) => screen.queryByRole('link', { name }) !== null)

beforeEach(() => window.localStorage.clear())
afterEach(() => vi.unstubAllGlobals())

describe('relations : une case par type', () => {
  it('tout coché d’office ; décocher un type retire ses relations, le recocher les rend', async () => {
    setup()
    const user = userEvent.setup()
    expect(box(/^Flux/)).toBeChecked()
    expect(box(/^Service/)).toBeChecked()
    expect(links()).toEqual(['Caisse sert boutique', 'Commande vers stock', 'Stock vers caisse'])
    await user.click(box(/^Flux/))
    expect(links()).toEqual(['Caisse sert boutique'])
    expect(screen.getByTestId('where').textContent).toContain('relations=service')
    await user.click(box(/^Flux/))
    expect(links()).toEqual(['Caisse sert boutique', 'Commande vers stock', 'Stock vers caisse'])
    expect(screen.getByTestId('where').textContent).not.toContain('relations=')
  })

  it('rien de coché : aucune relation ; le choix se relit dans l’adresse', async () => {
    setup('/?type=%40relations&relations=flux')
    const user = userEvent.setup()
    expect(box(/^Service/)).not.toBeChecked()
    expect(links()).toEqual(['Commande vers stock', 'Stock vers caisse'])
    await user.click(box(/^Flux/))
    expect(links()).toEqual([])
  })

  it('pas de cases hors de « Relations »', () => {
    setup('/')
    expect(screen.queryByRole('group', { name: 'Types de relation' })).not.toBeInTheDocument()
  })
})
