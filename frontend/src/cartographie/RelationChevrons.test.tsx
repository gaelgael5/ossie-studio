import { render, screen, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { MemoryRouter } from 'react-router-dom'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { afterEach, describe, expect, it, vi } from 'vitest'
import '../i18n'
import type { CartoObjectDetail, CartoObjectPresentation, CartoRelationSide } from '../apiClient'
import { RelationChevrons, orderedSides, withoutPresented } from './RelationChevrons'

// Le rendu Markdown réel (BlockNote) n'a pas sa place ici : le texte suffit.
vi.mock('../components/MarkdownEditor', () => ({ default: ({ initial }: { initial: string }) => <div data-testid="markdown">{initial}</div> }))
import { TypePresentations } from './TypePresentations'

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
    other: { key, ref: `etape/${key}`, name, type_title: 'Étape', exists: true, documentation: key === 'E1' ? '**Concevoir** le réseau' : '' },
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
      side('E1', 'Conception', 'compose', 2),
      side('E2', 'Collecte', 'compose', '3'),
      side('X', 'Autre', 'flux', 1),
    ])
    render(
      <MemoryRouter>
        <RelationChevrons detail={detail} presentation={PRESENTATION} />
      </MemoryRouter>,
    )
    const list = screen.getByRole('list', { name: 'Objets reliés par Compose' })
    expect(within(list).getAllByRole('listitem').map((li) => li.textContent)).toEqual(['Conception2', 'Collecte3', 'Opérations10', 'Sans ordre'])
    expect(screen.getAllByRole('heading')[0]).toHaveTextContent('Compose · 4')
  })

  it('un clic sur un chevron montre la documentation de l’objet en dessous ; recliquer referme (ticket f5b0963c)', async () => {
    const detail = detailWith([side('E1', 'Conception', 'compose', 1), side('E2', 'Collecte', 'compose', 2)])
    render(
      <MemoryRouter>
        <RelationChevrons detail={detail} presentation={PRESENTATION} />
      </MemoryRouter>,
    )
    const user = userEvent.setup()
    await user.click(screen.getByRole('button', { name: 'Conception' }))
    expect(screen.getByRole('button', { name: 'Conception' })).toHaveAttribute('aria-pressed', 'true')
    const doc = screen.getByRole('region', { name: 'Documentation de Conception' })
    expect(await within(doc).findByTestId('markdown')).toHaveTextContent('**Concevoir** le réseau')
    expect(within(doc).getByRole('link', { name: 'Ouvrir la fiche ↗' })).toHaveAttribute('href', '/cartographie/objets/etape/E1')
    await user.click(screen.getByRole('button', { name: 'Collecte' }))
    expect(screen.getByRole('region', { name: 'Documentation de Collecte' })).toHaveTextContent('Pas encore de documentation.')
    await user.click(screen.getByRole('button', { name: 'Collecte' }))
    expect(screen.queryByRole('region', { name: /^Documentation de/ })).not.toBeInTheDocument()
  })

  it('filtre sur le type d’objet et ordre sur une propriété de l’objet relié (ticket f827943f)', () => {
    const withObject = (key: string, name: string, type: string, sortValue?: number) => {
      const s = side(key, name, 'compose')
      return { ...s, other: { ...s.other, type, properties: sortValue === undefined ? {} : { sortValue } } }
    }
    const p: CartoObjectPresentation = { ...PRESENTATION, ordre: 'sortValue', ordre_sur: 'objet', objets: ['etape'] }
    const detail = { relations: { outgoing: [withObject('E2', 'Collecte', 'etape', 2), withObject('A', 'Appli', 'app', 1), withObject('E1', 'Conception', 'etape', 1)], incoming: [] }, presentations: [p] } as unknown as CartoObjectDetail
    render(
      <MemoryRouter>
        <RelationChevrons detail={detail} presentation={p} />
      </MemoryRouter>,
    )
    expect(screen.getAllByRole('listitem').map((li) => li.textContent)).toEqual(['Conception1', 'Collecte2'])
    // Seules les relations montrées sortent de la liste : celle vers l'application reste.
    expect(withoutPresented(detail).relations.outgoing.map((s) => s.other.key)).toEqual(['A'])
  })

  it('le titre réglé remplace celui du type de relation, le nombre reste (ticket 99ea4fc6)', () => {
    const titled = { ...PRESENTATION, titre: 'Étapes de la chaîne' }
    render(
      <MemoryRouter>
        <RelationChevrons detail={detailWith([side('E1', 'Conception', 'compose', 1)])} presentation={titled} />
      </MemoryRouter>,
    )
    expect(screen.getByRole('region', { name: 'Étapes de la chaîne' })).toBeInTheDocument()
    expect(screen.getAllByRole('heading')[0]).toHaveTextContent('Étapes de la chaîne · 1')
  })

  it('les relations présentées sortent de la liste des relations', () => {
    const detail = detailWith([side('E1', 'Conception', 'compose', 1), side('X', 'Autre', 'flux')])
    expect(withoutPresented(detail).relations.outgoing.map((s) => s.type)).toEqual(['flux'])
    expect(orderedSides([side('B', 'B', 'c', 'b'), side('A', 'A', 'c', 'a')], 'ordre').map((s) => s.other.key)).toEqual(['A', 'B'])
  })
})

describe('Réglage dans le type', () => {
  afterEach(() => vi.unstubAllGlobals())

  it('choisir Chevrons, la relation et la propriété d’ordre, puis enregistrer', async () => {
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
        <TypePresentations spaceId="S" branchId="B" slug="chaine" saved={[]} relationTypes={[{ slug: 'compose', title: 'Compose' }]} objectTypes={[{ slug: 'etape', title: 'Étape' }, { slug: 'app', title: 'Application' }]} readOnly={false} />
      </QueryClientProvider>,
    )
    const user = userEvent.setup()
    await user.click(screen.getByRole('button', { name: '+ Ajouter une présentation' }))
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
})
