import { render, screen, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { MemoryRouter } from 'react-router-dom'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { afterEach, describe, expect, it, vi } from 'vitest'
import '../i18n'
import type { CartoObjectDetail, CartoObjectPresentation, CartoRelationSide } from '../apiClient'
import { RelationChevrons, orderedSides, withoutPresented } from './RelationChevrons'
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
    other: { key, ref: `etape/${key}`, name, type_title: 'Étape', exists: true },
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
    expect(within(list).getByRole('link', { name: 'Conception' })).toHaveAttribute('href', '/cartographie/objets/etape/E1')
    expect(screen.getByRole('heading')).toHaveTextContent('Compose · 4')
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
        if (init?.method === 'PUT') body = { ...JSON.parse(String(init.body)), revision: 'r1' }
        return Promise.resolve({ ok: true, status: 200, text: () => Promise.resolve(JSON.stringify(body)) })
      }),
    )
    render(
      <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
        <TypePresentations spaceId="S" branchId="B" slug="chaine" saved={[]} relationTypes={[{ slug: 'compose', title: 'Compose' }]} readOnly={false} />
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
  })
})
