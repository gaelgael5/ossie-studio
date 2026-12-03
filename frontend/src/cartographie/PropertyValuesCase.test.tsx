import { render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { afterEach, describe, expect, it, vi } from 'vitest'
import { PropertyValuesDialog, groupByCase } from './PropertyValuesDialog'

// Ticket 3a0d04cc : coche « Sensible à la casse » dans la fenêtre d'exhaustivité.

const VALUES = '/api/spaces/s1/branches/b1/cartographie/types/application/proprietes/langage/valeurs'

function setup(values: { value: string | number; count: number }[], propertyType = 'string') {
  const puts: { path: string; body: unknown }[] = []
  vi.stubGlobal(
    'fetch',
    vi.fn((path: string, init?: RequestInit) => {
      let body: unknown = {}
      if (path === VALUES) body = { objects: 5, empty: 1, other: 0, values }
      else if (init?.method === 'POST' && path.endsWith('/referentiels')) body = { slug: 'langage', model: {} }
      else if (init?.method === 'PUT') {
        puts.push({ path, body: JSON.parse(String(init.body)) })
        body = { values: [], count: 0, revision: null }
      }
      return Promise.resolve({ ok: true, status: 200, text: () => Promise.resolve(JSON.stringify(body)) })
    }),
  )
  render(
    <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
      <PropertyValuesDialog
        spaceId="s1"
        branchId="b1"
        typeSlug="application"
        property="langage"
        propertyTitle="Langage"
        propertyType={propertyType}
        canCreate
        onCreated={vi.fn()}
        onClose={vi.fn()}
      />
    </QueryClientProvider>,
  )
  return puts
}

afterEach(() => vi.unstubAllGlobals())

const cells = () => screen.getAllByRole('row').slice(1).map((r) => r.textContent)

describe('Exhaustivité : « Sensible à la casse » (ticket 3a0d04cc)', () => {
  it('cochée par défaut : comme avant ; décochée : les graphies regroupées, compteurs suivis', async () => {
    setup([
      { value: 'Java', count: 2 },
      { value: 'JAVA', count: 1 },
      { value: 'Python', count: 1 },
    ])
    const box = await screen.findByRole('checkbox', { name: 'Sensible à la casse' })
    expect(box).toBeChecked()
    expect(screen.getByText(/3 valeur\(s\) distincte\(s\)/)).toBeInTheDocument()
    expect(cells()).toEqual(['Java2', 'JAVA1', 'Python1'])
    await userEvent.click(box)
    expect(cells()).toEqual(['Javaaussi : JAVA3', 'Python1'])
    expect(screen.getByText(/2 valeur\(s\) distincte\(s\)/)).toBeInTheDocument()
    expect(screen.getByText(/5 objets du type/)).toBeInTheDocument()
  })

  it('changer la coche remet toutes les cases à « cochée »', async () => {
    setup([
      { value: 'Java', count: 2 },
      { value: 'Python', count: 1 },
    ])
    await userEvent.click(await screen.findByRole('checkbox', { name: 'Retenir Python' }))
    expect(screen.getByRole('checkbox', { name: 'Retenir Python' })).not.toBeChecked()
    await userEvent.click(screen.getByRole('checkbox', { name: 'Sensible à la casse' }))
    expect(screen.getByRole('checkbox', { name: 'Retenir Python' })).toBeChecked()
  })

  it('décochée, le référentiel créé contient une valeur par ligne, avec la graphie affichée', async () => {
    const puts = setup([
      { value: 'Java', count: 2 },
      { value: 'JAVA', count: 1 },
      { value: 'Python', count: 1 },
    ])
    await userEvent.click(await screen.findByRole('checkbox', { name: 'Sensible à la casse' }))
    const section = screen.getByRole('region', { name: 'Nouveau référentiel' })
    await userEvent.click(within(section).getByRole('button', { name: 'Créer le référentiel (2 valeurs)' }))
    await waitFor(() => expect(puts.some((p) => p.path.endsWith('/valeurs'))).toBe(true))
    const saved = puts.find((p) => p.path.endsWith('/valeurs'))?.body
    expect(saved).toEqual({ values: [{ code: 'Java' }, { code: 'Python' }] })
  })

  it('propriété numérique : pas de coche', async () => {
    setup([{ value: 3, count: 2 }], 'integer')
    await screen.findByRole('checkbox', { name: 'Retenir 3' })
    expect(screen.queryByRole('checkbox', { name: 'Sensible à la casse' })).not.toBeInTheDocument()
  })
})

describe('groupByCase', () => {
  it('égalité de fréquence : la première dans l’ordre des caractères (« Java » avant « java »)', () => {
    expect(groupByCase([{ value: 'java', count: 1 }, { value: 'Java', count: 1 }])).toEqual([
      { value: 'Java', count: 2, others: ['java'] },
    ])
  })

  it('« É » et « é » regroupés ; « Gaël » et « Gael » restent distincts', () => {
    const rows = groupByCase([
      { value: 'École', count: 1 },
      { value: 'école', count: 2 },
      { value: 'Gaël', count: 1 },
      { value: 'Gael', count: 1 },
    ])
    expect(rows.map((r) => [r.value, r.count])).toEqual([
      ['école', 3],
      ['Gaël', 1],
      ['Gael', 1],
    ])
  })
})
