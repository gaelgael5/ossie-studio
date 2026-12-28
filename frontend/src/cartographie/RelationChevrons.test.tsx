import { render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { MemoryRouter } from 'react-router'
import { QueryClient, QueryClientProvider, useQuery } from '@tanstack/react-query'
import { afterEach, describe, expect, it, vi } from 'vitest'
import '../i18n'
import type { CartoObjectDetail, CartoObjectPresentation, CartoPresentation, CartoRelationSide } from '../apiClient'
import { RelationChevrons, orderedSides, withoutPresented } from './RelationChevrons'

// Le rendu Markdown réel (BlockNote) n'a pas sa place ici : le texte suffit.
vi.mock('../components/MarkdownEditor', () => ({ default: ({ initial }: { initial: string }) => <div data-testid="markdown">{initial}</div> }))
import { TypePresentations } from './TypePresentations'
import { RelationTable } from './RelationTable'

// Ticket 2db5c355 : les étapes d'une chaîne de valeur en chevrons, rangées par une
// propriété de la relation, réglées dans le type.

function side(key: string, name: string, type: string, ordre?: unknown): CartoRelationSide {
  return {
    key: `R-${key}`,
    ref: `${type}/R-${key}`,
    name: '',
    type,
    type_title: type,
    archimate: 'Composition',
    properties: ordre === undefined ? {} : { ordre },
    other: { key, ref: `etape/${key}`, name, type_title: 'Étape', exists: true, documentation: key === 'E1' ? '**Présenter** le réseau' : '' },
  } as CartoRelationSide
}

const PRESENTATION: CartoObjectPresentation = { format: 'chevrons', relation: 'compose', sens: 'sortantes', ordre: 'ordre', relation_title: 'Compose' }

function detailWith(outgoing: CartoRelationSide[]): CartoObjectDetail {
  return { relations: { outgoing, incoming: [] }, presentations: [PRESENTATION] } as unknown as CartoObjectDetail
}

describe('Objets reliés en chevrons', () => {
  it('rangés par la propriété (nombres), sans valeur à la fin ; le chevron mène à la fiche', () => {
    const detail = detailWith([
      side('E3', 'Opérations', 'compose', 10),
      side('E0', 'Sans ordre', 'compose'),
      side('E1', 'Catalogue', 'compose', 2),
      side('E2', 'Caisse', 'compose', '3'),
      side('X', 'Autre', 'flux', 1),
    ])
    render(
      <MemoryRouter>
        <RelationChevrons detail={detail} presentation={PRESENTATION} />
      </MemoryRouter>,
    )
    const list = screen.getByRole('list', { name: 'Objets reliés par Compose' })
    expect(within(list).getAllByRole('listitem').map((li) => li.textContent)).toEqual(['Catalogue2', 'Caisse3', 'Opérations10', 'Sans ordre'])
    expect(screen.getAllByRole('heading')[0]).toHaveTextContent('Compose · 4')
  })

  it('un clic sur un chevron montre la documentation de l’objet en dessous ; recliquer referme (ticket f5b0963c)', async () => {
    const detail = detailWith([side('E1', 'Catalogue', 'compose', 1), side('E2', 'Caisse', 'compose', 2)])
    render(
      <MemoryRouter>
        <RelationChevrons detail={detail} presentation={PRESENTATION} />
      </MemoryRouter>,
    )
    const user = userEvent.setup()
    await user.click(screen.getByRole('button', { name: 'Catalogue' }))
    expect(screen.getByRole('button', { name: 'Catalogue' })).toHaveAttribute('aria-pressed', 'true')
    const doc = screen.getByRole('region', { name: 'Documentation de Catalogue' })
    expect(await within(doc).findByTestId('markdown')).toHaveTextContent('**Présenter** le réseau')
    expect(within(doc).getByRole('link', { name: 'Ouvrir la fiche ↗' })).toHaveAttribute('href', '/cartographie/objets/etape/E1')
    await user.click(screen.getByRole('button', { name: 'Caisse' }))
    expect(screen.getByRole('region', { name: 'Documentation de Caisse' })).toHaveTextContent('Pas encore de documentation.')
    await user.click(screen.getByRole('button', { name: 'Caisse' }))
    expect(screen.queryByRole('region', { name: /^Documentation de/ })).not.toBeInTheDocument()
  })

  it('filtre sur le type d’objet et ordre sur une propriété de l’objet relié (ticket f827943f)', () => {
    const withObject = (key: string, name: string, type: string, sortValue?: number) => {
      const s = side(key, name, 'compose')
      return { ...s, other: { ...s.other, type, properties: sortValue === undefined ? {} : { sortValue } } }
    }
    const p: CartoObjectPresentation = { ...PRESENTATION, ordre: 'sortValue', ordre_sur: 'objet', objets: ['etape'] }
    const detail = { relations: { outgoing: [withObject('E2', 'Caisse', 'etape', 2), withObject('A', 'Appli', 'app', 1), withObject('E1', 'Catalogue', 'etape', 1)], incoming: [] }, presentations: [p] } as unknown as CartoObjectDetail
    render(
      <MemoryRouter>
        <RelationChevrons detail={detail} presentation={p} />
      </MemoryRouter>,
    )
    expect(screen.getAllByRole('listitem').map((li) => li.textContent)).toEqual(['Catalogue1', 'Caisse2'])
    // Seules les relations montrées sortent de la liste : celle vers l'application reste.
    expect(withoutPresented(detail).relations.outgoing.map((s) => s.other.key)).toEqual(['A'])
  })

  it('le titre réglé remplace celui du type de relation, le nombre reste (ticket 99ea4fc6)', () => {
    const titled = { ...PRESENTATION, titre: 'Étapes de la chaîne' }
    render(
      <MemoryRouter>
        <RelationChevrons detail={detailWith([side('E1', 'Catalogue', 'compose', 1)])} presentation={titled} />
      </MemoryRouter>,
    )
    expect(screen.getByRole('region', { name: 'Étapes de la chaîne' })).toBeInTheDocument()
    expect(screen.getAllByRole('heading')[0]).toHaveTextContent('Étapes de la chaîne · 1')
  })

  it('les relations présentées sortent de la liste des relations', () => {
    const detail = detailWith([side('E1', 'Catalogue', 'compose', 1), side('X', 'Autre', 'flux')])
    expect(withoutPresented(detail).relations.outgoing.map((s) => s.type)).toEqual(['flux'])
    expect(orderedSides([side('B', 'B', 'c', 'b'), side('A', 'A', 'c', 'a')], 'ordre').map((s) => s.other.key)).toEqual(['A', 'B'])
  })
})

describe('Objets reliés en tableau (ticket af5d4f3e)', () => {
  const TABLE: CartoObjectPresentation = {
    ...PRESENTATION,
    format: 'tableau',
    colonnes: [
      { sur: 'relation', propriete: 'ordre' },
      { sur: 'objet', propriete: 'description' },
    ],
    column_titles: ['Ordre', 'Description'],
  }
  const withDescription = (s: CartoRelationSide, description?: string) =>
    ({ ...s, other: { ...s.other, properties: description === undefined ? {} : { description } } }) as CartoRelationSide

  it('Nom, puis les colonnes réglées, lignes dans l’ordre réglé ; valeur absente : cellule vide (critères 1 et 6)', () => {
    const detail = detailWith([
      withDescription(side('E3', 'Opérations', 'compose', 3), 'Exploiter'),
      withDescription(side('E1', 'Catalogue', 'compose', 1), 'Présenter'),
      withDescription(side('E2', 'Caisse', 'compose', 2)),
    ])
    render(
      <MemoryRouter>
        <RelationTable detail={detail} presentation={TABLE} />
      </MemoryRouter>,
    )
    const table = screen.getByRole('table', { name: 'Tableau des objets reliés par Compose' })
    expect(within(table).getAllByRole('columnheader').map((h) => h.textContent)).toEqual(['Nom', 'Ordre', 'Description'])
    const rows = within(table).getAllByRole('row').slice(1)
    expect(rows.map((r) => within(r).getAllByRole('cell').map((c) => c.textContent))).toEqual([
      ['1', 'Présenter'],
      ['2', ''],
      ['3', 'Exploiter'],
    ])
    expect(rows.map((r) => within(r).getByRole('rowheader').textContent)).toEqual(['Catalogue', 'Caisse', 'Opérations'])
    expect(screen.getAllByRole('heading')[0]).toHaveTextContent('Compose · 3')
  })

  it('sans colonne réglée : la seule colonne Nom (critère 3)', () => {
    render(
      <MemoryRouter>
        <RelationTable detail={detailWith([side('E1', 'Catalogue', 'compose', 1)])} presentation={{ ...PRESENTATION, format: 'tableau' }} />
      </MemoryRouter>,
    )
    expect(screen.getAllByRole('columnheader').map((h) => h.textContent)).toEqual(['Nom'])
  })

  it('un clic sur une ligne montre la documentation de l’objet, comme un chevron (critère 7)', async () => {
    render(
      <MemoryRouter>
        <RelationTable detail={detailWith([side('E1', 'Catalogue', 'compose', 1), side('E2', 'Caisse', 'compose', 2)])} presentation={TABLE} />
      </MemoryRouter>,
    )
    const user = userEvent.setup()
    await user.click(screen.getAllByRole('row')[1])
    const doc = screen.getByRole('region', { name: /Catalogue/ })
    expect(within(doc).getByTestId('markdown')).toHaveTextContent('**Présenter** le réseau')
    await user.click(screen.getByRole('button', { name: 'Catalogue' }))
    expect(screen.queryByRole('region', { name: /Catalogue/ })).not.toBeInTheDocument()
  })
})

describe('Tableau : tri par en-tête et filtre texte (ticket d687d59d)', () => {
  // Réglé sans ordre : les lignes viennent par nom.
  const BY_NAME: CartoObjectPresentation = {
    ...PRESENTATION,
    ordre: undefined,
    format: 'tableau',
    colonnes: [{ sur: 'relation', propriete: 'ordre' }],
    column_titles: ['Ordre'],
  }
  const names = () => screen.getAllByRole('rowheader').map((h) => h.textContent)
  const ordres = () => screen.getAllByRole('row').slice(1).map((r) => within(r).queryAllByRole('cell')[0]?.textContent)
  const show = (sides: CartoRelationSide[]) =>
    render(
      <MemoryRouter>
        <RelationTable detail={detailWith(sides)} presentation={BY_NAME} />
      </MemoryRouter>,
    )

  it('croissant, décroissant, puis ordre réglé ; nombres comme des nombres ; vides en dernier (critères 1 à 3)', async () => {
    show([side('E1', 'Catalogue', 'compose', 10), side('E2', 'Caisse', 'compose', 2), side('E3', 'Opérations', 'compose', 1), side('E4', 'Avis clients', 'compose')])
    expect(names()).toEqual(['Avis clients', 'Caisse', 'Catalogue', 'Opérations'])
    const user = userEvent.setup()
    const ordre = screen.getByRole('button', { name: 'Ordre' })
    await user.click(ordre)
    expect(ordres()).toEqual(['1', '2', '10', ''])
    expect(screen.getByRole('columnheader', { name: 'Ordre' })).toHaveAttribute('aria-sort', 'ascending')
    await user.click(ordre)
    expect(ordres()).toEqual(['10', '2', '1', ''])
    expect(screen.getByRole('columnheader', { name: 'Ordre' })).toHaveAttribute('aria-sort', 'descending')
    await user.click(ordre)
    expect(names()).toEqual(['Avis clients', 'Caisse', 'Catalogue', 'Opérations'])
    expect(screen.getByRole('columnheader', { name: 'Ordre' })).toHaveAttribute('aria-sort', 'none')
    // Le nom se trie aussi.
    await user.click(screen.getByRole('button', { name: 'Nom' }))
    await user.click(screen.getByRole('button', { name: 'Nom' }))
    expect(names()).toEqual(['Opérations', 'Catalogue', 'Caisse', 'Avis clients'])
  })

  const SIX = ['Création', 'Caisse', 'Catalogue', 'Opérations', 'Avis clients', 'Service client'].map((n, i) => side(`E${i}`, n, 'compose', i + 1))

  it('filtre sans casse ni accents, compteur « 1 sur 6 » ; sans résultat, message et en-tête (critères 4 et 5)', async () => {
    show(SIX)
    const user = userEvent.setup()
    const filter = screen.getByRole('searchbox', { name: 'Filtrer le tableau…' })
    await user.type(filter, 'crea')
    expect(names()).toEqual(['Création'])
    expect(screen.getByText('1 sur 6')).toBeInTheDocument()
    expect(screen.getAllByRole('heading')[0]).toHaveTextContent('Compose · 6')
    await user.clear(filter)
    await user.type(filter, 'zzz')
    expect(screen.getByText('Aucun objet ne correspond.')).toBeInTheDocument()
    expect(screen.getAllByRole('columnheader').map((h) => h.textContent)).toEqual(['Nom', 'Ordre'])
  })

  it('moins de 6 lignes : pas de champ de filtre (critère 6)', () => {
    show(SIX.slice(0, 4))
    expect(screen.queryByRole('searchbox')).not.toBeInTheDocument()
  })

  it('rouvrir la fiche : ordre réglé et filtre vide (critère 7)', async () => {
    const first = show(SIX)
    const user = userEvent.setup()
    await user.click(screen.getByRole('button', { name: 'Ordre' }))
    await user.click(screen.getByRole('button', { name: 'Ordre' }))
    await user.type(screen.getByRole('searchbox'), 'o')
    first.unmount()
    show(SIX)
    expect(screen.getByRole('searchbox')).toHaveValue('')
    expect(names()).toEqual(['Avis clients', 'Caisse', 'Catalogue', 'Création', 'Opérations', 'Service client'])
  })
})

describe('Réglage dans le type', () => {
  afterEach(() => vi.unstubAllGlobals())

  // Comme la page du type : la liste enregistrée vient de la lecture `carto-type`, que
  // l'enregistrement invalide. `stored()` rend ce que le faux serveur a reçu en dernier.
  function TypePageLike({ stored }: { stored: () => CartoPresentation[] }) {
    const read = useQuery({ queryKey: ['carto-type', 'S', 'B', 'chaine'], queryFn: () => Promise.resolve(stored()) })
    if (!read.data) return null
    return (
      <TypePresentations spaceId="S" branchId="B" slug="chaine" saved={read.data} relationTypes={[{ slug: 'compose', title: 'Compose' }]} objectTypes={[{ slug: 'etape', title: 'Étape' }, { slug: 'app', title: 'Application' }]} readOnly={false} />
    )
  }

  it('choisir Chevrons, la relation et la propriété d’ordre, puis enregistrer', async () => {
    const calls: { path: string; method?: string; body?: string }[] = []
    let stored: CartoPresentation[] = []
    vi.stubGlobal(
      'fetch',
      vi.fn((path: string, init?: RequestInit) => {
        calls.push({ path, method: init?.method, body: init?.body as string | undefined })
        let body: unknown = {}
        if (path.endsWith('/types/compose')) body = { document: { properties: { ordre: { type: 'integer', title: 'Ordre' } } } }
        if (path.endsWith('/types/etape')) body = { document: { properties: { sortValue: { type: 'integer', title: 'sortValue' } } } }
        if (init?.method === 'PUT') {
          body = { ...JSON.parse(String(init.body)), revision: 'r1' }
          stored = (body as { presentations: CartoPresentation[] }).presentations
        }
        return Promise.resolve({ ok: true, status: 200, text: () => Promise.resolve(JSON.stringify(body)) })
      }),
    )
    render(
      <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
        <TypePageLike stored={() => stored} />
      </QueryClientProvider>,
    )
    const user = userEvent.setup()
    await user.click(await screen.findByRole('button', { name: '+ Ajouter une présentation' }))
    expect(screen.getByRole('combobox', { name: 'Format de la présentation 1' })).toHaveValue('chevrons')
    expect(screen.getByRole('button', { name: 'Enregistrer la présentation' })).toBeDisabled()
    await user.selectOptions(screen.getByRole('combobox', { name: 'Relation de la présentation 1' }), 'compose')
    await user.selectOptions(await screen.findByRole('combobox', { name: 'Propriété d’ordre de la présentation 1' }), 'Ordre')
    await user.click(screen.getByRole('button', { name: 'Enregistrer la présentation' }))
    const put = calls.find((c) => c.method === 'PUT')!
    expect(put.path).toBe('/api/spaces/S/branches/B/cartographie/types/chaine/presentations')
    expect(JSON.parse(put.body!)).toEqual({ presentations: [{ format: 'chevrons', relation: 'compose', sens: 'sortantes', ordre: 'ordre' }] })
    // Ordre sur une propriété de l'objet relié, et filtre sur le type d'objet (ticket f827943f).
    await user.click(screen.getByLabelText('Objets montrés par la présentation 1'))
    await user.click(screen.getByRole('checkbox', { name: 'Étape' }))
    await user.selectOptions(screen.getByRole('combobox', { name: 'Propriété d’ordre de la présentation 1' }), 'sortValue (Étape)')
    await user.click(screen.getByRole('button', { name: 'Enregistrer la présentation' }))
    const last = calls.filter((c) => c.method === 'PUT').at(-1)!
    expect(JSON.parse(last.body!)).toEqual({
      presentations: [{ format: 'chevrons', relation: 'compose', sens: 'sortantes', ordre: 'sortValue', ordre_sur: 'objet', objets: ['etape'] }],
    })

    // Titre du bloc (ticket 99ea4fc6) : vide, il montre en indication le titre du type de
    // relation ; réglé, il part sans les espaces autour.
    const title = screen.getByRole('textbox', { name: 'Titre du bloc de la présentation 1' })
    expect(title).toHaveAttribute('placeholder', 'Compose')
    await user.type(title, '  Étapes  ')
    await user.click(screen.getByRole('button', { name: 'Enregistrer la présentation' }))
    const titled = calls.filter((c) => c.method === 'PUT').at(-1)!
    expect(JSON.parse(titled.body!).presentations[0].titre).toBe('Étapes')
  })

  it('format Tableau : choisir et ordonner les colonnes, puis enregistrer (ticket af5d4f3e)', async () => {
    const calls: { path: string; method?: string; body?: string }[] = []
    vi.stubGlobal(
      'fetch',
      vi.fn((path: string, init?: RequestInit) => {
        calls.push({ path, method: init?.method, body: init?.body as string | undefined })
        let body: unknown = {}
        if (path.endsWith('/types/compose')) body = { document: { properties: { ordre: { type: 'integer', title: 'Ordre' } } } }
        if (path.endsWith('/types/etape')) body = { document: { properties: { sortValue: { type: 'integer', title: 'sortValue' } } } }
        if (init?.method === 'PUT') body = { ...JSON.parse(String(init.body)), revision: 'r1' }
        return Promise.resolve({ ok: true, status: 200, text: () => Promise.resolve(JSON.stringify(body)) })
      }),
    )
    render(
      <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
        <TypePresentations spaceId="S" branchId="B" slug="chaine" saved={[]} relationTypes={[{ slug: 'compose', title: 'Compose' }]} objectTypes={[{ slug: 'etape', title: 'Étape' }]} readOnly={false} />
      </QueryClientProvider>,
    )
    const user = userEvent.setup()
    await user.click(screen.getByRole('button', { name: '+ Ajouter une présentation' }))
    await user.selectOptions(screen.getByRole('combobox', { name: 'Format de la présentation 1' }), 'tableau')
    await user.selectOptions(screen.getByRole('combobox', { name: 'Relation de la présentation 1' }), 'compose')
    const add = await screen.findByRole('combobox', { name: '+ Colonne…' })
    await waitFor(() => expect(within(add).getByRole('option', { name: 'Ordre' })).toBeInTheDocument())
    await user.selectOptions(add, 'Ordre')
    await user.selectOptions(screen.getByRole('combobox', { name: '+ Colonne…' }), 'sortValue (Étape)')
    // Une colonne déjà choisie n'est plus proposée ; « sortValue » passe avant « Ordre ».
    expect(within(screen.getByRole('combobox', { name: '+ Colonne…' })).queryByRole('option', { name: 'Ordre' })).not.toBeInTheDocument()
    await user.click(screen.getByRole('button', { name: 'Placer la colonne sortValue (Étape) plus à gauche' }))
    await user.click(screen.getByRole('button', { name: 'Enregistrer la présentation' }))
    const put = calls.filter((c) => c.method === 'PUT').at(-1)!
    expect(JSON.parse(put.body!)).toEqual({
      presentations: [
        {
          format: 'tableau',
          relation: 'compose',
          sens: 'sortantes',
          colonnes: [
            { sur: 'objet', propriete: 'sortValue' },
            { sur: 'relation', propriete: 'ordre' },
          ],
        },
      ],
    })
  })

  it('format Tableau en lecture seule : les colonnes se consultent sans se modifier (critère 9)', () => {
    vi.stubGlobal('fetch', vi.fn(() => Promise.resolve({ ok: true, status: 200, text: () => Promise.resolve('{}') })))
    const saved = [{ format: 'tableau' as const, relation: 'compose', sens: 'sortantes' as const, colonnes: [{ sur: 'relation' as const, propriete: 'ordre' }] }]
    render(
      <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
        <TypePresentations spaceId="S" branchId="B" slug="chaine" saved={saved} relationTypes={[{ slug: 'compose', title: 'Compose' }]} objectTypes={[]} readOnly />
      </QueryClientProvider>,
    )
    const group = screen.getByRole('group', { name: 'Colonnes du tableau de la présentation 1' })
    expect(within(group).getByText('ordre')).toBeInTheDocument()
    expect(screen.queryByRole('combobox', { name: '+ Colonne…' })).not.toBeInTheDocument()
    expect(screen.queryByRole('button', { name: /Retirer la colonne/ })).not.toBeInTheDocument()
  })
})
