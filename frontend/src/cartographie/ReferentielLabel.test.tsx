import { render, screen, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { MemoryRouter } from 'react-router-dom'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import type { CartoCatalog, CartoDisplay, CartoLinkChoices, CartoObjectSummary, CartoTypeSummary } from '../apiClient'
import { ReferentielFields } from './ReferentielFields'
import { ObjectsTab } from './ObjectsTab'
import type { Props } from './FoldedProperties'

// Ticket 16802124 : le label d'un référentiel (`x-label`) s'affiche à la place de la clé
// dans la cartographie ; c'est toujours la clé qui est enregistrée. Les choix viennent
// du serveur (label, clé en indice) ; l'écran les montre et enregistre la clé.

const CHOICES: CartoLinkChoices = {
  slug: 'application',
  links: [
    {
      referentiel: 'prestations',
      proprietes: { prestation: 'code' },
      properties: ['prestation'],
      readable: true,
      truncated: false,
      labelled: true,
      choices: [
        { value: { prestation: 'Base' }, label: 'Illimité', hint: 'Base' },
        { value: { prestation: 'Club' }, label: 'Essai', hint: 'Club' },
        // Deux labels identiques : la clé en indice les distingue.
        { value: { prestation: 'Club2' }, label: 'Essai', hint: 'Club2' },
        // Label vide côté serveur : la clé, sans indice.
        { value: { prestation: 'Premium' }, label: 'Premium', hint: '' },
      ],
    },
    {
      referentiel: 'pays',
      proprietes: { pays: 'code' },
      properties: ['pays'],
      readable: true,
      truncated: false,
      labelled: false,
      choices: [{ value: { pays: 'FR' }, label: 'FR', hint: 'France' }],
    },
    {
      referentiel: 'succursales',
      proprietes: { succursale_pays: 'pays', succursale: 'succursale' },
      properties: ['succursale_pays', 'succursale'],
      readable: true,
      truncated: false,
      labelled: true,
      choices: [{ value: { succursale_pays: 'FR', succursale: 'LILLE' }, label: 'Succursale de Lille', hint: 'FR+LILLE' }],
    },
  ],
}
const DISPLAY: CartoDisplay = {
  slug: 'application',
  rules: [
    { property: 'prestation', value: 'Base', icon: 'panier', color: '#2e7d32' },
    { property: 'pays', value: 'FR', icon: 'panier', color: '#2e7d32' },
  ],
  icons: [{ code: 'panier', label: 'Panier', svg: 'M5 12l5 5 9-10' }],
  properties: [],
}

function fiche(values: Props, readOnly: boolean, extra: { display?: CartoDisplay; settings?: Record<string, Record<string, unknown>> } = {}) {
  const onChange = vi.fn()
  render(
    <MemoryRouter>
      <ReferentielFields choices={CHOICES} values={values} saved={values} detailLinks={[]} readOnly={readOnly} onChange={onChange} {...extra} />
    </MemoryRouter>,
  )
  return onChange
}

describe('fiche d’un objet : le label du référentiel (ticket 16802124)', () => {
  it('la liste de choix montre le label, la clé en second ; choisir « Illimité » enregistre Base', async () => {
    const onChange = fiche({}, false)
    const select = screen.getByRole('combobox', { name: 'prestation' })
    expect(within(select).getAllByRole('option').map((o) => o.textContent)).toEqual([
      'Choisir une valeur…',
      'Illimité — Base',
      'Essai — Club',
      'Essai — Club2',
      'Premium',
    ])
    await userEvent.setup().selectOptions(select, 'Illimité — Base')
    expect(onChange).toHaveBeenLastCalledWith({ prestation: 'Base' })
  })

  it('clé composée avec un label : la liste montre le label de la même façon', () => {
    fiche({ succursale_pays: 'FR', succursale: 'LILLE' }, false)
    expect(screen.getByRole('combobox', { name: 'succursale_pays + succursale' })).toHaveDisplayValue('Succursale de Lille — FR+LILLE')
  })

  it('en lecture, avec une icône réglée : le label, pas la clé ; sans label, la clé (critère 4)', () => {
    fiche({ prestation: 'Base', pays: 'FR' }, true, { display: DISPLAY })
    expect(screen.getByTestId('carto-value-icon-prestation')).toHaveTextContent('Illimité')
    expect(screen.getByTestId('carto-value-icon-prestation')).not.toHaveTextContent('Base')
    expect(screen.getByTestId('carto-value-icon-pays')).toHaveTextContent('FR')
  })

  it('en lecture, rendu en badge : le label, la couleur de la règle cherchée par la clé', () => {
    const settings = {
      prestation: { affichage: { rendu: 'badge', valeurs: { Base: { couleur: '#123456' } } } },
    }
    fiche({ prestation: 'Base' }, true, { settings })
    const shown = screen.getByTestId('carto-value-display-prestation')
    expect(shown).toHaveTextContent('Illimité')
    expect(shown).not.toHaveTextContent('Base')
  })

  it('en lecture sans réglage d’affichage : la liste figée montre le label', () => {
    fiche({ prestation: 'Club' }, true)
    expect(screen.getByRole('combobox', { name: 'prestation' })).toHaveDisplayValue('Essai — Club')
  })
})

// --- Vue Objets : vignettes et colonnes -----------------------------------------------------

function obj(key: string, properties: { name: string; value: string }[]): CartoObjectSummary {
  return {
    key, type: 'application', ref: `application/${key}`, type_title: 'Application', archimate: 'ApplicationComponent',
    name: key, excerpt: '', properties, relations: 0, is_relation: false, source: null, target: null, path: '', dates: null, state: null,
  }
}

const OBJECTS = [
  obj('APP-01', [{ name: 'prestation', value: 'Base' }, { name: 'pays', value: 'FR' }]),
  obj('APP-02', [{ name: 'prestation', value: 'Flex' }]),
]
const PRESTATION = {
  name: 'prestation', title: 'Prestation', kind: 'list', array: false, enum: null,
  types: ['application'], schema: { type: 'string' }, display: null,
}
const COLUMNS = {
  properties: [PRESTATION],
  values: { 'application/APP-01': { prestation: 'Base', pays: 'FR' }, 'application/APP-02': { prestation: 'Flex' } },
  icons: {},
  // Le serveur ne donne un label que s'il y en a un : Flex (label vide) et pays (sans
  // x-label) n'en ont pas.
  labels: { 'application/APP-01': { prestation: 'Illimité' } },
}
const TYPES: CartoTypeSummary[] = [
  { slug: 'application', title: 'Application', archimate: 'ApplicationComponent', path: '', properties: 2, objects: 2, state: null },
]
const CATALOG = { archimate: '', layers: [], base: [], types: [] } as unknown as CartoCatalog

function objectsTab(columns: unknown = COLUMNS) {
  vi.stubGlobal(
    'fetch',
    vi.fn((path: string) => {
      const body = path.endsWith('/objets-colonnes') ? columns : {}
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

describe('vue Objets : le label du référentiel (ticket 16802124)', () => {
  it('vignette : le label à la place de la valeur ; sans label, la valeur', async () => {
    objectsTab()
    const card = (await screen.findByRole('heading', { name: 'APP-01' })).closest('article')!
    expect(await within(card).findByText('Illimité')).toBeInTheDocument()
    expect(within(card).queryByText('Base')).toBeNull()
    expect(within(card).getByText('FR')).toBeInTheDocument()
    const other = screen.getByRole('heading', { name: 'APP-02' }).closest('article')!
    expect(within(other).getByText('Flex')).toBeInTheDocument()
  })

  it('colonne de la liste : le label ; le tri reste sur la clé', async () => {
    window.localStorage.setItem('ossie.carto.objects.view', JSON.stringify({ display: 'list', columns: ['prestation'] }))
    objectsTab()
    const header = await screen.findByRole('columnheader', { name: /Prestation/ })
    const rows = () => screen.getAllByRole('row').slice(1)
    expect(within(rows()[0]).getByText('Illimité')).toBeInTheDocument()
    expect(within(rows()[0]).queryByText('Base')).toBeNull()
    expect(within(rows()[1]).getByText('Flex')).toBeInTheDocument()
    // Tri décroissant par la clé : Flex > Base ; par le label, Illimité > Flex mettrait APP-01 en tête.
    await userEvent.setup().click(within(header).getByRole('button'))
    await userEvent.setup().click(within(header).getByRole('button'))
    expect(rows()[0]).toHaveTextContent('APP-02')
  })
})

describe('vue Objets : l’affichage réglé dans les vignettes (ticket dac3b05f)', () => {
  it('l’icône en couleur devant le label, comme dans les colonnes ; sans réglage, le texte', async () => {
    objectsTab({
      ...COLUMNS,
      properties: [
        {
          ...PRESTATION,
          display: { rendu: 'icone_texte', valeurs: { Daily: { icone: 'camion', couleur: '#2e7d32' } } },
        },
      ],
      icons: { camion: { label: 'Camion', svg: 'M5 12l5 5 9-10' } },
    })
    const card = (await screen.findByRole('heading', { name: 'APP-01' })).closest('article')!
    const icon = await within(card).findByRole('img', { name: 'Camion' })
    expect(icon).toHaveAttribute('fill', '#2e7d32')
    expect(within(card).getByText('Libre')).toBeInTheDocument()
    expect(within(card).queryByText('Daily')).toBeNull()
    // `pays` sans affichage réglé, Extra sans règle : le texte, comme avant.
    expect(within(card).getByText('FR')).toBeInTheDocument()
    const other = screen.getByRole('heading', { name: 'APP-02' }).closest('article')!
    expect(within(other).getByText('Extra')).toBeInTheDocument()
    expect(within(other).queryByRole('img', { name: 'Camion' })).toBeNull()
  })
})
